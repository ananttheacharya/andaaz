package app.andaaz.vision

import org.opencv.core.Mat
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Search in height, not independent radius and drop. This makes the measured and drawn arcs identical.
 * Sample the far wall, where the meniscus is visible. A grey edge alone is ambiguous on bare steel.
 */
internal class LiquidSurface {
    private var reference: ByteArray? = null
    private var colour = ByteArray(0)
    private var gray = ByteArray(0)

    private var referenceFrames = 0
    private var referenceLight = 0.0
    private var poolChanged = false
    var needsMotion = false
        private set
    var returnedToStart = false
        private set

    fun reset() {
        reference = null
        referenceFrames = 0
        poolChanged = false
        returnedToStart = false
    }

    fun height(bgr: Mat, mono: Mat, rim: Ellipse, bowl: BowlPrior, motion: RippleMap?, previous: Double?, brightness: Double): Double? {
        val width = mono.cols()
        val height = mono.rows()
        if (gray.size != width * height) {
            gray = ByteArray(width * height)
            colour = ByteArray(gray.size * 3)
            reset()
        }
        mono.get(0, 0, gray)
        bgr.get(0, 0, colour)
        // A fixed phone gives us the actual wall reflections. A changed viewpoint requires a new reference.
        // Let automatic exposure settle after placing or moving the bowl. Motion alone needs a steady baseline.
        referenceFrames++
        if (referenceFrames <= 3) {
            reference = gray.copyOf()
            referenceLight = brightness
        }
        // Cancel uniform exposure changes. Local shadows still need a changed waterline or ripple boundary.
        val gain = (brightness / referenceLight).coerceIn(0.6, 1.6)
        val base = requireNotNull(reference)
        val (dx, dy) = rim.down
        val reach = (rim.a * 0.03).coerceIn(2.0, 6.0)
        fun pixel(x: Double, y: Double): Int {
            val col = x.roundToInt()
            val row = y.roundToInt()
            return if (col in 0 until width && row in 0 until height) row * width + col else -1
        }
        fun light(p: Int) = gray[p].toInt() and 255
        fun original(p: Int) = ((base[p].toInt() and 255) * gain).roundToInt().coerceAtMost(255)
        fun change(p: Int) = abs(light(p) - original(p))
        fun channel(p: Int, c: Int) = colour[3 * p + c].toInt() and 255
        fun chroma(p: Int): Int {
            val b = channel(p, 0); val g = channel(p, 1); val r = channel(p, 2)
            return maxOf(r, g, b) - minOf(r, g, b)
        }

        // Detect an emptied bowl returning to its original appearance. Ripple-only uniform liquids
        // can look exactly like steel once still, so require a distinct pool before using this veto.
        var different = 0
        var samples = 0
        for (i in -6..6) for (j in -2..6) {
            val across = rim.a * i / 10
            val down = rim.b * j / 10
            val p = pixel(rim.cx + dy * across + dx * down, rim.cy - dx * across + dy * down)
            if (p < 0) continue
            if (change(p) > 18) different++
            samples++
        }
        if (previous != null && different > samples * 0.22) poolChanged = true
        returnedToStart = poolChanged && different < samples * 0.04
        if (returnedToStart) {
            poolChanged = false
            return null
        }

        var best = 0.0
        var result: Double? = null
        // Keep clear of the rolled lip and floor fillet. Very thin films need spoon measurement.
        for (percent in 88 downTo 18) {
            val h = percent / 100.0
            val volume = FillLevel.volumeFrac(h, bowl.geometric)
            if (volume < VisionEngine.EMPTY_FRAC) continue
            val e = FillLevel.surfaceAt(rim, h, bowl)
            var seen = 0
            var pigment = 0.0
            var opaque = 0.0
            var water = 0.0
            var moving = 0
            var changed = 0
            // Equal horizontal spacing gives a stream or vertical highlight only a few votes.
            for (j in -32..32) {
                val u = j / 40.0
                val v = -sqrt(1 - u * u)
                val x = e.cx + dy * e.a * u + dx * e.b * v
                val y = e.cy - dx * e.a * u + dy * e.b * v
                val outside = pixel(x - reach * dx, y - reach * dy)
                val inside = pixel(x + reach * dx, y + reach * dy)
                val deep = pixel(x + 3 * reach * dx, y + 3 * reach * dy)
                val wall = pixel(x - 2 * reach * dx, y - 2 * reach * dy)
                if (minOf(outside, inside, deep, wall) < 0 ||
                    RimFinder.radial(rim, x, y) > 0.92 || RimFinder.radial(rim, x + 3 * reach * dx, y + 3 * reach * dy) > 0.96) continue
                seen++
                val edge = light(inside) - light(outside)
                // Require colour or brightness to persist into the pool, rejecting narrow specular stripes.
                val chromaStep = minOf(chroma(inside), chroma(deep)) - chroma(outside)
                if (chromaStep > 18 && chroma(deep) > 36) pigment += minOf(1.0, chromaStep / 40.0)
                if (edge > 32 && light(inside) > 155 && abs(light(deep) - light(inside)) < 20) opaque++
                // Clear water bends the wall reflection. Look for a new, narrow step with a changed region below.
                val delta = change(inside)
                if (delta > 10 || change(deep) > 14) changed++
                val excess = abs(edge) - 0.5 * abs(light(outside) - light(wall))
                // A passing hand can darken a fixed reflection without moving it. Require new local contrast.
                val oldEdge = original(inside) - original(outside)
                if (excess > 5 && abs(edge - oldEdge) > 6 && delta + change(outside) > 10) {
                    water += minOf(1.0, excess / 15.0)
                }
                if (motion != null) {
                    val a = u * rim.ratio
                    val norm = sqrt(a * a + v * v)
                    if (motion.boundary(x, y, (a * dy + v * dx) / norm, (-a * dx + v * dy) / norm)) moving++
                }
            }
            if (seen < 32) continue
            val solid = maxOf(pigment, opaque) / seen
            val flow = moving.toDouble() / seen
            val refracted = water / seen
            // The floor seen through water is often its strongest edge. Prefer the first supported step from above.
            // With a stationary bowl, a big downward jump on clear water is usually the refracted floor.
            // Reacquire after a tilt or removal instead of following that second ring.
            val plausibleWater = referenceFrames > 3 && volume >= 0.21 &&
                if (previous == null) h <= 0.73 else h in (previous - 0.06)..(previous + 0.20)
            val score = when {
                solid >= 0.44 -> 2.0 + solid
                plausibleWater && flow >= (if (previous == null) 0.55 else 0.42) -> 1.0 + flow
                plausibleWater && changed >= seen * 0.42 && refracted >= 0.24 -> refracted + h * 0.65
                else -> continue
            }
            if (score > best) { best = score; result = h }
        }
        needsMotion = best < 2.0
        return result
    }
}
