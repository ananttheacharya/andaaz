package app.andaaz.vision

import org.opencv.core.Mat
import org.opencv.core.MatOfFloat
import org.opencv.core.MatOfInt
import org.opencv.core.MatOfPoint
import org.opencv.core.MatOfPoint2f
import org.opencv.core.Point
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/** An ellipse found in the edge map, with the share of its perimeter that edges actually support. */
data class RimCandidate(val ellipse: Ellipse, val support: Double, val score: Double)

/**
 * Finds round rims (pan, kadhai, katori) as ellipses, the phone-sized version of
 * andaaz_metrology.ellipse.detect_rim_ellipse:
 *
 * 1. Canny edges with thresholds from the median brightness, and their contours.
 * 2. Hypotheses: a direct fit (cv::fitEllipse) on each long contour, and on sub-arcs of it, because a
 *    hand or a spoon over the rim merges into the rim's contour and spoils a whole-contour fit.
 * 3. Each hypothesis is refit on every edge point that lies near it (one RANSAC-style refinement), then
 *    scored by **support**: the share of its whole perimeter that lies on an edge. Scoring the perimeter,
 *    not the contour it came from, lets a rim broken by a hand still win on the arcs that are visible.
 */
class RimFinder(
    private val minAxisFrac: Double = 0.08,   // semi-major axis, as a share of the frame width
    private val maxAxisFrac: Double = 0.60,
    private val minRatio: Double = 0.18,      // b/a: flatter than this is a shelf edge, not a rim
    private val minSupport: Double = 0.45,
    private val samples: Int = 96,
    private val maxContours: Int = 30,
) {
    /** Canny edges with thresholds from the median brightness; [capped] keeps them low for a bright scene. */
    fun edges(gray: Mat, capped: Boolean = false): Mat {
        val blur = Mat(); val e = Mat()
        Imgproc.GaussianBlur(gray, blur, Size(5.0, 5.0), 1.2)
        val m = median(blur)
        if (capped) Imgproc.Canny(blur, e, (0.66 * m).coerceIn(10.0, 50.0), (1.33 * m).coerceIn(40.0, 100.0))
        else Imgproc.Canny(blur, e, maxOf(10.0, 0.66 * m), minOf(255.0, maxOf(40.0, 1.33 * m)))
        blur.release()
        return e
    }

    /**
     * Every plausible rim in [gray], best first. [inside], when given, keeps only ellipses whose centre is
     * inside it and whose size is at most [maxInsideFrac] of it.
     */
    fun find(gray: Mat, inside: Ellipse? = null, maxInsideFrac: Double = 0.99): List<RimCandidate> {
        val found = find(gray, inside, maxInsideFrac, capped = false)
        // A bright wall or counter pushes the median up and erases a steel rim's softer edge. Lower thresholds
        // only when no clear level rim was found: on a normal scene they merge rims with nearby clutter.
        if (found.any { it.support >= 0.6 && abs(tilt(it.ellipse.angleDeg)) <= 25 }) return found
        return dedupe((found + find(gray, inside, maxInsideFrac, capped = true)).sortedByDescending { it.score })
    }

    private fun find(gray: Mat, inside: Ellipse?, maxInsideFrac: Double, capped: Boolean): List<RimCandidate> {
        val edges = edges(gray, capped)
        val map = EdgeMap.of(edges)
        val contours = ArrayList<MatOfPoint>()
        val hierarchy = Mat()
        Imgproc.findContours(edges, contours, hierarchy, Imgproc.RETR_LIST, Imgproc.CHAIN_APPROX_NONE)
        edges.release(); hierarchy.release()

        val w = gray.cols(); val h = gray.rows()
        val minA = minAxisFrac * w
        val long = contours.map { it.toArray().also { _ -> it.release() } }
            .filter { it.size >= 25 && extent(it) >= minA }
            .sortedByDescending { it.size }
            .take(maxContours)
        val allPoints = long.flatMap { it.asList() }

        fun plausible(e: Ellipse): Boolean =
            e.a.isFinite() && e.b.isFinite() && e.b > 1 && e.a >= minA && e.a <= maxAxisFrac * w && e.ratio >= minRatio &&
                e.cx in 0.0..w.toDouble() && e.cy in 0.0..h.toDouble() &&
                (inside == null || (RimFinder.contains(inside, e.cx, e.cy) && e.a <= inside.a * maxInsideFrac))

        val out = ArrayList<RimCandidate>()
        for (pts in long) {
            for (arc in arcs(pts)) {
                val first = fit(arc) ?: continue
                if (!plausible(first)) continue
                // Refit on every edge point near this hypothesis, from any contour, twice, tightening the band.
                var e = first
                for (band in doubleArrayOf(INLIER_PX, INLIER_PX * 0.6)) {
                    // Hoist the rotation out of the point loop. Refitting uses the same radial error as distance().
                    val r = Math.toRadians(e.angleDeg)
                    val c = cos(r); val s = sin(r)
                    val near = allPoints.filter {
                        val dx = it.x - e.cx; val dy = it.y - e.cy
                        val u = (dx * c + dy * s) / e.a
                        val v = (dy * c - dx * s) / e.b
                        abs(sqrt(u * u + v * v) - 1) * e.b <= band
                    }
                    e = (if (near.size >= 20) fit(near) else null)?.takeIf(::plausible) ?: e
                }
                val support = support(e, map)
                // The phone is held upright, so a rim's long axis is near level; steeply tilted fits are scale panels and shelves.
                if (support >= minSupport) out += RimCandidate(e, support, support * sqrt(e.a) * (1 - abs(tilt(e.angleDeg)) / 120))
            }
        }
        return dedupe(out.sortedByDescending { it.score })
    }

    /**
     * The outermost of a set of concentric rims: a bowl's own rim, not the surface of what is in it or
     * the base seen through it, when the outer one is reasonably supported too.
     */
    fun outermost(cands: List<RimCandidate>): RimCandidate? {
        var best = cands.firstOrNull() ?: return null
        while (true) {
            val outer = cands.filter { it.ellipse.a > best.ellipse.a * 1.04 && contains(it.ellipse, best.ellipse.cx, best.ellipse.cy) &&
                it.support >= 0.6 }.maxByOrNull { it.ellipse.a } ?: return best
            best = outer
        }
    }

    private fun tilt(deg: Double): Double { var d = deg % 180; if (d > 90) d -= 180; if (d < -90) d += 180; return d }

    /** Fast path for a propped phone. Refit when a majority of the original rim no longer has edges. */
    fun stillVisible(gray: Mat, rim: Ellipse): Boolean {
        val edges = edges(gray)
        return try { support(rim, EdgeMap.of(edges)) >= 0.58 } finally { edges.release() }
    }

    /** The whole contour, plus overlapping thirds and halves of it when it is long enough to have them. */
    private fun arcs(pts: Array<Point>): List<List<Point>> {
        val all = pts.asList()
        if (pts.size < 90) return listOf(all)
        val out = mutableListOf(all)
        for (parts in listOf(2, 3)) {
            val len = pts.size / parts
            var start = 0
            while (start + len <= pts.size) { out += all.subList(start, start + len); start += len / 2 }
        }
        return out
    }

    private fun fit(points: List<Point>): Ellipse? {
        if (points.size < 6) return null
        val m = MatOfPoint2f(*points.toTypedArray())
        return try { Ellipse.of(Imgproc.fitEllipse(m)) } catch (_: Exception) { null } finally { m.release() }
    }

    /** Share of [samples] points on the ellipse, within the frame, that fall on an edge pixel. */
    private fun support(e: Ellipse, map: EdgeMap): Double {
        var seen = 0; var hit = 0
        for (i in 0 until samples) {
            val (x, y) = e.point(2 * PI * i / samples)
            if (!map.inFrame(x, y)) continue
            seen++
            if (map.near(x, y)) hit++
        }
        // A rim mostly out of frame can't be trusted, however well its visible part fits.
        return if (seen < samples * 0.6) 0.0 else hit.toDouble() / samples
    }

    private fun dedupe(sorted: List<RimCandidate>): List<RimCandidate> {
        val kept = ArrayList<RimCandidate>()
        for (c in sorted) if (kept.none { it.ellipse.near(c.ellipse, 0.12, 0.12) }) kept += c
        return kept
    }

    companion object {
        const val INLIER_PX = 2.5

        fun contains(e: Ellipse, x: Double, y: Double): Boolean = radial(e, x, y) <= 1.0

        /** sqrt(u²/a² + v²/b²): 1 on the ellipse, < 1 inside. */
        fun radial(e: Ellipse, x: Double, y: Double): Double {
            val r = Math.toRadians(e.angleDeg)
            val dx = x - e.cx; val dy = y - e.cy
            val u = dx * cos(r) + dy * sin(r)
            val v = -dx * sin(r) + dy * cos(r)
            return sqrt((u * u) / (e.a * e.a) + (v * v) / (e.b * e.b))
        }

        /** Approximate pixel distance from a point to the ellipse (exact on a circle, close for rims). */
        fun distance(e: Ellipse, p: Point): Double = abs(radial(e, p.x, p.y) - 1) * e.b

        private fun extent(pts: Array<Point>): Double {
            var x0 = Double.MAX_VALUE; var x1 = -Double.MAX_VALUE; var y0 = Double.MAX_VALUE; var y1 = -Double.MAX_VALUE
            for (p in pts) { x0 = minOf(x0, p.x); x1 = maxOf(x1, p.x); y0 = minOf(y0, p.y); y1 = maxOf(y1, p.y) }
            return maxOf(x1 - x0, y1 - y0)
        }

        private fun median(gray: Mat): Double {
            val hist = Mat()
            val channel = MatOfInt(0); val mask = Mat(); val bins = MatOfInt(256); val range = MatOfFloat(0f, 256f)
            try { Imgproc.calcHist(listOf(gray), channel, mask, hist, bins, range) }
            finally { channel.release(); mask.release(); bins.release(); range.release() }
            val counts = FloatArray(256).also { hist.get(0, 0, it) }
            hist.release()
            val half = gray.total() / 2.0
            var acc = 0.0
            for (i in 0 until 256) { acc += counts[i]; if (acc >= half) return i.toDouble() }
            return 128.0
        }
    }
}

