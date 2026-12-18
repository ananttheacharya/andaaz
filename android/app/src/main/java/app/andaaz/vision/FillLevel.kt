package app.andaaz.vision

import org.opencv.core.Mat
import org.opencv.imgproc.Imgproc
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * A container's shape, as in andaaz_metrology.volume.UTENSIL_PRIORS: a frustum with base radius
 * [baseRatio] × rim radius and depth [depthRatio] × rim diameter. A standard steel katori by default
 * (docs/learner-ux.md principle 1: standard katoris are known sizes, no calibration needed).
 */
data class BowlPrior(val name: String, val capacityMl: Double, val baseRatio: Double, val depthRatio: Double,
                     val volumeBase: Double = baseRatio) {
    /** Depth over rim radius. */
    val depthOverRadius: Double get() = 2 * depthRatio

    /** The same bowl with its volume taken from the drawn frustum: for thresholds tied to what the camera sees. */
    val geometric: BowlPrior get() = copy(volumeBase = baseRatio)

    companion object {
        val KATORI = BowlPrior("katori", capacityMl = 150.0, baseRatio = 0.75, depthRatio = 0.45)

        // shortcut: the camera has no scale, so the rim is taken as a standard katori's (8.2 cm across, which
        // makes the default shape hold 150 ml); upgrade with metric depth (ARCore) to read the size of any bowl.
        const val STD_RIM_CM = 4.1

        // The shallow steel katori (inside 10 cm rim, 6.5 cm foot, 3.6 cm deep): its outline is drawn from those
        // sizes, but its ml come from a weighed pour (18 Dec 2026, 20–176 g of water, read through this outline):
        // capacity × frustum(volumeBase) matches the scale within ~3 ml rms from 41 to 176 ml.
        // shortcut: calibrated on one bowl only; upgrade with ARCore depth to measure each bowl's own curve.
        val SHALLOW = BowlPrior("katori", capacityMl = 260.0, baseRatio = 0.65, depthRatio = 0.36, volumeBase = 0.45)

        /** Use the closest known profile only for a compatible silhouette. Scale twins need metric depth. */
        fun forProfile(base: Double, depth: Double): BowlPrior {
            // Rounded walls inflate the fitted foot and shorten the fitted depth. Compare total front extent too.
            val extent = 2 * depth * 0.866 + base * 0.5
            return when {
                base in 0.53..0.84 && depth in 0.26..0.43 && extent in 0.85..1.06 -> SHALLOW
                // Within a few pixels of the standard shape, avoid cubing small rim-fit errors.
                base in 0.69..0.81 && depth in 0.41..0.49 -> KATORI
                depth < 0.22 -> KATORI // A shadow or a reflection can truncate the base. Wait for a clearer view.
                else -> ofShape(base, depth)
            }
        }

        /** Capacity of the measured frustum, assuming a standard rim when scale is unknown. */
        fun ofShape(baseRatio: Double, depthRatio: Double, radiusCm: Double = STD_RIM_CM): BowlPrior {
            val r = radiusCm; val depth = 2 * depthRatio * r
            val ml = Math.PI * depth / 3 * r * r * (1 + baseRatio + baseRatio * baseRatio)
            return BowlPrior("bowl", ml, baseRatio, depthRatio)
        }
    }
}

/**
 * Monocular fill level in a round bowl, from the rim ellipse and the ellipse of the content's surface.
 * Two cues, both from the bowl's shape prior, so no depth sensor and no scale are needed:
 *
 * 1. **Radius**: the surface is a circle of radius r_b + (r_t − r_b)·h/H, so its ellipse is that much
 *    smaller than the rim's.
 * 2. **Drop**: the surface sits (H − h) below the rim; seen from elevation θ (sin θ = b/a of the rim) it
 *    appears (H − h)·cos θ lower, in units where the rim radius is a.
 *
 * The drop is the stronger cue whenever the phone is not looking straight down; the radius cue saves
 * the top-down view. Surfaces within ~5 % of the rim are not trusted: that is the rim's own inner lip.
 */
object FillLevel {
    const val MAX_SURFACE_RATIO = 0.95
    const val MIN_DROP = 0.12 // share of the bowl's depth: fuller than ~88 % is not read (it is the rim's lip)
    private const val LIP = 0.94 // points this close to the rim belong to the rim and its inner lip

