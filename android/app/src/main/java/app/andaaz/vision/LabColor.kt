package app.andaaz.vision

import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.Point
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/** CIE L*a*b* (D65): L in 0..100. */
data class Lab(val l: Double, val a: Double, val b: Double) {
    operator fun minus(o: Lab) = Lab(l - o.l, a - o.a, b - o.b)
    fun dot(o: Lab) = l * o.l + a * o.a + b * o.b

    /** sRGB as 0xAARRGGBB, for the doneness swatch. */
    fun toArgb(): Int {
        val m = Mat(1, 1, CvType.CV_32FC3, Scalar(l, a, b))
        val bgr = Mat()
        Imgproc.cvtColor(m, bgr, Imgproc.COLOR_Lab2BGR)
        val px = FloatArray(3).also { bgr.get(0, 0, it) }
        m.release(); bgr.release()
        fun c(v: Float) = (v.coerceIn(0f, 1f) * 255).roundToInt()
        return (0xFF shl 24) or (c(px[2]) shl 16) or (c(px[1]) shl 8) or c(px[0])
    }

    companion object {
        fun of(values: List<Double>?): Lab? = values?.takeIf { it.size == 3 }?.let { Lab(it[0], it[1], it[2]) }
    }
}

/**
 * CIEDE2000 colour difference (Sharma, Wu and Dalal 2005), a port of andaaz_metrology.color.ciede2000.
 * About 1 is just noticeable; the live doneness check accepts 6 (final cook step) to 8.
 */
fun ciede2000(x: Lab, y: Lab, kL: Double = 1.0, kC: Double = 1.0, kH: Double = 1.0): Double {
    val c1 = sqrt(x.a * x.a + x.b * x.b); val c2 = sqrt(y.a * y.a + y.b * y.b)
    val cBar7 = ((c1 + c2) / 2).pow(7)
    val g = 0.5 * (1 - sqrt(cBar7 / (cBar7 + 25.0.pow(7))))
    val a1 = (1 + g) * x.a; val a2 = (1 + g) * y.a
    val cp1 = sqrt(a1 * a1 + x.b * x.b); val cp2 = sqrt(a2 * a2 + y.b * y.b)
    fun hue(b: Double, ap: Double): Double = if (b == 0.0 && ap == 0.0) 0.0 else Math.toDegrees(atan2(b, ap)).let { if (it < 0) it + 360 else it }
    val hp1 = hue(x.b, a1); val hp2 = hue(y.b, a2)

    val dL = y.l - x.l
    val dC = cp2 - cp1
    var dh = 0.0
    if (cp1 * cp2 != 0.0) {
        dh = hp2 - hp1
        if (dh > 180) dh -= 360 else if (dh < -180) dh += 360
    }
    val dH = 2 * sqrt(cp1 * cp2) * sin(Math.toRadians(dh / 2))

    val lBar = (x.l + y.l) / 2
    val cpBar = (cp1 + cp2) / 2
    val hBar = when {
        cp1 * cp2 == 0.0 -> hp1 + hp2
        abs(hp1 - hp2) <= 180 -> (hp1 + hp2) / 2
        hp1 + hp2 < 360 -> (hp1 + hp2 + 360) / 2
        else -> (hp1 + hp2 - 360) / 2
    }
    val t = 1 - 0.17 * cos(Math.toRadians(hBar - 30)) + 0.24 * cos(Math.toRadians(2 * hBar)) +
        0.32 * cos(Math.toRadians(3 * hBar + 6)) - 0.20 * cos(Math.toRadians(4 * hBar - 63))
    val dTheta = 30 * exp(-((hBar - 275) / 25).pow(2))
    val cpBar7 = cpBar.pow(7)
    val rC = 2 * sqrt(cpBar7 / (cpBar7 + 25.0.pow(7)))
    val sL = 1 + 0.015 * (lBar - 50).pow(2) / sqrt(20 + (lBar - 50).pow(2))
    val sC = 1 + 0.045 * cpBar
    val sH = 1 + 0.015 * cpBar * t
    val rT = -sin(Math.toRadians(2 * dTheta)) * rC
    val l = dL / (kL * sL); val c = dC / (kC * sC); val h = dH / (kH * sH)
    return sqrt(l * l + c * c + h * h + rT * c * h)
}

/**
 * Mean colour of the pan's contents, measured exactly the way the capture pipeline measured mom's
 * `done_when.color_ref_lab` (andaaz_metrology.color.mean_lab on the rim interior shrunk to 0.75, with
 * `reference_mask = surround_reference_mask(...)`), so the two numbers are comparable.
 *
 * White balance comes from the counter around the pan: a ring from 1.15 to 1.6 times the rim ellipse,
 * clipped to the frame, specular pixels left out. Its gray-world gains (clamped to 0.6..1.6) are applied to
 * the pan interior, specular highlights there are masked out, then the mean float L*a*b* is taken. This
 * removes the light's cast and keeps the food's own hue (orange carrot vs red-brown halwa).
 *
 * When too little of the ring is usable (pan filling the frame, ring off-screen or blown out) it falls back
 * to gray-world over the food itself, as the pipeline does; that mode pulls the food's hue toward grey.
 */
