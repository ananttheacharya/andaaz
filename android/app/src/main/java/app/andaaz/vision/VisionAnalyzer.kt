package app.andaaz.vision

import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import app.andaaz.BuildConfig
import java.io.File
import org.opencv.imgcodecs.Imgcodecs
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import org.opencv.android.OpenCVLoader
import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.Rect
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * Feeds CameraX frames to a [VisionEngine] a few times a second, off the main thread, and posts each
 * [VisionEngine.Output] back to the main thread. Frames arrive as RGBA (ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888),
 * are cropped to the preview's view port (so overlay coordinates match the screen), turned upright and
 * shrunk to [maxWidth] px before any processing.
 */
class VisionAnalyzer(
    private val engine: VisionEngine,
    private val stepIndex: () -> Int,
    private val paused: () -> Boolean,
    private val onOutput: (VisionEngine.Output) -> Unit,
    private val debugDir: File? = null,
    private val periodMs: Long = 250,
    private val maxWidth: Int = 480,
) : ImageAnalysis.Analyzer {
    val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var last = 0L

    private var frame = 0

    // Explicit local opt-in via run-as. Bound the cache to one minute and never record other steps.
    private fun trace(image: Mat, out: VisionEngine.Output, now: Long) {
        val dir = debugDir ?: return
        val o = out.overlay ?: return
        if (o.kind != "fill_line") return
        val capture = File(dir, "enabled").isFile
        if (!capture && !File(dir, "metrics").isFile) return
        val index = frame++ % 240
        val row = listOf(now, o.fillTargetFrac, o.fillNowFrac, o.fillOk, out.status, SystemClock.elapsedRealtime() - now)
        Log.d(TAG, "fill $index " + row.joinToString(","))
        if (!capture) return
        Imgcodecs.imwrite(File(dir, "$index.jpg").path, image)
        File(dir, "$index.csv").writeText(row.joinToString(","))
    }

    override fun analyze(image: ImageProxy) {
        try {
            val now = SystemClock.elapsedRealtime()
            if (now - last < periodMs || paused()) return
            last = now
            val bgr = toBgr(image, maxWidth)
            val step = stepIndex()
            val out = try {
                engine.process(bgr, now, step).also {
                    if (BuildConfig.DEBUG) runCatching { trace(bgr, it, now) }
                }
            } finally { bgr.release() }
            main.post { if (step == stepIndex() && !paused()) onOutput(out) }
        } catch (e: Exception) {
            Log.w(TAG, "frame skipped", e) // one bad frame never stops live mode
        } finally {
            image.close()
        }
    }

    /** Stop analysing; the engine is released on its own thread, after any frame in flight. */
    fun close() {
        executor.execute { engine.release() }
        executor.shutdown()
    }

    companion object {
        private const val TAG = "VisionAnalyzer"

        /** Loads OpenCV's native library from the APK. False on a device it can't load on: live mode then runs without the camera checks. */
        fun loadOpenCv(): Boolean = try { OpenCVLoader.initLocal() } catch (e: Throwable) { Log.w(TAG, "OpenCV unavailable", e); false }

        fun toBgr(image: ImageProxy, maxWidth: Int): Mat {
            val plane = image.planes[0]
            val rgba = Mat(image.height, image.width, CvType.CV_8UC4, plane.buffer, plane.rowStride.toLong())
            val c = image.cropRect
            val crop = rgba.submat(Rect(c.left, c.top, c.width(), c.height()))
            val bgr = Mat()
            Imgproc.cvtColor(crop, bgr, Imgproc.COLOR_RGBA2BGR) // copies out of the camera's buffer
            crop.release(); rgba.release()
            val code = when (image.imageInfo.rotationDegrees) {
                90 -> Core.ROTATE_90_CLOCKWISE
                180 -> Core.ROTATE_180
                270 -> Core.ROTATE_90_COUNTERCLOCKWISE
                else -> null
            }
            if (code != null) Core.rotate(bgr, bgr, code)
            if (bgr.cols() > maxWidth) {
                val scale = maxWidth.toDouble() / bgr.cols()
                Imgproc.resize(bgr, bgr, Size(maxWidth.toDouble(), Math.round(bgr.rows() * scale).toDouble()), 0.0, 0.0, Imgproc.INTER_AREA)
            }
            return bgr
        }
    }
}
