package app.andaaz.vision

import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.Core
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sqrt

/** Pinhole intrinsics of the camera image the depth map is aligned to (pixels of that image). */
data class Intrinsics(val fx: Double, val fy: Double, val cx: Double, val cy: Double, val width: Int, val height: Int)

/** One depth frame's reading of an empty bowl, in cm: rim radius, inside depth, and the wall radius down it. */
data class BowlSample(val rimCm: Double, val depthCm: Double, val profile: DoubleArray)

/**
 * The empty bowl's real size and inside shape from a metric depth map (ARCore), so the fill line and its ml
 * hold for any bowl instead of an assumed katori.
 *
 * Image conventions: [Intrinsics] and the depth map are in the camera sensor's landscape frame; the rim
 * ellipse comes from [RimFinder] on the upright portrait frame, which is the sensor frame turned 90° clockwise.
 */
object BowlGeometry {
    const val BINS = 8

    fun measure(rimPortrait: Ellipse, depthMm: ShortArray, dw: Int, dh: Int, k: Intrinsics): BowlSample? {
        val w = k.width; val h = k.height
        // portrait (x', y') = (h - 1 - y, x)  <=>  sensor (x, y) = (y', h - 1 - x')
        fun toSensor(xp: Double, yp: Double) = yp to (h - 1 - xp)
        fun toPortrait(x: Double, y: Double) = (h - 1 - y) to x
        fun depthAt(x: Double, y: Double, spread: Int = 0): Double? {
            val dx = (x * dw / w).toInt(); val dy = (y * dh / h).toInt()
            var best = Int.MAX_VALUE
            for (j in -spread..spread) for (i in -spread..spread) {
                val px = dx + i; val py = dy + j
                if (px !in 0 until dw || py !in 0 until dh) continue
                val z = depthMm[py * dw + px].toInt() and 0xFFFF
                if (z in 1 until best) best = z
            }
            return if (best == Int.MAX_VALUE) null else best / 10.0 // cm
        }
        fun unproject(x: Double, y: Double, z: Double) = doubleArrayOf((x - k.cx) / k.fx * z, (y - k.cy) / k.fy * z, z)

        // 1. The rim in 3D. The nearest depth around each rim pixel is the lip, not the wall or the floor behind it.
        val rim = ArrayList<DoubleArray>()
        for (i in 0 until 72) {
            val (xp, yp) = rimPortrait.point(2 * PI * i / 72)
            val (x, y) = toSensor(xp, yp)
            val z = depthAt(x, y, spread = 1) ?: continue
            rim += unproject(x, y, z)
        }
        if (rim.size < 36) return null
        val c = DoubleArray(3) { a -> rim.sumOf { it[a] } / rim.size }
        var n = planeNormal(rim, c) ?: return null

        // 2. Inside points: depth pixels seen through the opening, as (depth below the rim, distance from its axis).
        val inside = ArrayList<DoubleArray>()
        for (py in 0 until dh) for (px in 0 until dw) {
            val z = (depthMm[py * dw + px].toInt() and 0xFFFF).takeIf { it > 0 }?.div(10.0) ?: continue
            val x = (px + 0.5) * w / dw; val y = (py + 0.5) * h / dh
            val (xp, yp) = toPortrait(x, y)
            if (RimFinder.radial(rimPortrait, xp, yp) > 0.9) continue
            val p = unproject(x, y, z)
            inside += doubleArrayOf(p[0] - c[0], p[1] - c[1], p[2] - c[2])
        }
        if (inside.size < 40) return null
        // The normal from the opening into the bowl: most of what is seen through it lies below the rim.
        if (inside.map { dot(it, n) }.sorted()[inside.size / 2] < 0) n = DoubleArray(3) { -n[it] }
        val rimCm = rim.map { inPlane(doubleArrayOf(it[0] - c[0], it[1] - c[1], it[2] - c[2]), n) }.sorted()[rim.size / 2]
        val zr = inside.map { dot(it, n) to inPlane(it, n) }.filter { (z, r) -> z > -0.3 && z < 2.5 * rimCm && r < 1.2 * rimCm }
        if (zr.size < 40) return null
        // Depth from the middle of the floor (robust to depth noise); a deep high percentile when it can't be seen.
        val centre = zr.filter { it.second < 0.35 * rimCm }.map { it.first }.sorted()
        val depthCm = if (centre.size >= 10) centre[centre.size / 2]
            else zr.map { it.first }.sorted().let { it[(it.size * 0.92).toInt().coerceAtMost(it.size - 1)] }
        if (depthCm < 0.15 * rimCm) return null

        // 3. Wall radius down the bowl. Above the floor, what is seen at a depth is the far wall, so the median
        // radius is the wall's (a high percentile would pick up depth noise from the wider slice above).
        val profile = DoubleArray(BINS + 1)
        profile[0] = rimCm
        for (b in 1 until BINS) {
            val lo = depthCm * (b - 0.25) / BINS; val hi = depthCm * (b + 0.25) / BINS
            val rs = zr.filter { it.first in lo..hi }.map { it.second }.sorted()
            profile[b] = (if (rs.size >= 3) rs[rs.size / 2] else profile[b - 1]).coerceAtMost(profile[b - 1]) // only narrows
        }
        // The floor's edge: the floor itself fills the last slice, so carry the wall's slope down to it.
        profile[BINS] = (2 * profile[BINS - 1] - profile[BINS - 2]).coerceIn(0.2 * rimCm, profile[BINS - 1])
        return BowlSample(rimCm, depthCm, profile)
    }