    /** Fill height as a fraction of the bowl's depth, 0..1, or null when the two cues disagree badly. */
    fun heightFrac(rim: Ellipse, surface: Ellipse, prior: BowlPrior = BowlPrior.KATORI): Double? {
        val rho = prior.baseRatio
        val byRadius = ((surface.a / rim.a - rho) / (1 - rho)).coerceIn(0.0, 1.0)
        val cosT = sqrt((1 - rim.ratio * rim.ratio).coerceAtLeast(0.0))
        if (cosT < 0.3) return byRadius
        val (dx, dy) = rim.down
        val drop = (surface.cx - rim.cx) * dx + (surface.cy - rim.cy) * dy
        val byDrop = (1 - drop / (prior.depthOverRadius * rim.a * cosT)).coerceIn(0.0, 1.0)
        if (abs(byDrop - byRadius) > 0.5) return null // not a surface of this bowl (a spoon, a reflection)
        return (byRadius + 2 * byDrop) / 3
    }

    /** Share of the bowl's capacity filled at height fraction [h]. */
    fun volumeFrac(h: Double, prior: BowlPrior = BowlPrior.KATORI): Double {
        val rb = prior.volumeBase
        fun vol(hh: Double): Double { val rf = rb + (1 - rb) * hh; return hh * (rb * rb + rb * rf + rf * rf) }
        return vol(h.coerceIn(0.0, 1.0)) / vol(1.0)
    }

    /** Height fraction that holds [v] of the capacity (bisection; volumeFrac is monotonic). */
    fun heightForVolume(v: Double, prior: BowlPrior = BowlPrior.KATORI): Double {
        var lo = 0.0; var hi = 1.0
        val target = v.coerceIn(0.0, 1.0)
        repeat(40) { val mid = (lo + hi) / 2; if (volumeFrac(mid, prior) < target) lo = mid else hi = mid }
        return (lo + hi) / 2
    }

    /** Where the surface ellipse appears when the bowl is filled to height fraction [h]: the fill line to draw. */
    fun surfaceAt(rim: Ellipse, h: Double, prior: BowlPrior = BowlPrior.KATORI): Ellipse {
        val k = prior.baseRatio + (1 - prior.baseRatio) * h
        val cosT = sqrt((1 - rim.ratio * rim.ratio).coerceAtLeast(0.0))
        val drop = (1 - h) * prior.depthOverRadius * rim.a * cosT
        val (dx, dy) = rim.down
        return Ellipse(rim.cx + drop * dx, rim.cy + drop * dy, rim.a * k, rim.b * k, rim.angleDeg)
    }

    /**
     * The content surface inside [rim], or null for an empty or unreadable bowl. A surface in this bowl
     * is concentric across the rim, as flat as it, and differs only in size and drop, so instead of fitting
     * a free ellipse to whatever arcs are visible (the near wall hides much of a low surface, and its arc
     * merges with the rim's) this searches size × drop and keeps the hypothesis best supported by edges.
     * Only the part seen through the rim's opening counts, away from the rim and its inner lip. The two
     * cues stay independent, so [heightFrac] can still reject a surface on which they disagree.
     *
     * Support is the share of the visible arc where the image has an edge running *along* the ellipse
     * (gradient across it, threshold set from this bowl's own interior, not the whole frame's brightness),
     * or where [ripples] (what moved inside the bowl, see [ripples]) has moving contents inside and still wall outside. That second
     * cue is what sees clear water: it has no edge of its own against steel, but it moves when poured into.
     * A hypothesis close to [previous] needs only [minNear] support, so a reading that was there a moment
     * ago survives a frame of glare.
     */
    fun findSurface(gray: Mat, rim: Ellipse, prior: BowlPrior = BowlPrior.KATORI, minSupport: Double = 0.5,
                    ripples: RippleMap? = null, previous: Ellipse? = null, minNear: Double = 0.36): Ellipse? {
        val grad = GradMap.of(gray)
        return findSurface(grad, rim, prior, minSupport, ripples, previous, minNear)
    }

