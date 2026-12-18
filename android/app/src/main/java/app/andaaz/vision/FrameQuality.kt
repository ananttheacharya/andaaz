package app.andaaz.vision

import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.MatOfDouble
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import kotlin.math.hypot
import kotlin.math.roundToInt

/** kitchen_state.quality for one frame; fields follow schemas/kitchen_state.schema.json where they overlap. */
data class Quality(
    val sharpness: Double,   // variance of the Laplacian (higher = sharper)
    val brightness: Double,  // mean luma, 0..1
    val darkFrac: Double,    // share of pixels below 25/255
    val glareFrac: Double,   // share of pixels at 250/255 or above
    val motion: Double,      // global shift from the previous frame (phase correlation), as a share of the frame width
) {
    val issue: QualityIssue? get() = QualityIssue.of(this)
}

/** Why a frame can't be trusted for a measurement, in the order the learner should fix it. */
enum class QualityIssue(val text: String) {
    Dark("It's too dark for me to see the pan. Can you switch on a light?"),
    Glare("There's a lot of glare. Tilt the phone a little away from the light."),
    Moving("Keep the phone still for a moment."),
    Blurry("The camera looks blurry. Wipe the lens, steam can fog it.");

    companion object {
        // Tuned on 480 px wide analysis frames (see VisionTest); revisit on real kitchen recordings.
        const val MIN_BRIGHTNESS = 0.14
        const val MAX_DARK_FRAC = 0.65
        const val MAX_GLARE_FRAC = 0.30
        const val MAX_MOTION = 0.02 // about 10 px between analysis frames at 480 px
        const val MIN_SHARPNESS = 18.0

        fun of(q: Quality): QualityIssue? = when {
            q.brightness < MIN_BRIGHTNESS || q.darkFrac > MAX_DARK_FRAC -> Dark
            q.glareFrac > MAX_GLARE_FRAC -> Glare
            q.motion > MAX_MOTION -> Moving
            q.sharpness < MIN_SHARPNESS -> Blurry
            else -> null
        }
    }
}

object FrameQuality {
    /** Phase-correlation peak below which there is no common shift to speak of (measured: new content ≈ 0.004, real shifts ≥ 0.7). */
    const val MIN_RESPONSE = 0.2

    /** [gray] is the 8-bit analysis frame; [previous] the last one (same size) or null. */
    fun measure(gray: Mat, previous: Mat?): Quality {
        val lap = Mat(); val mean = MatOfDouble(); val std = MatOfDouble(); val tmp = Mat()
        try {
            Imgproc.Laplacian(gray, lap, CvType.CV_64F)
            Core.meanStdDev(lap, mean, std)
            val sharp = std.toArray()[0].let { it * it }
            val total = gray.total().toDouble()
            val brightness = Core.mean(gray).`val`[0] / 255
            Imgproc.threshold(gray, tmp, 24.0, 255.0, Imgproc.THRESH_BINARY_INV)
            val dark = Core.countNonZero(tmp) / total
            Imgproc.threshold(gray, tmp, 249.0, 255.0, Imgproc.THRESH_BINARY)
            val glare = Core.countNonZero(tmp) / total
            val motion = if (previous != null && previous.size() == gray.size()) globalShift(previous, gray) else 0.0
            return Quality(sharp, brightness, dark, glare, motion)
        } finally {
            lap.release(); mean.release(); std.release(); tmp.release()
        }
    }

    /**
     * How far the whole picture moved, by phase correlation on a small copy. A shaking phone shifts
     * everything; stirring or the food changing colour changes one region and barely moves the peak,
     * which a plain frame difference can't tell apart.
     */
    fun globalShift(previous: Mat, gray: Mat): Double {
        val w = 160.0
        val size = Size(w, (w * gray.rows() / gray.cols()).roundToInt().toDouble())
        val a = Mat(); val b = Mat(); val fa = Mat(); val fb = Mat(); val win = Mat()
        try {
            Imgproc.resize(previous, a, size, 0.0, 0.0, Imgproc.INTER_AREA)
            Imgproc.resize(gray, b, size, 0.0, 0.0, Imgproc.INTER_AREA)
            a.convertTo(fa, CvType.CV_32F); b.convertTo(fb, CvType.CV_32F)
            Imgproc.createHanningWindow(win, size, CvType.CV_32F)
            val response = DoubleArray(1)
            val shift = Imgproc.phaseCorrelate(fa, fb, win, response)
            // A weak peak means the picture changed (a pan came into view), not that it moved: no motion.
            return if (response[0] < MIN_RESPONSE) 0.0 else hypot(shift.x, shift.y) / w
        } finally {
            listOf(a, b, fa, fb, win).forEach(Mat::release)
        }
    }
}
