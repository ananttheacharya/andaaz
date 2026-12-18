package app.andaaz.vision

import app.andaaz.data.Check
import app.andaaz.data.Ingredient
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.data.Step
import app.andaaz.live.Severity
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.BeforeClass
import org.junit.Test
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.Point
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import kotlin.math.abs

class VisionTest {
    companion object {
        @BeforeClass @JvmStatic fun loadOpenCv() = nu.pattern.OpenCV.loadLocally()

        val ORANGE = Scalar(40.0, 120.0, 230.0)   // grated carrot, raw
        val BROWN = Scalar(30.0, 60.0, 120.0)     // halwa, done
        val BURNT = Scalar(15.0, 25.0, 50.0)
    }

    // --- colour science: parity with andaaz_metrology ---------------------------------------------

    @Test fun ciede2000MatchesSharmaReferencePairs() {
        assertEquals(2.0425, ciede2000(Lab(50.0, 2.6772, -79.7751), Lab(50.0, 0.0, -82.7485)), 1e-4)
        assertEquals(27.1492, ciede2000(Lab(50.0, 2.5, 0.0), Lab(73.0, 25.0, -18.0)), 1e-4)
        assertEquals(2.3669, ciede2000(Lab(50.0, 0.0, 0.0), Lab(50.0, -1.0, 2.0)), 1e-4)
        assertEquals(0.0, ciede2000(Lab(61.0, 10.0, 20.0), Lab(61.0, 10.0, 20.0)), 1e-9)
    }

    /** Expected values are andaaz_metrology.color.mean_lab on the same patches (computed with the Python package). */
    @Test fun panColourMatchesThePipelinesMeanLab() {
        val cases = listOf(
            Scalar(40.0, 120.0, 230.0) to Lab(53.748, -6.328, 36.531),
            Scalar(30.0, 60.0, 120.0) to Lab(29.23, -3.234, 13.562),
            Scalar(200.0, 200.0, 205.0) to Lab(80.865, 0.016, 0.0),
            Scalar(90.0, 140.0, 60.0) to Lab(40.577, 0.0, 0.0),
        )
        for ((bgr, want) in cases) {
            val img = Mat(60, 80, CvType.CV_8UC3, bgr)
            val mask = Mat.zeros(60, 80, CvType.CV_8UC1)
            Imgproc.ellipse(mask, Point(40.0, 30.0), Size(30.0, 20.0), 0.0, 0.0, 360.0, Scalar(255.0), -1)
            val got = PanColor.measure(img, mask)!!
            assertTrue("$bgr: $got vs $want", ciede2000(got, want) < 0.5)
        }
    }

    // --- frame quality ------------------------------------------------------------------------------

    @Test fun aGoodFramePassesAndBadFramesSayWhy() {
        val (frame, _) = Scenes.pan(ORANGE)
        val g = Scenes.gray(frame)
        assertNull(FrameQuality.measure(g, null).issue)

        val blurred = Mat().also { Imgproc.GaussianBlur(g, it, Size(0.0, 0.0), 6.0) }
        assertEquals(QualityIssue.Blurry, FrameQuality.measure(blurred, null).issue)

        val dark = Mat().also { g.convertTo(it, -1, 0.08, 0.0) }
        assertEquals(QualityIssue.Dark, FrameQuality.measure(dark, null).issue)

        val glare = Mat().also { g.convertTo(it, -1, 1.0, 140.0) }
        assertEquals(QualityIssue.Glare, FrameQuality.measure(glare, null).issue)

        // A shaking phone shifts the whole picture; the food changing colour does not.
        val shifted = Mat().also { m ->
            val t = Mat(2, 3, CvType.CV_64F).also { it.put(0, 0, 1.0, 0.0, 18.0, 0.0, 1.0, 6.0) }
            Imgproc.warpAffine(g, m, t, g.size(), Imgproc.INTER_LINEAR, org.opencv.core.Core.BORDER_REFLECT)
        }
        assertEquals(QualityIssue.Moving, FrameQuality.measure(shifted, g).issue)
        val recoloured = Scenes.gray(Scenes.pan(BROWN, seed = 9).first)
        assertNull(FrameQuality.measure(recoloured, g).issue)
    }