    fun findSurface(grad: GradMap, rim: Ellipse, prior: BowlPrior, minSupport: Double, ripples: RippleMap? = null,
                    previous: Ellipse? = null, minNear: Double = minSupport): Ellipse? {
        val (dx, dy) = rim.down
        val cosT = sqrt((1 - rim.ratio * rim.ratio).coerceAtLeast(0.0))
        val maxDrop = prior.depthOverRadius * rim.a * cosT + 0.05 * rim.a
        val step = maxOf(1.0, rim.a / 100)
        val thr = grad.threshold(rim, LIP)
        var best: Ellipse? = null
        var bestScore = 0.0
        // The rim's own inner edge (a bright rolled lip against the dark inside) is a near-perfect ellipse just
        // inside the rim with no drop: it out-scores any real surface. A surface that close to the brim is beyond
        // what can be read anyway, so hypotheses must sit at least MIN_DROP of the full depth below the rim.
        val minDrop = MIN_DROP * prior.depthOverRadius * rim.a * cosT
        var k = prior.baseRatio - 0.08
        while (k <= MAX_SURFACE_RATIO + 1e-9) {
            var drop = if (cosT < 0.3) -0.03 * rim.a else minDrop
            while (drop <= maxDrop) {
                val e = Ellipse(rim.cx + drop * dx, rim.cy + drop * dy, rim.a * k, rim.b * k, rim.angleDeg)
                val sup = visibleSupport(e, rim, grad, thr, ripples)
                val need = if (previous != null && e.near(previous, 0.04, 0.04)) minNear else minSupport
                if (sup >= need && sup > bestScore) { bestScore = sup; best = e }
                drop += step
            }
            k += 0.01
        }
        return best?.takeIf { heightFrac(rim, it, prior) != null }
    }

    /** Edge support over the part of [e] seen through the rim's opening, away from the rim itself. */
    private fun visibleSupport(e: Ellipse, rim: Ellipse, grad: GradMap, thr: Double, ripples: RippleMap?, samples: Int = 96): Double {
        var seen = 0; var hit = 0
        val r = Math.toRadians(e.angleDeg); val cr = kotlin.math.cos(r); val sr = kotlin.math.sin(r)
        for (i in 0 until samples) {
            val t = 2 * Math.PI * i / samples
            val (x, y) = e.point(t)
            if (!grad.inFrame(x, y) || RimFinder.radial(rim, x, y) > LIP) continue
            seen++
            // Outward normal of the ellipse at t, in image axes.
            val nu = e.b * kotlin.math.cos(t); val nv = e.a * kotlin.math.sin(t)
            val len = sqrt(nu * nu + nv * nv)
            val nx = (nu * cr - nv * sr) / len; val ny = (nu * sr + nv * cr) / len
            if (grad.across(x, y, nx, ny, thr) || ripples?.boundary(x, y, nx, ny) == true) hit++
        }
        return if (seen < samples / 5) 0.0 else hit.toDouble() / seen
    }

    /**
     * Where the bowl's contents moved over the last few frames, as a density map: the surface of a liquid
     * being poured or stirred, which clear water shows no other way. [energy] is a running, decaying per-pixel
     * frame difference (CV_32F), [rim] limits it to the bowl's opening. Null when too little moved to trust.
     */
    fun ripples(energy: Mat, rim: Ellipse, level: Double = RIPPLE_LEVEL): RippleMap? {
        val mask = Mat(); val opening = Mat.zeros(energy.size(), org.opencv.core.CvType.CV_8UC1); val density = Mat()
        try {
            Imgproc.threshold(energy, mask, level, 255.0, Imgproc.THRESH_BINARY)
            mask.convertTo(mask, org.opencv.core.CvType.CV_8UC1)
            Imgproc.ellipse(opening, org.opencv.core.Point(rim.cx, rim.cy), org.opencv.core.Size(rim.a * LIP, rim.b * LIP),
                rim.angleDeg, 0.0, 360.0, org.opencv.core.Scalar(255.0), -1)
            org.opencv.core.Core.bitwise_and(mask, opening, mask)
            val area = Math.PI * rim.a * rim.b * LIP * LIP
            if (org.opencv.core.Core.countNonZero(mask) < 0.04 * area) return null
            // Ripples are speckled: the share of moved pixels around each point is what's steady.
            mask.convertTo(density, org.opencv.core.CvType.CV_32F, 1.0 / 255)
            val k = maxOf(5.0, (rim.a / 12).roundToInt() * 2 + 1.0)
            Imgproc.blur(density, density, org.opencv.core.Size(k, k))
            // Outside the opening nothing is known (the rim, the counter): never count it as "still".
            org.opencv.core.Core.bitwise_not(opening, opening)
            density.setTo(org.opencv.core.Scalar(-1.0), opening)
            return RippleMap(FloatArray(energy.cols() * energy.rows()).also { density.get(0, 0, it) }, energy.cols(), energy.rows(), k / 2)
        } finally { mask.release(); opening.release(); density.release() }
    }

