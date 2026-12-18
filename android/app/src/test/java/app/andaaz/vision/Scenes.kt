package app.andaaz.vision

import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.MatOfPoint
import org.opencv.core.Point
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import kotlin.math.cos
import kotlin.math.sin

/**
 * Synthetic kitchen frames for the vision tests, 480×360 BGR. Bowls are drawn from an explicit
 * orthographic projection of a 3D frustum seen from [elevDeg] above the horizontal, independent of
 * FillLevel's own model, so the tests check detection and the geometry rather than echo them.
 */
object Scenes {
    const val W = 480
    const val H = 360
    val COUNTER = Scalar(150.0, 165.0, 180.0)
    val STEEL = Scalar(115.0, 118.0, 122.0)
    val STEEL_RIM = Scalar(215.0, 215.0, 220.0)

    fun counter(seed: Long = 1, noise: Double = 10.0): Mat {
        val m = Mat(H, W, CvType.CV_8UC3, COUNTER)
        val n = Mat(H, W, CvType.CV_16SC3)
        Core.setRNGSeed(seed.toInt())
        Core.randn(n, 0.0, noise)
        val f = Mat(); m.convertTo(f, CvType.CV_16SC3); Core.add(f, n, f); f.convertTo(m, CvType.CV_8UC3)
        // Tile grout: texture so the frame is sharp, but straight lines, never a closed ellipse.
        for (x in 0 until W step 60) Imgproc.line(m, Point(x.toDouble(), 0.0), Point(x.toDouble(), H.toDouble()), Scalar(120.0, 130.0, 140.0), 1)
        for (y in 0 until H step 60) Imgproc.line(m, Point(0.0, y.toDouble()), Point(W.toDouble(), y.toDouble()), Scalar(120.0, 130.0, 140.0), 1)
        n.release(); f.release()
        return m
    }

    /** A pan seen from above at an angle, full of [food]. Returns the true rim ellipse too. */
    fun pan(food: Scalar, cx: Double = 240.0, cy: Double = 190.0, a: Double = 140.0, ratio: Double = 0.6, seed: Long = 1): Pair<Mat, Ellipse> {
        val m = counter(seed)
        val c = Point(cx, cy)
        Imgproc.ellipse(m, Point(cx, cy + 18), Size(a + 4, a * ratio + 4), 0.0, 0.0, 360.0, Scalar(40.0, 40.0, 45.0), -1) // body
        Imgproc.ellipse(m, c, Size(a, a * ratio), 0.0, 0.0, 360.0, Scalar(55.0, 55.0, 60.0), -1)                      // wall
        Imgproc.ellipse(m, c, Size(a * 0.9, a * ratio * 0.9), 0.0, 0.0, 360.0, food, -1)                              // contents
        Imgproc.ellipse(m, c, Size(a, a * ratio), 0.0, 0.0, 360.0, STEEL_RIM, 3)                                      // rim
        // A little texture on the food, as halwa or onions have.
        val n = Mat(H, W, CvType.CV_16SC3); Core.randn(n, 0.0, 6.0)
        val f = Mat(); m.convertTo(f, CvType.CV_16SC3); Core.add(f, n, f); f.convertTo(m, CvType.CV_8UC3)
        n.release(); f.release()
        return m to Ellipse(cx, cy, a, a * ratio, 0.0)
    }

    /**
     * A katori (rim radius 1, base [baseRatio], depth 2·[depthRatio]) seen from [elevDeg], rim radius
     * [scalePx] px, filled to height fraction [fill] with [liquid] (null fill = empty, the base shows).
     */
    fun katori(fill: Double?, elevDeg: Double = 50.0, scalePx: Double = 110.0, liquid: Scalar = Scalar(238.0, 242.0, 245.0),
               baseRatio: Double = 0.75, depthRatio: Double = 0.45, seed: Long = 2, ripple: Long? = null): Pair<Mat, Ellipse> {
        val m = counter(seed)
        val s = sin(Math.toRadians(elevDeg)); val k = cos(Math.toRadians(elevDeg))
        val depth = 2 * depthRatio
        val cx = 240.0; val cy = 150.0
        // A circle of radius r at height z (0 = base, depth = rim) projects to centre (cx, cy + (depth − z)·k·scale).
        fun ring(r: Double, z: Double) = Ellipse(cx, cy + (depth - z) * k * scalePx, r * scalePx, r * scalePx * s, 0.0)
        val rim = ring(1.0, depth)
        val base = ring(baseRatio, 0.0)
        // Outer body: the hull of rim and base.
        val hull = (0 until 72).flatMap { i -> val t = i * Math.PI / 36; listOf(rim.point(t), base.point(t)) }
            .map { Point(it.first, it.second) }
        val pts = MatOfPoint(*hull.toTypedArray())
        val hullPts = MatOfPoint(); val idx = org.opencv.core.MatOfInt()
        Imgproc.convexHull(pts, idx)
        hullPts.fromList(idx.toList().map { hull[it] })
        Imgproc.fillConvexPoly(m, hullPts, Scalar(95.0, 98.0, 102.0))
        // Inside: steel wall; what lies below the rim is only seen through the rim's opening.
        val opening = Mat.zeros(H, W, CvType.CV_8UC1)
        draw(opening, rim, Scalar(255.0), -1)
        val inner = Mat(H, W, CvType.CV_8UC3, STEEL)
        if (fill == null) draw(inner, base, Scalar(135.0, 138.0, 142.0), -1)
        else draw(inner, ring(baseRatio + (1 - baseRatio) * fill, fill * depth), liquid, -1)
        if (fill != null && ripple != null) {
            // Ripples on the surface: speckle that changes from frame to frame, only where the liquid is.
            val surf = Mat.zeros(H, W, CvType.CV_8UC1)
            draw(surf, ring(baseRatio + (1 - baseRatio) * fill, fill * depth), Scalar(255.0), -1)
            val n = Mat(H, W, CvType.CV_16SC3)
            Core.setRNGSeed(ripple.toInt() + 1000)
            Core.randn(n, 0.0, 28.0)
            Imgproc.GaussianBlur(n, n, Size(5.0, 5.0), 1.5)
            val f = Mat(); inner.convertTo(f, CvType.CV_16SC3); Core.add(f, n, f, surf); f.convertTo(inner, CvType.CV_8UC3)
            surf.release(); n.release(); f.release()
        }
        inner.copyTo(m, opening)
        // The rolled lip sits on the wall, outside the opening: liquid at the brim meets its inner edge.
        draw(m, rim.scaled((rim.a + 1.5) / rim.a), STEEL_RIM, 3)
        opening.release(); inner.release(); pts.release(); hullPts.release(); idx.release()
        return m to rim
    }

    fun draw(m: Mat, e: Ellipse, colour: Scalar, thickness: Int) =
        Imgproc.ellipse(m, Point(e.cx, e.cy), Size(e.a, e.b), e.angleDeg, 0.0, 360.0, colour, thickness)

    /** A hand-coloured blob across part of the frame (a hand over the pan). */
    fun hand(m: Mat, x: Double, y: Double) {
        Imgproc.ellipse(m, Point(x, y), Size(45.0, 70.0), 30.0, 0.0, 360.0, Scalar(120.0, 160.0, 210.0), -1)
    }

    fun gray(bgr: Mat): Mat = Mat().also { Imgproc.cvtColor(bgr, it, Imgproc.COLOR_BGR2GRAY) }
}
