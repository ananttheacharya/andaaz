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

    /**
     * Legacy "self" mode (no reference ring): expected values are andaaz_metrology.color.mean_lab on the same
     * patches with `reference_mask=None` (computed with the Python package). A uniform patch loses all its colour.
     */
    @Test fun panColourMatchesThePipelinesSelfBalancedMeanLab() {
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

    /**
     * A pan on a neutral grey counter, drawn exactly as `_pan_scene` in services/ml/metrology/tests/test_metrology.py,
     * plain or under a warm (tungsten-ish) cast: every colour is pre-multiplied by (B 0.8, G 1.0, R 1.1).
     */
    private fun parityPan(counter: Scalar, wall: Scalar, food: Scalar, rimColour: Scalar): Pair<Mat, Ellipse> {
        val m = Mat(240, 320, CvType.CV_8UC3, counter)
        val c = Point(160.0, 120.0)
        Imgproc.ellipse(m, c, Size(80.0, 48.0), 0.0, 0.0, 360.0, wall, -1)
        Imgproc.ellipse(m, c, Size(72.0, 43.0), 0.0, 0.0, 360.0, food, -1)
        Imgproc.ellipse(m, c, Size(80.0, 48.0), 0.0, 0.0, 360.0, rimColour, 3)
        return m to Ellipse(160.0, 120.0, 80.0, 48.0, 0.0)
    }

    private fun neutralPan(food: Scalar) = parityPan(Scalar(170.0, 170.0, 170.0), Scalar(60.0, 60.0, 60.0), food, Scalar(215.0, 215.0, 215.0))
    private fun warmPan(food: Scalar) = parityPan(Scalar(136.0, 170.0, 187.0), Scalar(48.0, 60.0, 66.0), food, Scalar(172.0, 215.0, 237.0))

    /**
     * Surround-referenced white balance, as mom's `color_ref_lab` is now measured: expected values are
     * mean_lab(img, interior, reference_mask=surround_reference_mask(img, 160, 120, 80, 48)) from the Python package.
     */
    @Test fun panColourMatchesThePipelinesSurroundMeanLab() {
        val cases = listOf(
            neutralPan(Scalar(40.0, 120.0, 230.0)) to Lab(61.853, 37.688, 59.219),   // carrot
            neutralPan(Scalar(45.0, 60.0, 170.0)) to Lab(41.122, 44.237, 33.156),    // halwa
            neutralPan(Scalar(90.0, 140.0, 60.0)) to Lab(52.315, -36.469, 19.688),   // green
            warmPan(Scalar(32.0, 120.0, 253.0)) to Lab(59.904, 36.5, 57.781),
            warmPan(Scalar(36.0, 60.0, 187.0)) to Lab(39.688, 42.906, 32.406),
            warmPan(Scalar(72.0, 140.0, 66.0)) to Lab(50.565, -35.359, 19.0),
        )
        for ((scene, want) in cases) {
            val (img, rim) = scene
            assertNotNull("ring should be usable", PanColor.surround(img, rim)?.also { it.release() })
            val got = PanColor.measure(img, rim)!!
            assertTrue("$got vs $want", ciede2000(got, want) < 0.5)
        }
    }

    private fun hue(c: Lab) = Math.toDegrees(kotlin.math.atan2(c.b, c.a)).let { if (it < 0) it + 360 else it }

    @Test fun orangeCarrotAndRedBrownHalwaStayApartUnderAWarmLight() {
        val (carrotImg, rim) = warmPan(Scalar(32.0, 120.0, 253.0))
        val (halwaImg, _) = warmPan(Scalar(36.0, 60.0, 187.0))
        val carrot = PanColor.measure(carrotImg, rim)!!
        val halwa = PanColor.measure(halwaImg, rim)!!
        // True colours (no cast): carrot Lab(61.86, 37.69, 59.22) hue ~57.5 deg, halwa Lab(41.12, 44.23, 33.16) hue ~36.9 deg, dE00 ~25.
        assertEquals(57.5, hue(carrot), 3.0)
        assertEquals(36.9, hue(halwa), 3.0)
        assertEquals(25.06, ciede2000(carrot, halwa), 1.5)

        // Gray-world over the food itself (the old way) pushes both toward grey: carrot loses its red entirely.
        fun interior(img: Mat): Lab {
            val mask = Mat.zeros(img.size(), CvType.CV_8UC1)
            Imgproc.ellipse(mask, Point(160.0, 120.0), Size(60.0, 36.0), 0.0, 0.0, 360.0, Scalar(255.0), -1)
            return PanColor.measure(img, mask)!!
        }
        val carrotSelf = interior(carrotImg); val halwaSelf = interior(halwaImg)
        assertTrue("self carrot a* = ${carrotSelf.a}", carrotSelf.a < 0)
        assertTrue(ciede2000(carrotSelf, halwaSelf) < 20.0)
    }

    @Test fun aPanFillingTheFrameHasNoSurroundAndFallsBackToTheFood() {
        val (img, _) = neutralPan(Scalar(45.0, 60.0, 170.0))
        val huge = Ellipse(160.0, 120.0, 300.0, 200.0, 0.0)
        assertNull(PanColor.surround(img, huge))
        assertNotNull(PanColor.measure(img, Ellipse(160.0, 120.0, 150.0, 100.0, 0.0)))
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

    @Test fun aThickBrightLipIsNotReadAsAFullBowl() {
        // A real steel katori's rolled lip shows as a bright band just inside the rim, a perfect ellipse with no drop.
        val h = 0.5
        val (frame, rimTrue) = Scenes.katori(h, liquid = Scalar(150.0, 95.0, 90.0)) // dark blue: a weak edge against steel
        Scenes.draw(frame, rimTrue.scaled(0.92), Scenes.STEEL_RIM, 7)
        val g = Scenes.gray(frame)
        val finder = RimFinder()
        val rim = finder.outermost(finder.find(g))!!.ellipse
        val v = FillLevel.findSurface(g, rim)?.let { FillLevel.heightFrac(rim, it) }?.let { FillLevel.volumeFrac(it) }
        assertNotNull("no surface", v)
        assertEquals(FillLevel.volumeFrac(h), v!!, 0.12) // the band also pulls the rim fit in a little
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
        val targetH = FillLevel.heightForVolume(75.0 / BowlPrior.KATORI.capacityMl)

        val atTarget = VisionEngine(recipe(step))
        var ivs = (0..3).flatMap { atTarget.process(Scenes.katori(targetH, seed = it.toLong()).first, it * 400L, 0).interventions }
        assertTrue("at target: $ivs", ivs.any { it.checkId == "s2_milk_portion_ok" && it.severity == Severity.Info })
        assertTrue(ivs.none { it.severity >= Severity.Nudge })

        val tooMuch = VisionEngine(recipe(step))
        var last: VisionEngine.Output? = null
        // The warning waits for a steady level (a falling stream reads high), so hold the overfull bowl ~3 s.
        ivs = (0..7).flatMap { i -> tooMuch.process(Scenes.katori(0.78, seed = i.toLong()).first, i * 400L, 0).also { last = it }.interventions }
        assertTrue("too much: $ivs", ivs.any { it.checkId == "s2_milk_portion_less" && it.severity == Severity.Warn })
        val o = last!!.overlay!!
        assertEquals("fill_line", o.kind)
        assertNotNull(o.rim); assertNotNull(o.targetOval); assertNotNull(o.nowOval)
    }

    private fun milkStep() = Step("s2", "Add 75 ml milk.", null,
        checks = listOf(Check("s2_milk_portion", "portion", "warn", "milk", "75 ml", targetMl = 75.0, rel = 0.2)))

    @Test fun clearWaterIsReadFromItsRipplesAndHeldOnceStill() {
        // Liquid the colour of the steel: no edge at all, only the ripples of pouring show where it is.
        val h = 0.55
        val engine = VisionEngine(recipe(milkStep()))
        var out: VisionEngine.Output? = null
        for (i in 0..5) out = engine.process(Scenes.katori(h, liquid = Scenes.STEEL, ripple = i.toLong()).first, i * 250L, 0)
        val got = out!!.overlay!!.fillNowFrac
        assertNotNull("ripples gave no reading", got)
        assertEquals(FillLevel.volumeFrac(h), got!!.toDouble(), 0.1)
        // Pouring stops: the surface goes invisible again, the reading stays.
        for (i in 6..12) out = engine.process(Scenes.katori(h, liquid = Scenes.STEEL).first, i * 250L, 0)
        assertNotNull("still water lost its reading", out!!.overlay!!.fillNowFrac)
    }

    @Test fun clearWaterInAStillBowlIsNotInvented() {
        val engine = VisionEngine(recipe(milkStep()))
        var out: VisionEngine.Output? = null
        for (i in 0..5) out = engine.process(Scenes.katori(0.55, liquid = Scenes.STEEL).first, i * 250L, 0)
        assertNull(out!!.overlay!!.fillNowFrac)
    }

    @Test fun measuresTheBowlsShapeFromItsBase() {
        // A phone propped beside the stove looks down at 25–45°; steeper, a shallow bowl's base hides behind it
        // (then the katori default is kept, see aShapeThatCantBeSeenIsNotGuessed).
        for ((k, d) in listOf(0.75 to 0.45, 0.62 to 0.35, 0.8 to 0.3)) for (elev in listOf(25.0, 40.0)) {
            val (frame, _) = Scenes.katori(0.5, elevDeg = elev, baseRatio = k, depthRatio = d)
            val g = Scenes.gray(frame)
            val finder = RimFinder()
            val rim = finder.outermost(finder.find(g))!!.ellipse
            val shape = FillLevel.measureShape(g, rim)
            assertNotNull("k $k d $d elev $elev: no base", shape)
            assertEquals("base k $k d $d elev $elev", k, shape!!.baseRatio, 0.05)
            assertEquals("depth k $k d $d elev $elev", d, shape.depthRatio, 0.05)
        }
    }

    @Test fun aShapeThatCantBeSeenIsNotGuessed() {
        // Looking down steeply at a shallow bowl: only a sliver of its base shows. No shape beats a wrong one.
        val (frame, _) = Scenes.katori(0.5, elevDeg = 55.0, baseRatio = 0.62, depthRatio = 0.35)
        val g = Scenes.gray(frame)
        val finder = RimFinder()
        val rim = finder.outermost(finder.find(g))!!.ellipse
        val shape = FillLevel.measureShape(g, rim)
        assertTrue("guessed $shape", shape == null || (abs(shape.baseRatio - 0.62) < 0.08 && abs(shape.depthRatio - 0.35) < 0.08))
    }

    @Test fun aShallowBowlReadsRightWithoutBeingTold() {
        val (k, d) = 0.62 to 0.35
        val bowl = BowlPrior.ofShape(k, d)
        for (h in listOf(0.3, 0.6)) {
            val engine = VisionEngine(recipe(milkStep()))
            var out: VisionEngine.Output? = null
            for (i in 0..7) out = engine.process(Scenes.katori(h, elevDeg = 35.0, baseRatio = k, depthRatio = d).first, i * 250L, 0)
            val got = out!!.overlay!!.fillNowFrac
            assertNotNull("h $h: no reading", got)
            assertEquals("h $h", FillLevel.volumeFrac(h, bowl), got!!.toDouble(), 0.08)
        }
    }

    @Test fun anEmptyBowlShowsNoLevelAndIsNotMomsAmount() {
        val engine = VisionEngine(recipe(milkStep()))
        var out: VisionEngine.Output? = null
        val ivs = (0..7).flatMap { i -> engine.process(Scenes.katori(null, elevDeg = 35.0).first, i * 250L, 0).also { out = it }.interventions }
        assertNull(out!!.overlay!!.fillNowFrac)
        assertNull(out!!.overlay!!.nowOval)
        assertTrue(ivs.none { it.checkId.endsWith("_ok") })
    }

    @Test fun shallowKatoriDistinguishesShortTargetAndExcessDespiteWideRecipeTolerance() {
        val step = Step("s", "Add milk", null, checks = listOf(
            Check("milk", "portion", "warn", "milk", "65 ml", targetMl = 65.0, rel = 0.4)))
        // Heights under, at and over 65 ml on the weighed curve (h ≈ 0.41); this synthetic edge reads ~0.04 high.
        for ((height, action) in listOf(0.30 to "more", 0.39 to "ok", 0.55 to "less")) {
            val engine = VisionEngine(recipe(step))
            val calls = mutableListOf<String>()
            val liquid = when (action) {
                "more" -> Scalar(40.0, 165.0, 220.0)  // golden oil
                "less" -> Scalar(36.0, 110.0, 174.0)  // dal
                else -> Scalar(230.0, 235.0, 240.0)
            }
            val frame = Scenes.katori(height, 35.0, liquid = liquid, baseRatio = 0.65, depthRatio = 0.36).first
            try {
                repeat(15) { i ->
                    val out = engine.process(frame, 345_000L + 250L * i, 0)
                    calls += out.interventions.map { it.checkId }
                    if (i == 14) assertEquals("h=$height", action == "ok", out.overlay!!.fillOk)
                }
                assertEquals("h=$height", listOf("milk_$action"), calls)
            } finally { frame.release(); engine.release() }
        }
    }

    @Test fun aReturnedEmptyBowlClearsTheMatchAndAnyPendingSpeech() {
        val engine = VisionEngine(recipe(milkStep()))
        val empty = Scenes.katori(null, elevDeg = 35.0).first
        val filled = Scenes.katori(0.57, elevDeg = 35.0).first
        try {
            repeat(5) { engine.process(empty, it * 250L, 0) }
            val matches = (5..12).map { engine.process(filled, it * 250L, 0) }
            assertTrue(matches.last().toString(), matches.last().overlay!!.fillOk)
            val drained = engine.process(empty, 3250L, 0)
            assertNull(drained.overlay?.nowOval)
            assertTrue(drained.resolved.any { it.endsWith("_ok") })
            assertTrue(drained.interventions.isEmpty())
        } finally { empty.release(); filled.release(); engine.release() }
    }

    @Test fun movingTheBowlAwayCancelsQueuedConfirmation() {
        val engine = VisionEngine(recipe(milkStep()))
        val full = Scenes.katori(0.57, elevDeg = 35.0).first
        val counter = Scenes.counter()
        try {
            val start = (0..5).map { engine.process(full, it * 250L, 0) }
            assertTrue(start.last().overlay!!.fillOk)
            val gone = (6..12).map { engine.process(counter, it * 250L, 0) }
            assertNull(gone.last().overlay?.nowOval)
            assertTrue(gone.flatMap { it.resolved }.any { it.endsWith("_ok") })
        } finally { engine.release(); full.release(); counter.release() }
    }

    @Test fun shortGlareHoldsWithoutNewSpeechAndPauseForgetsTheBowl() {
        val engine = VisionEngine(recipe(milkStep()))
        val frame = Scenes.katori(0.58).first
        val glare = Mat(frame.size(), frame.type(), Scalar.all(255.0))
        val empty = Scenes.katori(null).first
        try {
            repeat(6) { engine.process(frame, 250L * it, 0) }
            val held = engine.process(glare, 1500L, 0)
            assertNotNull(held.overlay?.nowOval)
            assertTrue(held.interventions.isEmpty())
            repeat(6) {
                val after = engine.process(empty, 30_000L + 250L * it, 0)
                assertNull(after.overlay?.nowOval)
                assertTrue(after.interventions.isEmpty())
            }
        } finally { engine.release(); frame.release(); glare.release(); empty.release() }
    }

    @Test fun scanPrecedesCapacityFilteringAndUsesInclusiveLimits() {
        fun step(ml: Double) = milkStep().copy(checks = listOf(milkStep().checks.first().copy(targetMl = ml)))
        val engine = VisionEngine(recipe(step(300.0)))
        for (ml in listOf(65.0, 150.0, 240.0, 247.0)) assertTrue(engine.modeFor(step(ml)) is VisionEngine.Mode.Portion)
        for (ml in listOf(63.2, 248.0, 300.0)) {
            assertTrue(engine.shouldScan(step(ml)))
            assertTrue(engine.modeFor(step(ml)) is VisionEngine.Mode.None)
        }
        assertTrue(!engine.shouldScan(step(20.0)))
        val frame = Scenes.katori(null).first
        try {
            assertNull(engine.process(frame, 0, 0).overlay)
            engine.useBowl("s2", BowlPrior("scanned", 600.0, 0.6, 0.4))
            assertEquals(0.5f, engine.process(frame, 250, 0).overlay!!.fillTargetFrac!!, 0.001f)
            assertTrue(engine.modeFor(step(149.0)) is VisionEngine.Mode.None)
            assertTrue(engine.modeFor(step(570.0)) is VisionEngine.Mode.Portion)
            assertTrue(engine.modeFor(step(571.0)) is VisionEngine.Mode.None)
            val mixed = step(300.0).copy(checks = step(300.0).checks + Check("d", "doneness", "nudge", null, null, colorRefLab = listOf(40.0, 5.0, 20.0)))
            assertTrue(!engine.shouldScan(mixed))
            assertTrue(engine.modeFor(mixed) is VisionEngine.Mode.Doneness)
        } finally { engine.release(); frame.release() }
    }

    @Test fun aScannedBowlSetsTheTargetLine() {
        val engine = VisionEngine(recipe(milkStep()))
        val frame = Scenes.katori(null, elevDeg = 35.0).first
        try {
            engine.useBowl("s2", BowlPrior("scanned", 250.0, 0.6, 0.4))
            val out = (0..3).map { engine.process(frame, it * 250L, 0) }.last()
            assertEquals(75.0 / 250.0, out.overlay!!.fillTargetFrac!!.toDouble(), 1e-3)
            engine.useBowl("another step", BowlPrior("scanned", 500.0, 0.6, 0.4)) // not this step's bowl
            assertEquals(75.0 / 250.0, engine.process(frame, 1_250L, 0).overlay!!.fillTargetFrac!!.toDouble(), 1e-3)
        } finally { frame.release(); engine.release() }
    }

    @Test fun shallowKatoriMatchesTheWeighedPour() {
        // (grams on the scale, ml the phone showed through the plain 10 × 6.5 × 3.6 cm frustum), 18 Dec 2026.
        val frustum = BowlPrior.ofShape(0.65, 0.36, 5.0).capacityMl
        val pour = listOf(41 to 45, 50 to 52, 65 to 61, 91 to 81, 104 to 97, 122 to 106, 140 to 117, 153 to 124, 167 to 138, 176 to 145)
        for ((grams, shown) in pour) {
            val h = FillLevel.heightForVolume(shown / frustum, BowlPrior.SHALLOW.geometric)
            val ml = FillLevel.volumeFrac(h, BowlPrior.SHALLOW) * BowlPrior.SHALLOW.capacityMl
            assertEquals("$grams g", grams.toDouble(), ml, grams * 0.1)
        }
    }

    @Test fun teaspoonAmountsGetNoFillLine() {
        // 20 ml in a katori is a film on the floor: an empty katori would read as "mom's amount".
        val step = Step("s4", "Add 4 tsp oil.", null,
            checks = listOf(Check("s4_oil_portion", "portion", "warn", "milk", "20 ml", targetMl = 20.0, rel = 0.3)))
        val engine = VisionEngine(recipe(step))
        assertTrue(engine.modeFor(step) is VisionEngine.Mode.None)
        val out = engine.process(Scenes.katori(null).first, 0, 0)
        assertNull(out.overlay)
        assertTrue(out.interventions.isEmpty())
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