    /**
     * The bowl's own shape, from where its outside meets the counter: the base ring is the lowest ellipse of the
     * bowl's silhouette, concentric with the rim and as flat as it, so the same size × drop search as for a
     * surface finds it, scored only on its front arc below the rim (the back is hidden by the bowl). Its size
     * gives the base ratio and its drop the depth, whatever is in the bowl. Null when the base can't be seen
     * (looking straight down, or the bowl cut off by the frame).
     */
    fun measureShape(gray: Mat, rim: Ellipse, minSupport: Double = 0.55): BowlPrior? {
        val cosT = sqrt((1 - rim.ratio * rim.ratio).coerceAtLeast(0.0))
        if (cosT < 0.35) return null
        val grad = GradMap.of(gray)
        val thr = maxOf(GradMap.MIN, grad.threshold(rim, LIP))
        val (dx, dy) = rim.down
        val step = maxOf(1.0, rim.a / 100)
        var best: Pair<Double, Double>? = null
        var bestSup = minSupport
        // A coarse grid is sufficient for choosing a profile. Subpixel refinement needs a calibrated silhouette.
        var k = 0.45
        while (k <= 0.95 + 1e-9) {
            var dor = 0.25 // depth over rim radius
            while (dor <= 1.3 + 1e-9) {
                val drop = dor * rim.a * cosT
                val e = Ellipse(rim.cx + drop * dx, rim.cy + drop * dy, rim.a * k, rim.b * k, rim.angleDeg)
                val sup = frontSupport(e, rim, grad, thr, dx, dy)
                if (sup > bestSup) { bestSup = sup; best = k to dor }
                dor += 2 * step / (rim.a * cosT)
            }
            k += 0.02
        }
        // A best fit on the edge of the search is a different edge (the rim's own, the counter's), not the base.
        return best?.takeIf { (kk, dor) -> kk in 0.47..0.93 && dor in 0.28..1.25 }?.let { (kk, dor) -> BowlPrior.ofShape(kk, dor / 2) }
    }

    /**
     * Support for [e] as the bowl's base: its front arc below the rim's outline, plus the bowl's two sides (the
     * outline from the rim's ends down to the base's ends). The sides pin the base's size, which the front arc
     * alone barely does on a shallow bowl, where only its bottom shows.
     */
    private fun frontSupport(e: Ellipse, rim: Ellipse, grad: GradMap, thr: Double, dx: Double, dy: Double): Double {
        var seen = 0; var hit = 0
        // All hypotheses share the same axes. Evaluate only the front semicircle in rim coordinates.
        val drop = (e.cx - rim.cx) * dx + (e.cy - rim.cy) * dy
        for (i in 1 until 36) {
            val u = ARC_COS[i]; val v = ARC_SIN[i]
            val x = e.cx + dy * e.a * u + dx * e.b * v
            val y = e.cy - dx * e.a * u + dy * e.b * v
            val ru = u * e.a / rim.a; val rv = (drop + e.b * v) / rim.b
            if (!grad.inFrame(x, y) || ru * ru + rv * rv < 1.05 * 1.05) continue
            seen++
            val nu = e.b * u; val nv = e.a * v
            val len = sqrt(nu * nu + nv * nv)
            if (grad.across(x, y, (nu * dy + nv * dx) / len, (-nu * dx + nv * dy) / len, thr)) hit++
        }
        if (seen < 4) return 0.0
        for (side in -1..1 step 2) {
            val x0 = rim.cx + side * dy * rim.a; val y0 = rim.cy - side * dx * rim.a
            val x1 = e.cx + side * dy * e.a; val y1 = e.cy - side * dx * e.a
            val len = kotlin.math.hypot(x1 - x0, y1 - y0)
            if (len < 3) return 0.0
            val nx = -(y1 - y0) / len; val ny = (x1 - x0) / len
            for (j in 3..12) { // skip the top, where the side meets the rim's own edge
                val f = j / 12.0
                val x = x0 + f * (x1 - x0); val y = y0 + f * (y1 - y0)
                if (!grad.inFrame(x, y)) continue
                seen++
                if (grad.across(x, y, nx, ny, thr)) hit++
            }
        }
        return hit.toDouble() / seen
    }

