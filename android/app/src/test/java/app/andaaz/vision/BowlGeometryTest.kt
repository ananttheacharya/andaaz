package app.andaaz.vision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.BeforeClass
import org.junit.Test
import org.opencv.core.MatOfPoint2f
import org.opencv.core.Point
import org.opencv.imgproc.Imgproc
import java.util.Random
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

class BowlGeometryTest {
    companion object {
        @BeforeClass @JvmStatic fun load() = nu.pattern.OpenCV.loadLocally()
        val K = Intrinsics(500.0, 500.0, 320.0, 240.0, 640, 480)
        const val DW = 160; const val DH = 120
    }

    /** A frustum bowl (cm) on a table, seen from [distCm] at [elevDeg]: its portrait rim and the sensor depth map. */
    private fun render(rimR: Double, floorR: Double, depth: Double, elevDeg: Double, distCm: Double = 35.0, noiseMm: Double = 0.0,
                       seed: Long = 1): Pair<Ellipse, ShortArray> {
        val e = Math.toRadians(elevDeg)
        // Portrait camera frame (x right, y down, z forward), turned into the sensor frame: (x', y', z) -> (y', -x', z).
        fun sensor(p: DoubleArray) = doubleArrayOf(p[1], -p[0], p[2])
        val up = doubleArrayOf(0.0, -cos(e), -sin(e))
        val a = doubleArrayOf(1.0, 0.0, 0.0)
        val b = doubleArrayOf(up[1] * a[2] - up[2] * a[1], up[2] * a[0] - up[0] * a[2], up[0] * a[1] - up[1] * a[0])
        val rimC = doubleArrayOf(0.0, 0.0, distCm)
        val floorC = DoubleArray(3) { rimC[it] - depth * up[it] }
        fun at(c: DoubleArray, r: Double, t: Double, lift: Double) =
            DoubleArray(3) { c[it] + r * (cos(t) * a[it] + sin(t) * b[it]) + lift * up[it] }

        val z = IntArray(DW * DH) { Int.MAX_VALUE }
        fun splat(pp: DoubleArray) {
            val p = sensor(pp)
            val u = K.fx * p[0] / p[2] + K.cx; val v = K.fy * p[1] / p[2] + K.cy
            val px = (u * DW / K.width).toInt(); val py = (v * DH / K.height).toInt()
            if (px !in 0 until DW || py !in 0 until DH) return
            val mm = (p[2] * 10).toInt()
            if (mm < z[py * DW + px]) z[py * DW + px] = mm
        }
        val steps = 900
        for (i in 0 until steps) {
            val t = 2 * PI * i / steps
            var hgt = 0.0
            while (hgt <= depth) { splat(at(floorC, floorR + (rimR - floorR) * hgt / depth, t, hgt)); hgt += 0.04 }
            var r = 0.0
            while (r <= floorR) { splat(at(floorC, r, t, 0.0)); r += 0.04 }
            r = rimR + 0.4
            while (r <= rimR + 18) { splat(at(floorC, r, t, 0.0)); r += 0.08 }
        }
        val rnd = Random(seed)
        val out = ShortArray(DW * DH) { i ->
            if (z[i] == Int.MAX_VALUE) 0 else (z[i] + rnd.nextGaussian() * noiseMm).toInt().coerceIn(1, 65535).toShort()
        }
        val pts = (0 until 180).map { i ->
            val p = sensor(at(rimC, rimR, 2 * PI * i / 180, 0.0))
            val x = K.fx * p[0] / p[2] + K.cx; val y = K.fy * p[1] / p[2] + K.cy
            Point(K.height - 1 - y, x) // to portrait
        }
        val rr = Imgproc.fitEllipse(MatOfPoint2f(*pts.toTypedArray()))
        val rim = if (rr.size.width >= rr.size.height) Ellipse(rr.center.x, rr.center.y, rr.size.width / 2, rr.size.height / 2, rr.angle)
            else Ellipse(rr.center.x, rr.center.y, rr.size.height / 2, rr.size.width / 2, rr.angle + 90)
        return rim to out
    }

    @Test fun measuresARimAndDepthInCentimetres() {
        for (elev in listOf(45.0, 60.0, 75.0)) {
            val (rim, depth) = render(5.0, 3.25, 3.6, elev, noiseMm = 2.0)
            val s = BowlGeometry.measure(rim, depth, DW, DH, K)
            assertNotNull("elev $elev", s)
            assertEquals("rim at $elev", 5.0, s!!.rimCm, 0.3)
            assertEquals("depth at $elev", 3.6, s.depthCm, 0.4)
        }
    }

    @Test fun aDifferentBowlGetsItsOwnCapacity() {
        // 14 cm across, 8 cm foot, 5 cm deep: a frustum of pi*5/3*(49+28+16) = 487 ml, far from the katori.
        val samples = (1..3).map { seed ->
            val (rim, depth) = render(7.0, 4.0, 5.0, 55.0, distCm = 40.0, noiseMm = 3.0, seed = seed.toLong())
            BowlGeometry.measure(rim, depth, DW, DH, K)!!
        }
        val bowl = BowlGeometry.combine(samples)!!
        assertEquals(487.0, bowl.capacityMl, 487 * 0.15)
        assertEquals(5.0 / 14, bowl.depthRatio, 0.05)
        // The fill line for 250 ml sits about halfway up, not where a 150 ml katori would put it.
        val h = FillLevel.heightForVolume(250.0 / bowl.capacityMl, bowl)
        val truth = run { // height holding 250 ml in the true frustum
            var lo = 0.0; var hi = 5.0
            repeat(50) { val m = (lo + hi) / 2; val r2 = 4.0 + 3.0 * m / 5; if (PI * m / 3 * (16 + 4 * r2 + r2 * r2) < 250) lo = m else hi = m }
            lo / 5
        }
        assertEquals(truth, h, 0.06)
    }

    @Test fun theWeighedKatoriKeepsItsCalibration() {
        val samples = (1..3).map { seed ->
            val (rim, depth) = render(5.0, 3.25, 3.6, 55.0, noiseMm = 2.0, seed = seed.toLong())
            BowlGeometry.measure(rim, depth, DW, DH, K)!!
        }
        assertSame(BowlPrior.SHALLOW, BowlGeometry.combine(samples))
    }

    @Test fun noDepthNoBowl() {
        val (rim, _) = render(5.0, 3.25, 3.6, 55.0)
        assertNull(BowlGeometry.measure(rim, ShortArray(DW * DH), DW, DH, K))
        assertNull(BowlGeometry.combine(emptyList()))
    }
}