    /**
     * Median of several frames' samples as a [BowlPrior]: its outline (base and depth ratios) for drawing, its
     * capacity from the measured profile, and a frustum fitted to that profile's volume curve.
     * The weighed demo katori, when it is the one measured, keeps its scale-calibrated curve.
     */
    fun combine(samples: List<BowlSample>): BowlPrior? {
        if (samples.size < 3) return null
        fun med(f: (BowlSample) -> Double) = samples.map(f).sorted()[samples.size / 2]
        val r = med { it.rimCm }; val d = med { it.depthCm }
        if (r !in 2.5..15.0 || d !in 1.0..15.0) return null
        return fromProfile(r, d, DoubleArray(BINS + 1) { b -> med { it.profile[b] } })
    }

    /** A bowl from its radius at BINS+1 heights, rim first (cm), and inside depth (cm). */
    fun fromProfile(r: Double, d: Double, prof: DoubleArray, name: String = "scanned"): BowlPrior {
        if (abs(r - 5.0) <= 0.5 && abs(d - 3.6) <= 0.7) return BowlPrior.SHALLOW
        // Volume below each bin edge, from the floor up: stacked frustum slices.
        val vol = DoubleArray(BINS + 1)
        for (b in BINS - 1 downTo 0) {
            val r1 = prof[b]; val r2 = prof[b + 1]
            vol[b] = vol[b + 1] + PI * (d / BINS) / 3 * (r1 * r1 + r1 * r2 + r2 * r2)
        }
        val capacity = vol[0]
        var best = 1.0; var bestErr = Double.MAX_VALUE
        var rb = 0.2
        while (rb <= 1.0 + 1e-9) {
            val trial = BowlPrior("scan", capacity, rb, d / (2 * r))
            var err = 0.0
            for (b in 0..BINS) {
                val hFrac = 1.0 - b.toDouble() / BINS
                val e = FillLevel.volumeFrac(hFrac, trial) - vol[b] / capacity
                err += e * e
            }
            if (err < bestErr) { bestErr = err; best = rb }
            rb += 0.01
        }
        return BowlPrior(name, capacity, baseRatio = (prof[BINS] / r).coerceIn(0.2, 1.0), depthRatio = d / (2 * r), volumeBase = best)
    }

    private fun dot(a: DoubleArray, b: DoubleArray) = a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

    private fun inPlane(v: DoubleArray, n: DoubleArray): Double {
        val t = dot(v, n)
        val x = v[0] - t * n[0]; val y = v[1] - t * n[1]; val z = v[2] - t * n[2]
        return sqrt(x * x + y * y + z * z)
    }

    /** Unit normal of the best plane through [pts]: the covariance's least eigenvector. */
    private fun planeNormal(pts: List<DoubleArray>, c: DoubleArray): DoubleArray? {
        val cov = Mat(3, 3, CvType.CV_64F)
        for (i in 0 until 3) for (j in 0 until 3) cov.put(i, j, pts.sumOf { (it[i] - c[i]) * (it[j] - c[j]) })
        val values = Mat(); val vectors = Mat()
        try {
            if (!Core.eigen(cov, values, vectors)) return null
            val n = DoubleArray(3) { vectors.get(2, it)[0] } // eigenvalues come largest first
            val len = sqrt(dot(n, n))
            return if (len < 1e-9) null else DoubleArray(3) { n[it] / len }
        } finally { cov.release(); values.release(); vectors.release() }
    }
}