    // --- rim finding --------------------------------------------------------------------------------

    @Test fun findsThePanRimEvenWithAHandOverIt() {
        val (frame, truth) = Scenes.pan(ORANGE)
        Scenes.hand(frame, 330.0, 140.0)
        val found = RimFinder().find(Scenes.gray(frame)).firstOrNull()?.ellipse
        assertNotNull(found); found!!
        assertTrue("centre $found vs $truth", abs(found.cx - truth.cx) < 6 && abs(found.cy - truth.cy) < 6)
        assertTrue("axes $found vs $truth", abs(found.a - truth.a) / truth.a < 0.06 && abs(found.ratio - truth.ratio) < 0.06)
    }

    @Test fun anEmptyCounterHasNoRim() {
        assertTrue(RimFinder().find(Scenes.gray(Scenes.counter())).isEmpty())
    }

    @Test fun trackerSmoothsSmallMovesAndHoldsThroughAShortGap() {
        val t = RimTracker()
        val e = Ellipse(240.0, 190.0, 140.0, 84.0, 0.0)
        t.update(e)
        t.update(e.copy(cx = 244.0))
        assertEquals(242.0, t.rim!!.cx, 1e-9)
        repeat(3) { t.update(null) }
        assertNotNull(t.rim)
        // A different object needs two agreeing frames before the tracker switches to it.
        val other = Ellipse(100.0, 100.0, 60.0, 30.0, 0.0)
        t.update(other); assertEquals(242.0, t.rim!!.cx, 1e-9)
        t.update(other); assertEquals(100.0, t.rim!!.cx, 1e-9)
    }

    // --- fill level ---------------------------------------------------------------------------------

    @Test fun fillGeometryRoundTrips() {
        for (v in listOf(0.1, 0.33, 0.5, 0.8)) assertEquals(v, FillLevel.volumeFrac(FillLevel.heightForVolume(v)), 1e-6)
        val rim = Ellipse(240.0, 150.0, 110.0, 84.3, 0.0)
        for (h in listOf(0.2, 0.5, 0.8)) assertEquals(h, FillLevel.heightFrac(rim, FillLevel.surfaceAt(rim, h))!!, 1e-6)
    }

    /**
     * Accuracy, as a share of the katori's capacity, by how steeply the phone looks down: from the side
     * the drop of the surface is a strong cue; looking nearly straight down only its size is left.
     */
    @Test fun readsTheFillLevelOfAKatoriFromOneFrame() {
        val tolerance = mapOf(40.0 to 0.08, 55.0 to 0.08, 70.0 to 0.12)
        for (elev in tolerance.keys) for (h in listOf(0.25, 0.5, 0.75)) {
            val (frame, rimTrue) = Scenes.katori(h, elevDeg = elev)
            val g = Scenes.gray(frame)
            val finder = RimFinder()
            val rim = finder.outermost(finder.find(g))?.ellipse
            assertNotNull("elev $elev h $h: no rim", rim); rim!!
            assertTrue("elev $elev h $h: rim $rim vs $rimTrue", rim.near(rimTrue, 0.05, 0.05))
            val surface = FillLevel.findSurface(g, rim)
            assertNotNull("elev $elev h $h: no surface", surface)
            val got = FillLevel.volumeFrac(FillLevel.heightFrac(rim, surface!!)!!)
            val want = FillLevel.volumeFrac(h)
            assertEquals("elev $elev h $h", want, got, tolerance.getValue(elev))
        }
    }

