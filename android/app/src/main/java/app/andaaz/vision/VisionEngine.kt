package app.andaaz.vision

import app.andaaz.data.Check
import app.andaaz.data.Recipe
import app.andaaz.data.Step
import app.andaaz.live.Intervention
import app.andaaz.live.Overlay
import app.andaaz.live.Severity
import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * The camera tier of live mode, on the phone (docs/perception-spec.md L1/L2, docs/learner-ux.md §4–5).
 * Each analysis frame (BGR, already cropped to what the preview shows) gives back the overlay to draw and
 * any interventions for [app.andaaz.live.LiveCook.receive]; the gate there still decides what is spoken.
 *
 * What the active step needs decides what runs:
 * - a **portion** of a liquid with an ml target that fits in a katori: fill line on the bowl;
 * - a **doneness** check with mom's colour: the swatch, "that's mom's colour", "getting darker than mom's";
 * - either of them: frame quality and "I can't see the pan" guidance.
 * Steps with neither (prep, timed steps) leave the camera alone.
 *
 * Pure Kotlin + OpenCV, no Android classes, so it runs in JVM unit tests on synthetic frames.
 */
class VisionEngine(private val recipe: Recipe) {
    /** The bowl's shape: a standard katori until the bowl's own base has been measured (see [FillLevel.measureShape]). */
    private var prior = BowlPrior.SHALLOW   // the weighed demo katori; other bowls count as this size until measured
    private val scanned = java.util.concurrent.ConcurrentHashMap<String, BowlPrior>() // a step's bowl, measured in 3D (ArBowlScanView)
    private val shapes = ArrayList<BowlPrior>()
    data class Output(
        val quality: Quality,
        val rim: Ellipse?,
        val overlay: Overlay?,
        val interventions: List<Intervention>,
        val resolved: List<String>,
        val status: String?,     // short state for the step card ("Watching the colour", "Too dark"), or null
    )

    sealed interface Mode {
        data class Portion(val check: Check, val name: String) : Mode
        data class Doneness(val check: Check, val mom: Lab) : Mode
        data object None : Mode
    }

    private val rimFinder = RimFinder()
    private val tracker = RimTracker()
    private var previous: Mat? = null
    private var stepId: String? = null
    private var mode: Mode = Mode.None
    private var stepStartMs = 0L

    // Per-step state.
    private var doneness: DonenessTracker? = null
    private var lastColourMs = Long.MIN_VALUE / 2
    private var lastReading: DonenessReading? = null
    private var issueStreak = 0
    private var issue: QualityIssue? = null
    private var lastRimSeenMs = 0L
    private val fills = ArrayDeque<Pair<Long, Double>>()
    private var heldH: Double? = null       // last fill height read, as a share of the bowl's depth
    private var heldMs = 0L
    private var ripple: Mat? = null         // decaying per-pixel frame difference: where the contents move
    private val liquid = LiquidSurface()
    private var anchor: Ellipse? = null
    private var lastGood: Output? = null
    private var lastFrameMs = 0L
    private var shapeAttempts = 0
    private val offered = mutableSetOf<String>()
    private val open = mutableSetOf<String>()
    private var seq = 0

    // The bowl is unknown before the scan. Skip teaspoon-only steps and let depth establish the upper bound.
    fun shouldScan(step: Step): Boolean =
        step.checks.none { it.kind == "doneness" && it.colorRefLab != null } &&
            step.checks.any { it.kind == "portion" && it.targetMl?.let { ml -> ml.isFinite() && ml > 20.0 } == true }

    fun modeFor(step: Step): Mode = modeFor(step, scanned[step.id] ?: BowlPrior.SHALLOW)

    private fun modeFor(step: Step, bowl: BowlPrior): Mode {
        step.checks.firstOrNull { it.kind == "doneness" && it.colorRefLab != null }?.let { c ->
            return Mode.Doneness(c, Lab.of(c.colorRefLab)!!)
        }
        step.checks.firstOrNull { it.kind == "portion" && fits(it.targetMl, bowl) }?.let { c ->
            val name = recipe.ingredients.firstOrNull { it.id == c.ingredientId }?.name?.lowercase() ?: "it"
            return Mode.Portion(c, name)
        }
        return Mode.None
    }

    /**
     * Whether [ml] can be shown as a fill line in [bowl]. Below about a quarter of the bowl the surface sits
     * on the floor ring: an empty bowl and "4 tsp" look the same, so a spoon, not the camera, measures that.
     */
    fun fits(ml: Double?, bowl: BowlPrior): Boolean = ml != null && ml >= bowl.capacityMl * MIN_FILL && ml <= bowl.capacityMl * 0.95

