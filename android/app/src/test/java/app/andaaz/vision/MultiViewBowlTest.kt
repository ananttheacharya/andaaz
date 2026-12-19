package app.andaaz.vision

import org.junit.Assert.*
import org.junit.Test
import kotlin.math.*

class MultiViewBowlTest {
    // Synthetic camera centres and nonuniform rim sampling simulate a perspective sweep.
    private fun sweep(r: Double, d: Double, motion: Double = 0.016, foot: Boolean = true): MultiViewBowl {
        val scan = MultiViewBowl()
        repeat(12) { i ->
            val eye = GroundPoint((i-6)*motion, 0.34)
            val y = 0.28 + i*0.002
            val rays = List(36) { j ->
                val angle = j*PI/18
                val t = angle + 0.2*sin(angle)
                val noise = 0.0004*sin(i*13.0+j)
                val point = GroundPoint((r/100+noise)*cos(t), r/100*sin(t))
                (point-eye)*(1/y)
            }
            val shape = if (foot) BowlPrior.ofShape(0.65, d/(2*r)) else null
            val badDepth = BowlSample(5.96, 1.35, DoubleArray(9) { 5.96 })
            scan.add(eye, y+0.1, rays, shape, badDepth)
        }
        return scan
    }

    @Test fun reconstructsMetricScaleDespiteBadSteelDepth() {
        val fit = sweep(5.25,4.2).fit()!!
        assertEquals(5.25,fit.radiusCm,0.1)
        assertEquals(4.2,fit.depthCm,0.12)
        assertEquals(251.24,fit.bowl.capacityMl,6.0)
        assertEquals("multi-view",fit.bowl.name)
        assertSame(BowlPrior.SHALLOW,sweep(5.0,3.6).fit()!!.bowl)
    }

    @Test fun rejectsRotationShortBaselineAndHiddenFoot() {
        assertNull(sweep(5.25,4.2,0.0).fit())
        assertNull(sweep(5.25,4.2,0.003).fit())
        assertNull(sweep(5.25,4.2,foot=false).fit())
    }

    @Test fun sameShapeAtTwiceTheScaleHoldsEightTimesAsMuch() {
        val small = sweep(4.0,3.2).fit()!!
        val large = sweep(8.0,6.4).fit()!!
        assertEquals(8.0,large.bowl.capacityMl/small.bowl.capacityMl,0.2)
    }

    @Test fun rimNeedsNoFootSoTheAiScanCanFitRoundedBowls() {
        val rim = sweep(5.25,4.2,foot=false).rim()!!
        assertEquals(0.0525,rim.r,0.001)
        assertEquals(0.1,rim.h,0.005)
        assertEquals(12,rim.inliers.size)
        assertNull(sweep(5.25,4.2,0.003,foot=false).rim()) // still no scale without sideways motion
    }

    @Test fun aiProfileBecomesItsOwnVolumeCurve() {
        val cylinder = BowlGeometry.fromProfile(4.0,4.0,DoubleArray(9) { 4.0 },"AI scan")
        assertEquals(201.06,cylinder.capacityMl,0.1)
        assertEquals("AI scan",cylinder.name)
        assertEquals(0.5,FillLevel.volumeFrac(0.5,cylinder),0.02)
        assertSame(BowlPrior.SHALLOW,BowlGeometry.fromProfile(4.9,3.4,DoubleArray(9) { 4.9-0.2*it },"AI scan"))
    }
}