    const val RIPPLE_LEVEL = 6.0 // grey levels of change, after decay, that count as "moved"

    private val ARC_COS = DoubleArray(36) { kotlin.math.cos(it * Math.PI / 36) }
    private val ARC_SIN = DoubleArray(36) { kotlin.math.sin(it * Math.PI / 36) }
}

/**
 * Image gradients of one frame (blurred, Sobel), read as "is there an edge across direction (nx, ny) here".
 * Unlike a binary Canny map with frame-wide thresholds, the threshold here comes from the bowl's own interior,
 * so a dark liquid in a steel bowl on a bright counter still counts.
 */
class GradMap private constructor(private val gx: FloatArray, private val gy: FloatArray, val width: Int, val height: Int) {
    fun inFrame(x: Double, y: Double) = x.toInt() in 1 until width - 1 && y.toInt() in 1 until height - 1

    /** An edge across (nx, ny) within a pixel of (x, y): strong enough and mostly in that direction. */
    fun across(x: Double, y: Double, nx: Double, ny: Double, thr: Double): Boolean {
        for (o in -1..1) {
            val xi = (x + o * nx).roundToInt(); val yi = (y + o * ny).roundToInt()
            if (xi !in 0 until width || yi !in 0 until height) continue
            val i = yi * width + xi
            val gxv = gx[i].toDouble(); val gyv = gy[i].toDouble()
            val along = abs(gxv * nx + gyv * ny)
            if (along >= thr && along * along >= ALIGN2 * (gxv * gxv + gyv * gyv)) return true
        }
        return false
    }

    /** Edge threshold for this bowl: a multiple of the typical gradient inside its opening, never below [MIN]. */
    fun threshold(rim: Ellipse, lip: Double): Double {
        val mags = ArrayList<Double>()
        val x0 = (rim.cx - rim.a).toInt().coerceAtLeast(0); val x1 = (rim.cx + rim.a).toInt().coerceAtMost(width - 1)
        val y0 = (rim.cy - rim.a).toInt().coerceAtLeast(0); val y1 = (rim.cy + rim.a).toInt().coerceAtMost(height - 1)
        for (y in y0..y1 step 3) for (x in x0..x1 step 3) {
            if (RimFinder.radial(rim, x.toDouble(), y.toDouble()) > lip) continue
            val i = y * width + x
            mags += sqrt((gx[i] * gx[i] + gy[i] * gy[i]).toDouble())
        }
        if (mags.isEmpty()) return MIN
        mags.sort()
        return maxOf(MIN, 3.0 * mags[mags.size / 2], mags[(mags.size * 0.7).toInt()])
    }

    companion object {
        const val MIN = 24.0      // Sobel units after a 5×5 blur: about a 10-level step in grey
        const val ALIGN2 = 0.6    // cos² of the largest angle between the gradient and the ellipse normal (~39°)

        fun of(gray: Mat): GradMap {
            val blur = Mat(); val x = Mat(); val y = Mat()
            try {
                Imgproc.GaussianBlur(gray, blur, org.opencv.core.Size(5.0, 5.0), 1.2)
                Imgproc.Sobel(blur, x, org.opencv.core.CvType.CV_32F, 1, 0)
                Imgproc.Sobel(blur, y, org.opencv.core.CvType.CV_32F, 0, 1)
                val n = gray.cols() * gray.rows()
                return GradMap(FloatArray(n).also { x.get(0, 0, it) }, FloatArray(n).also { y.get(0, 0, it) }, gray.cols(), gray.rows())
            } finally { blur.release(); x.release(); y.release() }
        }
    }
}

/** Share of moved pixels around each point (see [FillLevel.ripples]); [reach] is how far a boundary blurs, in px. */
class RippleMap(private val d: FloatArray, val width: Int, val height: Int, private val reach: Double) {
    private fun at(x: Double, y: Double): Float {
        val xi = x.roundToInt(); val yi = y.roundToInt()
        return if (xi in 0 until width && yi in 0 until height) d[yi * width + xi] else -1f
    }

    /** A boundary of the moving region at (x, y) facing (nx, ny): moving just inside, still just outside. */
    fun boundary(x: Double, y: Double, nx: Double, ny: Double): Boolean {
        val inside = at(x - reach * nx, y - reach * ny); val outside = at(x + reach * nx, y + reach * ny)
        return inside >= 0.15f && outside >= 0f && outside * 3 <= inside
    }
}