    /** The bowl for [stepId], measured with depth: it replaces the assumed katori and the 2D shape guess. */
    fun useBowl(stepId: String, bowl: BowlPrior?) {
        if (bowl == null) scanned.remove(stepId) else scanned[stepId] = bowl
    }

    private fun scannedBowl() = stepId?.let { scanned[it] }

    fun process(bgr: Mat, tMs: Long, stepIndex: Int): Output {
        val step = recipe.steps[stepIndex]
        if (step.id != stepId) startStep(step, tMs)
        scannedBowl()?.let { if (prior !== it || shapeAttempts != SHAPE_ATTEMPTS) { resetBowl(); mode = modeFor(step, it) } }
        if (mode is Mode.Portion && (tMs - lastFrameMs > HOLD_MS || previous?.size() != bgr.size())) {
            resetBowl()
            tracker.reset()
            previous?.release(); previous = null
        }
        lastFrameMs = tMs
        val gray = Mat()
        Imgproc.cvtColor(bgr, gray, Imgproc.COLOR_BGR2GRAY)
        val prev = previous
        val q = FrameQuality.measure(gray, prev)
        previous = gray
        try {
            if (mode is Mode.Portion && anchor != null && q.issue == null) trackRipples(gray, prev, q)
            val out = measure(bgr, gray, q, step, tMs)
            val portion = mode as? Mode.Portion
            // Losing a bowl also invalidates queued guidance, even if the voice gate was waiting for silence.
            if (portion != null && out.overlay?.fillNowFrac == null && open.isNotEmpty()) {
                val resolved = out.resolved.toMutableList()
                for (suffix in listOf("_ok", "_more", "_less")) close(resolved, portion.check.id + suffix)
                return out.copy(resolved = resolved)
            }
            return out
        } finally { prev?.release() }
    }

    /** Accumulates where the picture changed between steady frames; a moving phone changes everything, so it resets. */
    private fun trackRipples(gray: Mat, prev: Mat?, q: Quality) {
        if (prev == null || prev.size() != gray.size() || q.motion > STEADY_MOTION) { ripple?.release(); ripple = null; return }
        val d = Mat(); val f = Mat()
        // Exposure changes move even a stationary wall. Compensate global gain before estimating ripple density.
        val gain = (q.brightness * 255 / Core.mean(prev).`val`[0].coerceAtLeast(1.0)).coerceIn(0.6, 1.6)
        if (abs(gain - 1) > 0.05) {
            prev.convertTo(d, CvType.CV_8U, gain)
            Core.absdiff(gray, d, d)
        } else Core.absdiff(gray, prev, d)
        d.convertTo(f, CvType.CV_32F)
        Imgproc.GaussianBlur(f, f, Size(5.0, 5.0), 1.5)
        val r = ripple ?: Mat.zeros(gray.size(), CvType.CV_32F).also { ripple = it }
        Core.multiply(r, Scalar(RIPPLE_DECAY), r)
        Core.max(r, f, r)
        d.release(); f.release()
    }

