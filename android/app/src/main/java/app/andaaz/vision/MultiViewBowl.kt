package app.andaaz.vision

import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.sqrt

/** ARCore world coordinates in metres, +Y up. Each ray intersects a plane 1 m below the camera. */
internal data class GroundPoint(val x: Double, val z: Double) {
    operator fun plus(p: GroundPoint) = GroundPoint(x + p.x, z + p.z)
    operator fun minus(p: GroundPoint) = GroundPoint(x - p.x, z - p.z)
    operator fun times(s: Double) = GroundPoint(x * s, z * s)
    fun dot(p: GroundPoint) = x * p.x + z * p.z
    val length get() = hypot(x, z)
}

internal class MultiViewBowl {
    private data class View(val origin: GroundPoint, val y: Double, val slope: GroundPoint,
                            val scale: Double, val shape: BowlPrior?, val depth: BowlSample?) {
        fun centre(h: Double) = origin + slope * (y - h)
        fun radius(h: Double) = scale * (y - h)
    }

    private val views = mutableListOf<View>()
    val size get() = views.size
    private fun List<Double>.median() = sorted()[size / 2]

    /** Fit a circle in the horizontal plane. An ellipse centre alone is biased under perspective. */
    fun add(origin: GroundPoint, y: Double, rays: List<GroundPoint>, shape: BowlPrior?, depth: BowlSample?): Boolean {
        // Reject stationary repeats, including pure camera rotation. Translation gives metric scale.
        if (size >= 20 || rays.size < 20 || views.any { (it.origin - origin).length < 0.009 }) return false
        val mean = GroundPoint(rays.map { it.x }.average(), rays.map { it.z }.average())
        var xx = 0.0; var zz = 0.0; var xz = 0.0; var xb = 0.0; var zb = 0.0
        for (p in rays) {
            val q = p - mean
            val b = q.dot(q) / 2
            xx += q.x*q.x; zz += q.z*q.z; xz += q.x*q.z
            xb += q.x*b; zb += q.z*b
        }
        val det = xx*zz - xz*xz
        if (det < 1e-9) return false
        val centre = mean + GroundPoint((xb*zz - zb*xz)/det, (zb*xx - xb*xz)/det)
        val radii = rays.map { (it - centre).length }
        val radius = radii.median()
        // A round rim should become circular after unprojection. Reject tilted bowls and bad fits.
        if (radius !in 0.035..1.5 || radii.averageOfError(radius) > 0.07 * radius) return false
        views += View(origin, y, centre, radius, shape, depth)
        return true
    }

    private fun List<Double>.averageOfError(mid: Double) = sumOf { abs(it - mid) } / size

    data class Fit(val bowl: BowlPrior, val radiusCm: Double, val depthCm: Double, val inliers: Int)

    /** The rim in world metres (centre x/z, plane height h, radius r) and which views agree with it. Needs no foot or
     *  silhouette, so it also works for rounded bowls; the AI scan fits the walls from these views. */
    data class RimFit(val x: Double, val z: Double, val h: Double, val r: Double, val inliers: List<Int>)

    fun rim(): RimFit? {
        if (size < 6) return null
        // For a shared rim elevation h, all centre rays must intersect the same world point.
        val heights = mutableListOf<Double>()
        for ((i, a) in views.withIndex()) for (j in 0 until i) {
            val b = views[j]
            if ((a.origin - b.origin).length < 0.055) continue
            val delta = a.slope - b.slope
            if (delta.length < 0.05) continue
            val h = (a.centre(0.0) - b.centre(0.0)).dot(delta) / delta.dot(delta)
            if (a.y - h in 0.07..1.5 && b.y - h in 0.07..1.5 &&
                (a.centre(h) - b.centre(h)).length < 0.012) heights += h
        }
        if (heights.size < 4) return null
        val h = heights.median()
        val radius = views.map { it.radius(h) }.median()
        if (radius !in 0.025..0.15) return null
        val centre = GroundPoint(views.map { it.centre(h).x }.median(), views.map { it.centre(h).z }.median())
        val good = views.indices.filter { i -> val v = views[i]
            (v.centre(h) - centre).length < 0.16 * radius && abs(v.radius(h) - radius) < radius * 0.10 }
        if (good.size < 5 || good.size * 3 < size * 2) return null
        if (good.none { a -> good.count { (views[a].origin - views[it].origin).length >= 0.055 } >= 2 }) return null
        return RimFit(centre.x, centre.z, h, good.map { views[it].radius(h) }.median(), good)
    }

    fun fit(): Fit? {
        val rim = rim() ?: return null
        val good = rim.inliers.map { views[it] }
        val r = rim.r * 100
        // The outside silhouette approximates the inside of thin-walled steel. Thick ceramics need a wall offset.
        val shapes = good.mapNotNull { it.shape }
        if (shapes.size < 3) return null
        val d = shapes.map { 2*r*it.depthRatio }.median()
        val base = shapes.map { it.baseRatio }.median()
        val stable = shapes.filter { abs(2*r*it.depthRatio - d) <= d*0.18 && abs(it.baseRatio - base) <= 0.12 }
        if (stable.size < 3 || stable.size * 2 < shapes.size) return null
        // Reflective interiors can look flat in depth. Use the measured profile only if both dimensions agree.
        val depths = good.mapNotNull { it.depth }.filter { abs(it.rimCm-r) < r*0.08 && abs(it.depthCm-d) < d*0.15 }
        val bowl = when {
            abs(r-5.0) <= 0.2 && abs(d-3.6) <= 0.3 -> BowlPrior.SHALLOW
            else -> {
                val profile = BowlGeometry.combine(depths)?.takeIf { it.name == "scanned" }
                val model = BowlPrior.ofShape(base, d/(2*r), r)
                if (profile != null && abs(profile.capacityMl-model.capacityMl) < model.capacityMl*0.15)
                    profile.copy(name = "multi-view + depth")
                else model.copy(name = "multi-view")
            }
        }
        return Fit(bowl, r, d, good.size)
    }
}
