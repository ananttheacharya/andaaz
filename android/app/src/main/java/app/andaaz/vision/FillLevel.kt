package app.andaaz.vision

import org.opencv.core.Mat
import kotlin.math.abs
import kotlin.math.sqrt

/**
 * A container's shape, as in andaaz_metrology.volume.UTENSIL_PRIORS: a frustum with base radius
 * [baseRatio] × rim radius and depth [depthRatio] × rim diameter. A standard steel katori by default
 * (docs/learner-ux.md principle 1: standard katoris are known sizes, no calibration needed).
 */
data class BowlPrior(val name: String, val capacityMl: Double, val baseRatio: Double, val depthRatio: Double) {
    /** Depth over rim radius. */
    val depthOverRadius: Double get() = 2 * depthRatio

    companion object {
        val KATORI = BowlPrior("katori", capacityMl = 150.0, baseRatio = 0.75, depthRatio = 0.45)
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
        val rb = prior.baseRatio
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
     */
    fun findSurface(gray: Mat, rim: Ellipse, prior: BowlPrior = BowlPrior.KATORI, minSupport: Double = 0.5): Ellipse? {
        val edges = RimFinder().edges(gray)
        val map = EdgeMap.of(edges)
        edges.release()
        return findSurface(map, rim, prior, minSupport)
    }

    fun findSurface(map: EdgeMap, rim: Ellipse, prior: BowlPrior, minSupport: Double): Ellipse? {
        val (dx, dy) = rim.down
        val cosT = sqrt((1 - rim.ratio * rim.ratio).coerceAtLeast(0.0))
        val maxDrop = prior.depthOverRadius * rim.a * cosT + 0.05 * rim.a
        val step = maxOf(1.0, rim.a / 100)
        var best: Ellipse? = null
        var bestSupport = minSupport
        var k = prior.baseRatio - 0.08
        while (k <= MAX_SURFACE_RATIO + 1e-9) {
            var drop = -0.03 * rim.a
            while (drop <= maxDrop) {
                val e = Ellipse(rim.cx + drop * dx, rim.cy + drop * dy, rim.a * k, rim.b * k, rim.angleDeg)
                val sup = visibleSupport(e, rim, map)
                if (sup > bestSupport) { bestSupport = sup; best = e }
                drop += step
            }
            k += 0.01
        }
        return best?.takeIf { heightFrac(rim, it, prior) != null }
    }

    /** Edge support over the part of [e] seen through the rim's opening, away from the rim itself. */
    private fun visibleSupport(e: Ellipse, rim: Ellipse, map: EdgeMap, samples: Int = 96): Double {
        var seen = 0; var hit = 0
        for (i in 0 until samples) {
            val (x, y) = e.point(2 * Math.PI * i / samples)
            if (!map.inFrame(x, y) || RimFinder.radial(rim, x, y) > LIP) continue
            seen++
            if (map.near(x, y)) hit++
        }
        return if (seen < samples / 5) 0.0 else hit.toDouble() / seen
    }

    private fun angleGap(x: Double, y: Double): Double { var d = (x - y) % 180; if (d > 90) d -= 180; if (d < -90) d += 180; return d }
}