    private fun measure(bgr: Mat, gray: Mat, q: Quality, step: Step, tMs: Long): Output {

        val ivs = ArrayList<Intervention>()
        val resolved = ArrayList<String>()
        if (mode == Mode.None) return Output(q, null, null, ivs, resolved, null)

        // 1. Frame quality: measure nothing on a bad frame; say so once it has lasted about a second.
        val bad = q.issue
        issueStreak = if (bad != null && bad == issue) issueStreak + 1 else if (bad != null) 1 else 0
        issue = bad
        val cameraId = "${step.id}_camera"
        if (bad != null) {
            if (issueStreak >= QUALITY_FRAMES) offer(ivs, cameraId + "_" + bad.name.lowercase(), step, Severity.Nudge, bad.text)
            if (mode is Mode.Portion && issueStreak < QUALITY_FRAMES && bad != QualityIssue.Moving) {
                lastGood?.let { return it.copy(quality = q, interventions = emptyList(), resolved = emptyList()) }
            }
            if (mode is Mode.Portion) { resetBowl(); tracker.reset() }
            return Output(q, tracker.rim, null, ivs, resolved, bad.name)
        }
        QualityIssue.entries.forEach { close(resolved, cameraId + "_" + it.name.lowercase()) }

        // 2. The rim: the pan (doneness) or the katori (portion).
        val detected = anchor?.takeIf { rimFinder.stillVisible(gray, it) }
            ?: rimFinder.outermost(rimFinder.find(gray))?.ellipse
        val rim = tracker.update(detected)
        val frameId = "${step.id}_frame"
        if (rim == null) {
            if (mode is Mode.Portion) resetBowl()
            if (tMs - lastRimSeenMs > NO_RIM_MS) {
                val what = if (mode is Mode.Portion) "the katori" else "the pan"
                offer(ivs, frameId, step, Severity.Nudge, "I can't see $what. Move the phone so it's in view.",
                    Overlay("frame_guide", 0.2f, 0.3f, 0.8f, 0.75f, label = what.removePrefix("the ").replaceFirstChar(Char::uppercase)))
            }
            return Output(q, null, null, ivs, resolved, "Looking for ${if (mode is Mode.Portion) "the katori" else "the pan"}")
        }
        if (mode is Mode.Portion && (detected == null || !detected.near(rim, 0.16, 0.15))) {
            // The tracker may keep its ellipse through a hand. Don't let that extend an absent bowl forever.
            if (tMs - lastRimSeenMs <= 750) {
                lastGood?.let { return it.copy(interventions = emptyList(), resolved = emptyList()) }
            }
            resetBowl()
            tracker.reset()
            return Output(q, null, null, ivs, resolved, "Looking for the katori")
        }
        lastRimSeenMs = tMs
        close(resolved, frameId)

        val w = bgr.cols(); val h = bgr.rows()
        return when (val m = mode) {
            is Mode.Doneness -> doneness(bgr, rim, m, step, tMs, w, h, q, ivs, resolved)
            is Mode.Portion -> {
                val fixed = anchor
                // A cup across one side shrinks a fitted ellipse. Keep the opening fixed while the far edge stays put.
                if (fixed != null && (!rim.near(fixed, 0.16, 0.15) || abs(rim.b - fixed.b) > fixed.b * 0.12 ||
                        abs(rim.cy - fixed.cy) > fixed.a * 0.05 || abs(rim.angleDeg - fixed.angleDeg) > 7)) resetBowl()
                // Re-centre after a hand lets go of the bowl. A single bad fit must not change an active pour.
                if (fixed != null && heldH == null && detected != null && detected.near(rim, 0.02, 0.02) &&
                    !detected.near(fixed, 0.055, 0.055)) resetBowl()
                if (anchor == null) anchor = detected ?: rim
                portion(bgr, gray, anchor!!, m, step, tMs, w, h, q, ivs, resolved).also { lastGood = it }
            }
            Mode.None -> Output(q, rim, null, ivs, resolved, null)
        }
    }

    private fun doneness(bgr: Mat, rim: Ellipse, m: Mode.Doneness, step: Step, tMs: Long, w: Int, h: Int,
                         q: Quality, ivs: MutableList<Intervention>, resolved: MutableList<String>): Output {
        val tracker = doneness ?: DonenessTracker(m.mom, m.check.deltaE ?: 8.0, step.expectedS).also { doneness = it }
        if (tMs - lastColourMs >= COLOUR_EVERY_MS) {
            PanColor.measure(bgr, rim)?.let { lab -> lastReading = tracker.update(lab, (tMs - stepStartMs) / 1000.0) }
            lastColourMs = tMs
        }
        val r = lastReading
        val id = m.check.id
        when (r?.state) {
            DoneState.Done -> offer(ivs, id + "_done", step, Severity.Nudge, "That looks like mom's colour. Say next when you're happy with it.")
            DoneState.PastDone -> offer(ivs, id + "_past", step, Severity.Warn,
                "It's getting darker than mom's. Take it off the heat now.", offerClip = recipe.video != null)
            else -> Unit
        }
        val box = bbox(rim, w, h)
        val overlay = Overlay(
            "swatch", box[0], box[1], box[2], box[3], label = "You · Mom",
            rim = rim.normalised(w, h), swatchYours = r?.lab?.toArgb(), swatchMom = m.mom.toArgb(),
            match = r?.let { if (it.state == DoneState.Uninformative) null else it.progress.toFloat() },
        )
        val status = when (r?.state) {
            null, DoneState.Starting -> "Reading the colour"
            DoneState.Uninformative -> null
            DoneState.Done -> "Mom's colour"
            DoneState.PastDone -> "Darker than mom's"
            else -> "Colour ${(r.progress * 100).roundToInt()}% of the way"
        }
        return Output(q, rim, overlay, ivs, resolved, status)
    }