    @Test fun aSurfaceAtTheBrimIsNotReadAsTheRimsLip() {
        // Above ~80 % of the depth the surface is within 5 % of the rim: unreadable rather than wrong.
        val (frame, _) = Scenes.katori(0.97)
        val g = Scenes.gray(frame)
        val finder = RimFinder()
        val rim = finder.outermost(finder.find(g))!!.ellipse
        val v = FillLevel.findSurface(g, rim)?.let { FillLevel.heightFrac(rim, it) }?.let { FillLevel.volumeFrac(it) }
        assertTrue("brim read as $v", v == null || v > 0.6)
    }

    @Test fun anEmptyKatoriReadsAsAboutEmpty() {
        val (frame, _) = Scenes.katori(null)
        val g = Scenes.gray(frame)
        val finder = RimFinder()
        val rim = finder.outermost(finder.find(g))!!.ellipse
        val surface = FillLevel.findSurface(g, rim)
        val v = surface?.let { FillLevel.heightFrac(rim, it) }?.let { FillLevel.volumeFrac(it) } ?: 0.0
        assertTrue("empty read as $v", v < 0.12)
    }

    // --- doneness -----------------------------------------------------------------------------------

    private fun labOf(bgr: Scalar): Lab {
        val (frame, rim) = Scenes.pan(bgr)
        return PanColor.measure(frame, rim)!!
    }

    @Test fun donenessWaitsForMomsTimeThenCallsDoneThenPastDone() {
        val start = labOf(ORANGE); val mom = labOf(BROWN); val burnt = labOf(BURNT)
        val t = DonenessTracker(mom, tolDeltaE = 6.0, expectedS = 100.0)
        assertEquals(DoneState.Starting, t.update(start, 0.0).state)
        assertEquals(DoneState.Starting, t.update(start, 1.0).state)
        assertEquals(DoneState.Cooking, t.update(start, 2.0).state) // the third sample fixes the start colour
        // Already at mom's colour at 20 s: too early by mom's time, so not "done" yet.
        var r = t.update(mom, 20.0)
        repeat(6) { r = t.update(mom, 21.0 + it) }
        assertTrue("early: ${r.state}", r.state != DoneState.Done)
        repeat(3) { r = t.update(mom, 45.0 + it) }
        assertEquals(DoneState.Done, r.state)
        repeat(10) { r = t.update(burnt, 60.0 + it) }
        assertEquals(DoneState.PastDone, r.state)
    }

    @Test fun colourThatStartsAtMomsSaysNothing() {
        val mom = labOf(BROWN)
        val t = DonenessTracker(mom, tolDeltaE = 6.0)
        var r = t.update(mom, 0.0)
        repeat(4) { r = t.update(mom, it.toDouble()) }
        assertEquals(DoneState.Uninformative, r.state)
    }

    // --- the engine, end to end ---------------------------------------------------------------------

    private fun recipe(vararg steps: Step) = Recipe("r", "Gajar ka halwa", null, 4, null,
        listOf(Ingredient("milk", "Milk", "ek katori doodh"), Ingredient("carrot", "Carrot", null)), steps.toList(), RecipeStatus.Ready)

    @Test fun engineCallsMomsColourAfterHerTimeAndWarnsWhenItGoesPast() {
        val mom = labOf(BROWN)
        val step = Step("s1", "Cook until deep red-brown.", null, expectedS = 60.0,
            checks = listOf(Check("s1_doneness", "doneness", "nudge", null, null, colorRefLab = listOf(mom.l, mom.a, mom.b), deltaE = 6.0)))
        val engine = VisionEngine(recipe(step))
        assertTrue(engine.modeFor(step) is VisionEngine.Mode.Doneness)
        val said = mutableListOf<Pair<Long, String>>()
        var t = 0L
        fun feed(colour: Scalar, seconds: Int) = repeat(seconds) {
            val out = engine.process(Scenes.pan(colour, seed = t).first, t, 0)
            out.interventions.forEach { said += t to it.checkId }
            assertNotNull("t=$t", out.rim)
            assertEquals("swatch", out.overlay?.kind)
            t += 1000
        }
        feed(ORANGE, 5)
        feed(BROWN, 40)
        val done = said.firstOrNull { it.second == "s1_doneness_done" }
        assertNotNull("never said done: $said", done)
        assertTrue("done before 40 % of mom's time: $done", done!!.first >= 24_000)
        feed(BURNT, 12)
        assertTrue("no past-done warning: $said", said.any { it.second == "s1_doneness_past" })
    }