object PanColor {
    const val SHRINK = 0.75
    const val SURROUND_INNER = 1.15
    const val SURROUND_OUTER = 1.6
    const val SURROUND_MIN_PX = 400
    const val SURROUND_MIN_FRACTION = 0.15

    fun measure(bgr: Mat, rim: Ellipse): Lab? {
        val roi = Mat.zeros(bgr.size(), CvType.CV_8UC1)
        drawEllipse(roi, rim, SHRINK, 255.0)
        val ring = surround(bgr, rim)
        try {
            return measure(bgr, roi, ring)
        } finally {
            roi.release(); ring?.release()
        }
    }

    /**
     * The white-balance reference ring around [rim] (8-bit mask, specular pixels removed), or null when
     * fewer than max(400 px, 15 % of the ring's full area) are usable. Port of surround_reference_mask.
     */
    fun surround(bgr: Mat, rim: Ellipse): Mat? {
        val ring = Mat.zeros(bgr.size(), CvType.CV_8UC1)
        drawEllipse(ring, rim, SURROUND_OUTER, 255.0)
        drawEllipse(ring, rim, SURROUND_INNER, 0.0)
        val spec = specular(bgr)
        ring.setTo(Scalar(0.0), spec)
        spec.release()
        val fullArea = Math.PI * rim.a * rim.b * (SURROUND_OUTER * SURROUND_OUTER - SURROUND_INNER * SURROUND_INNER)
        if (Core.countNonZero(ring) < maxOf(SURROUND_MIN_PX.toDouble(), SURROUND_MIN_FRACTION * fullArea)) {
            ring.release()
            return null
        }
        return ring
    }

    /**
     * Mean L*a*b* over the non-zero pixels of [roi] (8-bit mask), or null when nothing usable is in it.
     * Gains come from the non-specular pixels of [reference] when given ("surround"), else from [roi] ("self").
     */
    fun measure(bgr: Mat, roi: Mat, reference: Mat? = null): Lab? {
        if (Core.countNonZero(roi) < 50) return null
        val spec = specular(bgr); val notSpec = Mat(); val valid = Mat(); val refValid = Mat()
        val f = Mat(); val lab = Mat()
        try {
            Core.bitwise_not(spec, notSpec)
            Core.bitwise_and(roi, notSpec, valid)
            val use = if (Core.countNonZero(valid) > 0) valid else roi

            val gainsFrom = if (reference != null && Core.countNonZero(reference) > 0) {
                Core.bitwise_and(reference, notSpec, refValid)
                if (Core.countNonZero(refValid) > 0) refValid else reference
            } else use
            val means = Core.mean(bgr, gainsFrom).`val`
            val gray = (means[0] + means[1] + means[2]) / 3
            val gains = DoubleArray(3) { c -> if (gray < 1e-6) 1.0 else (gray / maxOf(means[c], 1e-6)).coerceIn(0.6, 1.6) }

            bgr.convertTo(f, CvType.CV_32FC3)
            Core.multiply(f, Scalar(gains[0], gains[1], gains[2]), f)
            // The pipeline clips and truncates to uint8 (numpy astype) before converting: do the same.
            Core.subtract(f, Scalar(0.4999, 0.4999, 0.4999), f)
            val u8 = Mat().also { f.convertTo(it, CvType.CV_8UC3) } // rounds and saturates: floor of the original
            u8.convertTo(f, CvType.CV_32FC3, 1 / 255.0)
            u8.release()
            Imgproc.cvtColor(f, lab, Imgproc.COLOR_BGR2Lab)
            val m = Core.mean(lab, use).`val`
            return Lab(m[0], m[1], m[2])
        } finally {
            listOf(spec, notSpec, valid, refValid, f, lab).forEach(Mat::release)
        }
    }

    /** Specular highlights: V >= 245 and S <= 30. */
    private fun specular(bgr: Mat): Mat {
        val hsv = Mat(); val spec = Mat()
        Imgproc.cvtColor(bgr, hsv, Imgproc.COLOR_BGR2HSV)
        Core.inRange(hsv, Scalar(0.0, 0.0, 245.0), Scalar(180.0, 30.0, 255.0), spec)
        hsv.release()
        return spec
    }

    /** Filled ellipse at [k] times [rim]; centre and axes rounded half-to-even like the pipeline's int(round(x)). */
    private fun drawEllipse(mask: Mat, rim: Ellipse, k: Double, value: Double) {
        Imgproc.ellipse(mask, Point(Math.rint(rim.cx), Math.rint(rim.cy)),
            Size(maxOf(2.0, Math.rint(rim.a * k)), maxOf(2.0, Math.rint(rim.b * k))),
            rim.angleDeg, 0.0, 360.0, Scalar(value), -1)
    }
}