    private fun resetBowl() {
        fills.clear()
        heldH = null; ripple?.release(); ripple = null
        val bowl = scannedBowl()
        prior = bowl ?: BowlPrior.SHALLOW; shapes.clear(); shapeAttempts = if (bowl != null) SHAPE_ATTEMPTS else 0
        anchor = null; lastGood = null; liquid.reset()
    }

    private fun portion(bgr: Mat, gray: Mat, rim: Ellipse, m: Mode.Portion, step: Step, tMs: Long, w: Int, h: Int,
                        q: Quality, ivs: MutableList<Intervention>, resolved: MutableList<String>): Output {
        // Hands at placement can hide the foot. Recheck an unfamiliar shape after the hand moves away.
        if (shapeAttempts < SHAPE_ATTEMPTS && shapes.size < 6) {
            shapeAttempts++
            if (shapeAttempts <= SHAPE_FRAMES || shapeAttempts % 2 == 0) {
                FillLevel.measureShape(gray, rim)?.let { shapes += it }
                if (shapes.size >= SHAPE_FRAMES) {
                    val k = shapes.map { it.baseRatio }.sorted()[shapes.size / 2]
                    val d = shapes.map { it.depthRatio }.sorted()[shapes.size / 2]
                    val measured = BowlPrior.forProfile(k, d)
                    if (measured != prior) { prior = measured; fills.clear(); heldH = null }
                    if (prior == BowlPrior.SHALLOW || prior == BowlPrior.KATORI) shapeAttempts = SHAPE_ATTEMPTS
                }
            }
        }
        val targetFrac = m.check.targetMl!! / prior.capacityMl
        if (targetFrac > 0.95) return Output(q, rim, null, ivs, resolved, "Use a larger bowl")
        val targetH = FillLevel.heightForVolume(targetFrac, prior)
        if (!fits(m.check.targetMl, prior)) return Output(q, rim, null, ivs, resolved, "Measure with a spoon")
        val ripples = ripple?.let { FillLevel.ripples(it, rim) }
        // A lifted or tilted bowl also bends reflections. Don't initialise a water track until it settles.
        val found = if (heldH == null && q.motion > STEADY_MOTION) {
            fills.clear()
            null
        } else liquid.height(bgr, gray, rim, prior, ripples, heldH, q.brightness)
        if (liquid.returnedToStart) {
            heldH = null
            fills.clear()
            ripple?.release(); ripple = null
        }
        // Use a short median of independent frames. Held estimates never add votes or trigger new speech.
        while (fills.isNotEmpty() && tMs - fills.first().first > STABLE_MS) fills.removeFirst()
        if (found != null && fills.isNotEmpty() && tMs - fills.last().first > 750) fills.clear()
        if (found != null) fills.addLast(tMs to FillLevel.volumeFrac(found, prior))
        val recent = fills.takeLast(3).map { it.second }.sorted()
        // A shadow crossing steel can give a couple of weak water edges. Require one more vote for clear liquid.
        val votes = if (heldH == null && liquid.needsMotion) 3 else 2
        val fresh = shapeAttempts >= SHAPE_FRAMES && found != null && recent.size >= votes && recent.last() - recent.first() <= 0.15
        if (fresh) {
            val current = FillLevel.heightForVolume(recent[recent.size / 2], prior)
            // Suppress sub-pixel measurement chatter without delaying an actual pour.
            val previousHeight = heldH
            if (previousHeight == null || abs(current - previousHeight) > 0.012) heldH = current
            heldMs = tMs
        } else if (heldH != null && tMs - heldMs > STILL_HOLD_MS) {
            heldH = null
            fills.clear()
        }
        val surface = heldH?.let { FillLevel.surfaceAt(rim, it, prior) }
        val smoothed = heldH?.let { FillLevel.volumeFrac(it, prior) }
        val tol = minOf(m.check.rel ?: 0.15, 0.15)
        val id = m.check.id
        val err = smoothed?.let { (it - targetFrac) / targetFrac }
        val ok = err != null && abs(err) <= tol
        if (!ok) close(resolved, id + "_ok")
        if (err == null || err >= -tol) close(resolved, id + "_more")
        if (err == null || err <= tol) close(resolved, id + "_less")
        if (fresh && err != null) {
            val steady = fills.size >= 3 && tMs - fills.first().first >= STABLE_MS * 0.8 &&
                (fills.maxOf { it.second } - fills.minOf { it.second }) < 0.06
            when {
                ok && recent.all { abs(it - targetFrac) <= tol * targetFrac } -> {
                    offer(ivs, id + "_ok", step, Severity.Info, "That's mom's amount of ${m.name}.", speak = true)
                }
                // A falling stream reads high for a second or two: only warn once the level has held still.
                err > tol && steady && recent.first() > targetFrac * (1 + tol) -> {
                    offer(ivs, id + "_less", step, Severity.Warn,
                        "That's more ${m.name} than mom used. Pour a little back, down to the line.", offerClip = recipe.video != null)
                }
                err < -tol && steady -> {
                    offer(ivs, id + "_more", step, Severity.Nudge, "Thoda aur. A little more ${m.name}, up to the line.")
                }
            }
        }
        val box = bbox(rim, w, h)
        val overlay = Overlay(
            "fill_line", box[0], box[1], box[2], box[3], label = m.check.amount?.let { "${m.name} · $it" } ?: m.name,
            fillTargetFrac = targetFrac.toFloat(), fillNowFrac = smoothed?.toFloat(),
            rim = rim.normalised(w, h), targetOval = FillLevel.surfaceAt(rim, targetH, prior).normalised(w, h),
            nowOval = surface?.normalised(w, h), fillOk = ok,
        )
        val status = when {
            smoothed == null -> "Fill to the line"
            ok -> "Mom's amount"
            smoothed > targetFrac -> "Above the line"
            else -> "About ${(smoothed / targetFrac * 20).roundToInt() * 5}%"
        }
        return Output(q, rim, overlay, ivs, resolved, status)
    }