    @Test fun engineDrawsTheFillLineAndWarnsWhenTooMuchIsPoured() {
        val step = Step("s2", "Add 75 ml milk.", null,
            checks = listOf(Check("s2_milk_portion", "portion", "warn", "milk", "75 ml", targetMl = 75.0, rel = 0.2)))
        val mode = VisionEngine(recipe(step)).modeFor(step)
        assertTrue(mode is VisionEngine.Mode.Portion)
        val targetH = FillLevel.heightForVolume((mode as VisionEngine.Mode.Portion).targetFrac)

        val atTarget = VisionEngine(recipe(step))
        var ivs = (0..3).flatMap { atTarget.process(Scenes.katori(targetH, seed = it.toLong()).first, it * 400L, 0).interventions }
        assertTrue("at target: $ivs", ivs.any { it.checkId == "s2_milk_portion_ok" && it.severity == Severity.Info })
        assertTrue(ivs.none { it.severity >= Severity.Nudge })

        val tooMuch = VisionEngine(recipe(step))
        var last: VisionEngine.Output? = null
        ivs = (0..3).flatMap { i -> tooMuch.process(Scenes.katori(0.78, seed = i.toLong()).first, i * 400L, 0).also { last = it }.interventions }
        assertTrue("too much: $ivs", ivs.any { it.checkId == "s2_milk_portion_less" && it.severity == Severity.Warn })
        val o = last!!.overlay!!
        assertEquals("fill_line", o.kind)
        assertNotNull(o.rim); assertNotNull(o.targetOval); assertNotNull(o.nowOval)
    }

    @Test fun engineAsksToMoveThePhoneWhenItCantSeeThePan() {
        val step = Step("s1", "Cook.", null,
            checks = listOf(Check("s1_doneness", "doneness", "nudge", null, null, colorRefLab = listOf(40.0, 5.0, 20.0), deltaE = 8.0)))
        val engine = VisionEngine(recipe(step))
        val ivs = (0..8).flatMap { engine.process(Scenes.counter(it.toLong()), it * 1000L, 0).interventions }
        assertEquals(listOf("s1_frame"), ivs.map { it.checkId })
        // The pan comes into view: the guidance closes silently.
        val out = engine.process(Scenes.pan(ORANGE).first, 10_000L, 0)
        assertEquals(listOf("s1_frame"), out.resolved)
    }

    @Test fun engineSaysWhenItIsTooDarkAndMeasuresNothing() {
        val step = Step("s1", "Cook.", null,
            checks = listOf(Check("s1_doneness", "doneness", "nudge", null, null, colorRefLab = listOf(40.0, 5.0, 20.0), deltaE = 8.0)))
        val engine = VisionEngine(recipe(step))
        val dark = Mat().also { Scenes.pan(ORANGE).first.convertTo(it, -1, 0.07, 0.0) }
        val outs = (0..4).map { engine.process(dark, it * 300L, 0) }
        assertTrue(outs.all { it.overlay == null })
        assertEquals(listOf("s1_camera_dark"), outs.flatMap { it.interventions }.map { it.checkId })
    }

    @Test fun stepsWithoutCameraChecksLeaveTheCameraAlone() {
        val step = Step("s0", "Grate the carrots.", null, checks = listOf(Check("s0_timing", "timing", "info", null, null)))
        val out = VisionEngine(recipe(step)).process(Scenes.counter(), 0, 0)
        assertNull(out.overlay); assertTrue(out.interventions.isEmpty())
    }
}