/** An edge image as a byte array, with a 1 px tolerance on lookups. */
class EdgeMap private constructor(private val bits: ByteArray, val width: Int, val height: Int) {
    fun inFrame(x: Double, y: Double) = x.roundToInt() in 0 until width && y.roundToInt() in 0 until height

    fun near(x: Double, y: Double): Boolean {
        val xi = x.roundToInt(); val yi = y.roundToInt()
        for (dy in -1..1) for (dx in -1..1) {
            val xx = xi + dx; val yy = yi + dy
            if (xx in 0 until width && yy in 0 until height && bits[yy * width + xx].toInt() != 0) return true
        }
        return false
    }

    companion object {
        fun of(edges: Mat) = EdgeMap(ByteArray(edges.cols() * edges.rows()).also { edges.get(0, 0, it) }, edges.cols(), edges.rows())
    }
}

/**
 * Keeps one rim steady across frames: small moves are smoothed, a jump to a different object needs
 * [switchFrames] agreeing detections, and a rim hidden for a moment (a hand over the pan) is held for
 * [holdFrames] frames before it is dropped.
 */
class RimTracker(private val alpha: Double = 0.5, private val holdFrames: Int = 6, private val switchFrames: Int = 2) {
    var rim: Ellipse? = null; private set
    private var missed = 0
    private var challenger: Ellipse? = null
    private var challengerCount = 0

    fun update(found: Ellipse?): Ellipse? {
        val cur = rim
        when {
            found == null -> if (++missed > holdFrames) { rim = null; missed = 0 }
            cur == null -> { rim = found; missed = 0 }
            cur.near(found) -> {
                rim = Ellipse(mix(cur.cx, found.cx), mix(cur.cy, found.cy), mix(cur.a, found.a), mix(cur.b, found.b), mixAngle(cur.angleDeg, found.angleDeg))
                missed = 0; challenger = null; challengerCount = 0
            }
            else -> {
                val ch = challenger
                challengerCount = if (ch != null && ch.near(found)) challengerCount + 1 else 1
                challenger = found
                if (challengerCount >= switchFrames) { rim = found; missed = 0; challenger = null; challengerCount = 0 }
            }
        }
        return rim
    }

    fun reset() { rim = null; missed = 0; challenger = null; challengerCount = 0 }

    private fun mix(old: Double, new: Double) = old + alpha * (new - old)
    private fun mixAngle(old: Double, new: Double): Double {
        var d = new - old
        while (d > 90) d -= 180
        while (d < -90) d += 180
        return old + alpha * d
    }
}
