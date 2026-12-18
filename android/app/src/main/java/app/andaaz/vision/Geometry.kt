package app.andaaz.vision

import org.opencv.core.RotatedRect
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin

/**
 * An ellipse in analysis-frame pixels: centre, semi-axes with [a] >= [b], and the major axis angle in degrees.
 * A round pan or katori seen from a propped phone is a rim ellipse; [ratio] = b/a is the sine of the viewing elevation.
 */
data class Ellipse(val cx: Double, val cy: Double, val a: Double, val b: Double, val angleDeg: Double) {
    val ratio: Double get() = b / a

    /** Unit vector along the minor axis pointing down the image: where a lower circle of the same bowl appears. */
    val down: Pair<Double, Double>
        get() {
            val r = Math.toRadians(angleDeg)
            return if (cos(r) >= 0) Pair(-sin(r), cos(r)) else Pair(sin(r), -cos(r))
        }

    /** A point on the ellipse at parameter [t] (radians). */
    fun point(t: Double): Pair<Double, Double> {
        val r = Math.toRadians(angleDeg)
        val x = a * cos(t); val y = b * sin(t)
        return Pair(cx + x * cos(r) - y * sin(r), cy + x * sin(r) + y * cos(r))
    }

    /** The same ellipse with both axes scaled by [k] about its centre. */
    fun scaled(k: Double) = copy(a = a * k, b = b * k)

    /** Close enough to be the same rim seen in the next frame. */
    fun near(o: Ellipse, centreTol: Double = 0.2, sizeTol: Double = 0.2): Boolean =
        hypot(cx - o.cx, cy - o.cy) <= centreTol * maxOf(a, o.a) && abs(a - o.a) <= sizeTol * maxOf(a, o.a)

    /** Normalised to the frame, for the overlay: both axes divided by the frame width (the preview scales uniformly). */
    fun normalised(width: Int, height: Int) = OvalN(cx / width, cy / height, a / width, b / width, angleDeg)

    companion object {
        fun of(r: RotatedRect): Ellipse {
            val w = r.size.width / 2; val h = r.size.height / 2
            return if (w >= h) Ellipse(r.center.x, r.center.y, w, h, normAngle(r.angle)) else Ellipse(r.center.x, r.center.y, h, w, normAngle(r.angle + 90))
        }

        /** An ellipse's axis angle is only defined modulo 180°: keep it in (−90, 90] so "down" stays down. */
        fun normAngle(deg: Double): Double {
            var d = deg % 180
            if (d > 90) d -= 180
            if (d <= -90) d += 180
            return d
        }
    }
}

/** An ellipse in overlay coordinates: cx by frame width, cy by frame height, both radii by frame width. */
data class OvalN(val cx: Double, val cy: Double, val rx: Double, val ry: Double, val angleDeg: Double)
