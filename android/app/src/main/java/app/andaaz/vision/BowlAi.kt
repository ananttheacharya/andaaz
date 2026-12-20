package app.andaaz.vision

import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.media.Image
import android.util.Base64
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL

/** One accepted scan view: the camera image as JPEG (sensor orientation), its intrinsics and the camera's world pose
 *  (ARCore physical camera, column-major 4x4). */
internal class ScanShot(val jpg: ByteArray, val k: Intrinsics, val pose: FloatArray)

/** Sends the empty-bowl scan to the laptop's AI worker (tools/bowl_ai.py: SAM outlines + wall fit). Images go only to
 *  [url], over USB via adb reverse. Returns null when the worker is unreachable or could not fit, so the caller falls
 *  back to the on-phone fit. */
internal object BowlAi {
    private const val TAG = "BowlScan"

    fun measure(url: String, rim: MultiViewBowl.RimFit, shots: List<ScanShot>, tableY: Double?): BowlPrior? = try {
        val body = JSONObject()
            .put("rim", JSONObject().put("cx", rim.x).put("cz", rim.z).put("h", rim.h).put("r", rim.r))
            .put("table_y", tableY ?: JSONObject.NULL) // recorded only; the worker reads "rim.plane" to constrain
            .put("views", JSONArray(shots.map { s ->
                JSONObject().put("jpg", Base64.encodeToString(s.jpg, Base64.NO_WRAP))
                    .put("fx", s.k.fx).put("fy", s.k.fy).put("cx", s.k.cx).put("cy", s.k.cy)
                    .put("pose", JSONArray(s.pose.map { it.toDouble() }))
            }))
        val conn = URL("$url/v1/bowl-scan").openConnection() as HttpURLConnection
        conn.connectTimeout = 1500
        conn.readTimeout = 30_000
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.outputStream.use { it.write(body.toString().toByteArray()) }
        val text = conn.inputStream.bufferedReader().use { it.readText() }
        Log.i(TAG, "AI scan $text")
        val r = JSONObject(text)
        if (r.optString("status") != "accepted") null else {
            val p = r.getJSONArray("profile_cm")
            if (p.length() != BowlGeometry.BINS + 1) null
            else BowlGeometry.fromProfile(r.getDouble("rim_cm"), r.getDouble("depth_cm"),
                DoubleArray(p.length()) { p.getDouble(it) }, name = "AI scan")
        }
    } catch (e: Exception) {
        Log.w(TAG, "AI scan unavailable: $e")
        null
    }

    /** YUV_420_888 camera image to JPEG, sensor orientation. */
    fun jpeg(image: Image): ByteArray {
        val w = image.width; val h = image.height
        val nv21 = ByteArray(w * h * 3 / 2)
        // ARCore's planes hand out a new buffer on every getBuffer() call: take each once.
        val y = image.planes[0]; val yb = y.buffer
        for (row in 0 until h) { yb.position(row * y.rowStride); yb.get(nv21, row * w, w) }
        val u = image.planes[1]; val v = image.planes[2]
        val ub = u.buffer; val vb = v.buffer
        var o = w * h
        for (row in 0 until h / 2) for (col in 0 until w / 2) {
            nv21[o++] = vb.get(row * v.rowStride + col * v.pixelStride)
            nv21[o++] = ub.get(row * u.rowStride + col * u.pixelStride)
        }
        val out = ByteArrayOutputStream()
        YuvImage(nv21, ImageFormat.NV21, w, h, null).compressToJpeg(Rect(0, 0, w, h), 85, out)
        return out.toByteArray()
    }
}
