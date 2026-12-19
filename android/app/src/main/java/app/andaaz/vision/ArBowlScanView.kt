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
import com.google.ar.core.ArCoreApk
import com.google.ar.core.Config
import com.google.ar.core.Coordinates2d
import com.google.ar.core.Frame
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
    private val samples = ArrayList<BowlSample>()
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
        if (!s.isDepthModeSupported(Config.DepthMode.AUTOMATIC) || sensorOrientation(s) != 90) { s.close(); return false }
        s.configure(Config(s).apply {
            depthMode = Config.DepthMode.AUTOMATIC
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
        val frame = try { s.update() } catch (e: Exception) { return }
        if (frame.hasDisplayGeometryChanged()) {
            frame.transformCoordinates2d(Coordinates2d.OPENGL_NORMALIZED_DEVICE_COORDINATES, quad,
                Coordinates2d.TEXTURE_NORMALIZED, uv)
        }
        if (frame.timestamp != 0L) drawBackground()
        if (done) return
        if (SystemClock.elapsedRealtime() - started > TIMEOUT_MS) { finish(BowlGeometry.combine(samples)); return }
        if (frame.camera.trackingState != TrackingState.TRACKING) { status("Move the phone a little over the empty katori"); return }
        if (frames++ % 3 == 0) measure(frame) // ~10 depth readings a second is plenty
    }

    private fun measure(frame: Frame) {
        val depth = try { frame.acquireDepthImage16Bits() } catch (e: NotYetAvailableException) {
            status("Move the phone a little over the empty katori"); return
        }
        val image = try { frame.acquireCameraImage() } catch (e: Exception) { depth.close(); return }
        val gray = Mat(); val upright = Mat()
        try {
            val w = image.width; val h = image.height
            val plane = image.planes[0]
            val bytes = ByteArray(w * h)
            val buf = plane.buffer
            for (row in 0 until h) { buf.position(row * plane.rowStride); buf.get(bytes, row * w, w) }
            gray.create(h, w, CvType.CV_8UC1); gray.put(0, 0, bytes)
            Core.rotate(gray, upright, Core.ROTATE_90_CLOCKWISE)
            val rim = finder.outermost(finder.find(upright))?.ellipse
            if (rim == null) { status("Show me the whole empty katori"); return }

            val dw = depth.width; val dh = depth.height
            val dp = depth.planes[0]
            val shorts = dp.buffer.order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
            val mm = ShortArray(dw * dh)
            for (row in 0 until dh) { shorts.position(row * dp.rowStride / 2); shorts.get(mm, row * dw, dw) }
            val k = frame.camera.imageIntrinsics
            val f = k.focalLength; val c = k.principalPoint; val dims = k.imageDimensions
            val sample = BowlGeometry.measure(rim, mm, dw, dh, Intrinsics(f[0].toDouble(), f[1].toDouble(),
                c[0].toDouble(), c[1].toDouble(), dims[0], dims[1]))
            if (sample != null) {
                samples += sample
                Log.i(TAG, "sample rim %.2f cm depth %.2f cm".format(sample.rimCm, sample.depthCm))
            }
            status("Measuring the katori… ${samples.size}/$SAMPLES")
            if (samples.size >= SAMPLES) finish(BowlGeometry.combine(samples))
        } finally { gray.release(); upright.release(); image.close(); depth.close() }
    }

    private fun finish(bowl: BowlPrior?) {
        if (done) return
        done = true
        Log.i(TAG, "bowl $bowl from ${samples.size} samples")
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
        const val SAMPLES = 8
        const val TIMEOUT_MS = 10_000L

        /** True when ARCore depth is installed on this phone (the check is cached by ARCore after the first call). */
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