    private fun startStep(step: Step, tMs: Long) {
        stepId = step.id
        stepStartMs = tMs
        mode = modeFor(step)
        tracker.reset()
        doneness = null; lastReading = null; lastColourMs = Long.MIN_VALUE / 2
        issueStreak = 0; issue = null
        lastRimSeenMs = tMs
        resetBowl()
        open.clear(); offered.clear()
    }

    /** One intervention per [checkId] per step; the LiveCook gate applies spacing, cooldowns and quiet mode. */
    private fun offer(out: MutableList<Intervention>, checkId: String, step: Step, severity: Severity, text: String,
                      overlay: Overlay? = null, offerClip: Boolean = false, speak: Boolean = false) {
        if (!offered.add(checkId)) return
        open += checkId
        out += Intervention("cv${seq++}", checkId, step.id, severity, text, overlay = overlay, offerMomClip = offerClip, speakInfo = speak)
    }

    /** The condition behind [checkId] is fixed: close its sheet silently, and let it be raised again later. */
    private fun close(out: MutableList<String>, checkId: String) {
        if (open.remove(checkId)) { out += checkId; offered.remove(checkId) }
    }

    fun release() { previous?.release(); previous = null; ripple?.release(); ripple = null }

    private fun bbox(e: Ellipse, w: Int, h: Int): FloatArray {
        val pts = (0 until 16).map { e.point(it * Math.PI / 8) }
        return floatArrayOf(
            (pts.minOf { it.first } / w).toFloat().coerceIn(0f, 1f), (pts.minOf { it.second } / h).toFloat().coerceIn(0f, 1f),
            (pts.maxOf { it.first } / w).toFloat().coerceIn(0f, 1f), (pts.maxOf { it.second } / h).toFloat().coerceIn(0f, 1f),
        )
    }

    companion object {
        const val QUALITY_FRAMES = 4       // about a second at the analysis rate
        const val NO_RIM_MS = 6_000L
        const val COLOUR_EVERY_MS = 1_000L // doneness samples once a second, smoothed over 5
        const val STABLE_MS = 2_500L       // a fill level unchanged this long means pouring has stopped
        const val SHAPE_ATTEMPTS = 10     // cap retries when the bowl foot is hidden
        const val SHAPE_FRAMES = 3         // minimum readings before using a measured profile
        const val EMPTY_FRAC = 0.16        // readings below this share of the bowl are its floor, not contents
        const val MIN_FILL = 0.25          // smallest share of the bowl shown as a fill line
        const val HOLD_MS = 1_500L         // longer camera gaps may mean a different bowl
        const val STILL_HOLD_MS = 8_000L   // A featureless surface eventually needs fresh evidence.
        const val STEADY_MOTION = 0.004    // global shift (share of width) under which frame differences are the contents moving
        const val RIPPLE_DECAY = 0.8       // per analysis frame (4 fps): a ripple fades over about a second
    }
}
