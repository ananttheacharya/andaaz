package app.andaaz.vision

import android.annotation.SuppressLint
import android.content.Context
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.opengl.GLES11Ext
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.Surface
import app.andaaz.BuildConfig
import com.google.ar.core.ArCoreApk
import com.google.ar.core.Config
import com.google.ar.core.Coordinates2d
import com.google.ar.core.Frame
import com.google.ar.core.Plane
import com.google.ar.core.Session
import com.google.ar.core.TrackingState
import com.google.ar.core.exceptions.CameraNotAvailableException
import com.google.ar.core.exceptions.NotYetAvailableException
import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.concurrent.thread

/**
 * Measures the empty bowl in 3D for a few seconds with ARCore depth, then hands the camera back to CameraX.
 * ARCore owns the camera while it runs, so live mode shows this view in place of its preview during the scan.
 * [onDone] gets the bowl ([BowlGeometry.combine]) or null (no depth, no bowl found in time): then the
 * engine keeps its assumed katori.
 */
@SuppressLint("ViewConstructor")
class ArBowlScanView(
    context: Context,
    private val onStatus: (String) -> Unit,
    private val onDone: (BowlPrior?) -> Unit,
) : GLSurfaceView(context), GLSurfaceView.Renderer {
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var session: Session? = null
    private val finder = RimFinder()
    private val views = MultiViewBowl()
    private val shots = ArrayList<ScanShot>()
    @Volatile private var measuring = false
    private var hasDepth = false
    private var lastTimestamp = 0L
    private var started = 0L
    private var frames = 0
    @Volatile private var done = false
    private var texture = 0
    private var program = 0
    private val quad: FloatBuffer = floats(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)
    private val uv: FloatBuffer = floats(0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f)

    init {
        setEGLContextClientVersion(2)
        preserveEGLContextOnPause = true
        setRenderer(this)
        renderMode = RENDERMODE_CONTINUOUSLY
    }

    /** Opens ARCore; false when this phone can't scan (then nothing was opened). */
    fun start(): Boolean {
        val s = try {
            if (ArCoreApk.getInstance().checkAvailability(context) != ArCoreApk.Availability.SUPPORTED_INSTALLED) return false
            Session(context)
        } catch (e: Exception) { Log.w(TAG, "no ARCore session", e); return false }
        hasDepth = s.isDepthModeSupported(Config.DepthMode.AUTOMATIC)
        if (sensorOrientation(s) != 90) { s.close(); return false }
        s.configure(Config(s).apply {
            if (hasDepth) depthMode = Config.DepthMode.AUTOMATIC
            focusMode = Config.FocusMode.AUTO
            updateMode = Config.UpdateMode.LATEST_CAMERA_IMAGE
        })
        session = s
        started = SystemClock.elapsedRealtime()
        resumeSession(attempts = 5)
        onResume()
        return true
    }

    // CameraX may still be closing the camera when the scan starts: retry briefly.
    private fun resumeSession(attempts: Int) {
        val s = session ?: return
        try { s.resume() } catch (e: CameraNotAvailableException) {
            if (attempts > 1) main.postDelayed({ resumeSession(attempts - 1) }, 300) else finish(null)
        }
    }

    /** Closes ARCore and frees the camera. Safe to call twice. */
    fun stop() {
        done = true
        main.removeCallbacksAndMessages(null)
        onPause()
        session?.let { it.pause(); it.close() }
        session = null
    }

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        texture = ids[0]
        GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, texture)
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
        program = GLES20.glCreateProgram().also { p ->
            GLES20.glAttachShader(p, shader(GLES20.GL_VERTEX_SHADER,
                "attribute vec4 a_Pos; attribute vec2 a_Uv; varying vec2 v_Uv; void main() { gl_Position = a_Pos; v_Uv = a_Uv; }"))
            GLES20.glAttachShader(p, shader(GLES20.GL_FRAGMENT_SHADER,
                "#extension GL_OES_EGL_image_external : require\nprecision mediump float; varying vec2 v_Uv; " +
                    "uniform samplerExternalOES u_Tex; void main() { gl_FragColor = texture2D(u_Tex, v_Uv); }"))
            GLES20.glLinkProgram(p)
        }
        session?.setCameraTextureName(texture)
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        GLES20.glViewport(0, 0, width, height)
        session?.setDisplayGeometry(Surface.ROTATION_0, width, height) // live mode is portrait-only
    }

    override fun onDrawFrame(gl: GL10?) {
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        val s = session ?: return
        if (done) return
        if (!measuring && SystemClock.elapsedRealtime() - started > TIMEOUT_MS) { completeScan(); return }
        val frame = try { s.update() } catch (e: Exception) { return }
        if (frame.hasDisplayGeometryChanged()) {
            frame.transformCoordinates2d(Coordinates2d.OPENGL_NORMALIZED_DEVICE_COORDINATES, quad,
                Coordinates2d.TEXTURE_NORMALIZED, uv)
        }
        if (frame.timestamp != 0L) drawBackground()
        if (frame.timestamp == lastTimestamp) return
        lastTimestamp = frame.timestamp
        if (frame.camera.trackingState != TrackingState.TRACKING) { status("Move sideways"); return }
        if (!measuring && frames++ % 3 == 0) measure(frame) // ~10 depth readings a second is plenty
    }

    private fun measure(frame: Frame) {
        val image = try { frame.acquireCameraImage() } catch (e: Exception) { return }
        val gray = Mat(); val upright = Mat()
        try {
            val w = image.width; val h = image.height
            val plane = image.planes[0]
            val bytes = ByteArray(w * h)
            val buf = plane.buffer
            for (row in 0 until h) { buf.position(row * plane.rowStride); buf.get(bytes, row * w, w) }
            gray.create(h, w, CvType.CV_8UC1); gray.put(0, 0, bytes)
            Core.rotate(gray, upright, Core.ROTATE_90_CLOCKWISE)
            // Portrait CPU images include more scene than the preview. Exclude small controls on the scale.
            val rim = finder.outermost(finder.find(upright).filter {
                val e = it.ellipse
                e.a >= 0.14*h && e.cy in 0.2*w..0.76*w && e.ratio >= 0.28 &&
                    e.cx - e.a >= 0 && e.cx + e.a < h && it.support >= 0.55
            })?.ellipse
            if (rim == null) { status("Centre the rim"); return }
            val k = frame.camera.imageIntrinsics
            val f = k.focalLength; val c = k.principalPoint
            val intrinsics = Intrinsics(f[0].toDouble(), f[1].toDouble(), c[0].toDouble(), c[1].toDouble(), w, h)
            val pose = frame.camera.pose
            val rays = ArrayList<GroundPoint>()
            for (i in 0 until 36) {
                val (xp, yp) = rim.point(i * Math.PI / 18)
                // Undo portrait rotation, then convert sensor right/down/forward to ARCore right/up/back.
                val ray = pose.rotateVector(floatArrayOf(((yp-c[0])/f[0]).toFloat(),
                    ((xp + c[1] - h + 1)/f[1]).toFloat(), -1f))
                if (ray[1] >= -0.08f) continue
                rays += GroundPoint(-ray[0].toDouble()/ray[1], -ray[2].toDouble()/ray[1])
            }
            val origin = GroundPoint(pose.tx().toDouble(), pose.tz().toDouble())
            val shape = FillLevel.measureShape(upright, rim)
            val depth = if (hasDepth) depthSample(frame, rim, intrinsics) else null
            if (views.add(origin, pose.ty().toDouble(), rays, shape, depth)) {
                shots += ScanShot(BowlAi.jpeg(image), intrinsics, FloatArray(16).also { pose.toMatrix(it, 0) })
                Log.i(TAG, "view ${views.size} shape=$shape depth=$depth")
            }
            // Size comes from how the bowl shifts between views: ~11 cm of sliding read Bowl 1 18% large.
            val slid = spread()
            status(if (slid < MIN_SLIDE_M) "Keep sliding ${(slid * 100).toInt()}/${(MIN_SLIDE_M * 100).toInt()} cm"
                   else "Slide sideways ${views.size}")
            if (views.size >= 12 && slid >= MIN_SLIDE_M && views.rim() != null) completeScan()
        } catch (e: RuntimeException) {
            Log.w(TAG, "skipped view", e)
        } finally { gray.release(); upright.release(); image.close() }
    }

    private fun depthSample(frame: Frame, rim: Ellipse, k: Intrinsics): BowlSample? {
        val depth = try { frame.acquireDepthImage16Bits() } catch (_: NotYetAvailableException) { return null }
        try {
            val dw = depth.width; val dh = depth.height
            val dp = depth.planes[0]
            val shorts = dp.buffer.order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
            val mm = ShortArray(dw * dh)
            for (row in 0 until dh) { shorts.position(row * dp.rowStride / 2); shorts.get(mm, row * dw, dw) }
            return BowlGeometry.measure(rim, mm, dw, dh, k)
        } finally { depth.close() }
    }

    private fun completeScan() {
        if (measuring) return
        measuring = true
        val fit = views.fit()
        val rim = views.rim()
        Log.i(TAG, "multi-view fit=$fit rim=$rim")
        if (rim == null) { finish(fit?.bowl); return }
        status("Measuring the bowl")
        val picked = rim.inliers.map { shots[it] }
        val table = session?.let { tableY(it, rim) }
        Log.i(TAG, "slid ${spread()} m, table y=$table")
        thread(name = "bowl-ai") { finish(BowlAi.measure(BuildConfig.BOWL_AI_URL, rim, picked, table) ?: fit?.bowl) }
    }

    /** Widest horizontal distance between two accepted camera positions, metres. */
    private fun spread(): Double {
        var best = 0.0
        for (a in shots) for (b in shots)
            best = maxOf(best, Math.hypot((a.pose[12] - b.pose[12]).toDouble(), (a.pose[14] - b.pose[14]).toDouble()))
        return best
    }

    /** Height of the ARCore surface just under the rim: recorded with the scan to test anchoring the size to it. */
    private fun tableY(s: Session, rim: MultiViewBowl.RimFit): Double? = s.getAllTrackables(Plane::class.java)
        .filter { it.trackingState == TrackingState.TRACKING && it.subsumedBy == null &&
            it.type == Plane.Type.HORIZONTAL_UPWARD_FACING }
        .map { it.centerPose.ty().toDouble() }
        .filter { it in rim.h - 0.2..rim.h - 0.005 }
        .maxOrNull()

    private fun finish(bowl: BowlPrior?) {
        if (done) return
        done = true
        Log.i(TAG, "bowl $bowl from ${views.size} samples")
        main.post { onDone(bowl) }
    }

    private fun status(text: String) = main.post { if (!done) onStatus(text) }

    private fun drawBackground() {
        GLES20.glUseProgram(program)
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, texture)
        val pos = GLES20.glGetAttribLocation(program, "a_Pos"); val tex = GLES20.glGetAttribLocation(program, "a_Uv")
        quad.position(0); uv.position(0)
        GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 0, quad)
        GLES20.glVertexAttribPointer(tex, 2, GLES20.GL_FLOAT, false, 0, uv)
        GLES20.glEnableVertexAttribArray(pos); GLES20.glEnableVertexAttribArray(tex)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
        GLES20.glDisableVertexAttribArray(pos); GLES20.glDisableVertexAttribArray(tex)
    }

    // shortcut: the rim is found on the sensor image turned 90° clockwise, true for most phones' back camera
    // (OnePlus 9R included); others skip the scan. Upgrade: rotate by the sensor orientation.
    private fun sensorOrientation(s: Session): Int = try {
        (context.getSystemService(Context.CAMERA_SERVICE) as CameraManager)
            .getCameraCharacteristics(s.cameraConfig.cameraId).get(CameraCharacteristics.SENSOR_ORIENTATION) ?: -1
    } catch (e: Exception) { -1 }

    companion object {
        private const val TAG = "BowlScan"
        const val TIMEOUT_MS = 25_000L
        const val MIN_SLIDE_M = 0.2

        /** True when ARCore is installed on this phone (the check is cached by ARCore after the first call). */
        fun available(context: Context): Boolean = try {
            ArCoreApk.getInstance().checkAvailability(context) == ArCoreApk.Availability.SUPPORTED_INSTALLED
        } catch (e: Exception) { false }

        private fun shader(type: Int, src: String) = GLES20.glCreateShader(type).also {
            GLES20.glShaderSource(it, src); GLES20.glCompileShader(it)
        }

        private fun floats(vararg v: Float): FloatBuffer =
            ByteBuffer.allocateDirect(v.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply { put(v); position(0) }
    }
}
