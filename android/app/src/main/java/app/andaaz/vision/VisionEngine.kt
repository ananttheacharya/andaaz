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
    private var prior = BowlPrior.KATORI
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
    private var overStreak = 0
    private val offered = mutableSetOf<String>()
    private val open = mutableSetOf<String>()
    private var seq = 0

    fun modeFor(step: Step): Mode {
        step.checks.firstOrNull { it.kind == "doneness" && it.colorRefLab != null }?.let { c ->
            return Mode.Doneness(c, Lab.of(c.colorRefLab)!!)
        }
        step.checks.firstOrNull { it.kind == "portion" && fits(it.targetMl, BowlPrior.KATORI) }?.let { c ->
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

    fun process(bgr: Mat, tMs: Long, stepIndex: Int): Output {
        val step = recipe.steps[stepIndex]
        if (step.id != stepId) startStep(step, tMs)
        val gray = Mat()
        Imgproc.cvtColor(bgr, gray, Imgproc.COLOR_BGR2GRAY)
        val prev = previous
        val q = FrameQuality.measure(gray, prev)
        previous = gray
        try {
            if (mode is Mode.Portion) trackRipples(gray, prev, q)
            return measure(bgr, gray, q, step, tMs)
        } finally { prev?.release() }
    }

    /** Accumulates where the picture changed between steady frames; a moving phone changes everything, so it resets. */
    private fun trackRipples(gray: Mat, prev: Mat?, q: Quality) {
        if (prev == null || prev.size() != gray.size() || q.motion > STEADY_MOTION) { ripple?.release(); ripple = null; return }
        val d = Mat(); val f = Mat()
        Core.absdiff(gray, prev, d)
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
            return Output(q, tracker.rim, null, ivs, resolved, bad.name)
        }
        QualityIssue.entries.forEach { close(resolved, cameraId + "_" + it.name.lowercase()) }

        // 2. The rim: the pan (doneness) or the katori (portion).
        val rim = tracker.update(rimFinder.outermost(rimFinder.find(gray))?.ellipse)
        val frameId = "${step.id}_frame"
        if (rim == null) {
            if (tMs - lastRimSeenMs > NO_RIM_MS) {
                heldH = null // a bowl gone this long may come back as another bowl
                val what = if (mode is Mode.Portion) "the katori" else "the pan"
                offer(ivs, frameId, step, Severity.Nudge, "I can't see $what. Move the phone so it's in view.",
                    Overlay("frame_guide", 0.2f, 0.3f, 0.8f, 0.75f, label = what.removePrefix("the ").replaceFirstChar(Char::uppercase)))
            }
            return Output(q, null, null, ivs, resolved, "Looking for ${if (mode is Mode.Portion) "the katori" else "the pan"}")
        }
        lastRimSeenMs = tMs
        close(resolved, frameId)

        val w = bgr.cols(); val h = bgr.rows()
        return when (val m = mode) {
            is Mode.Doneness -> doneness(bgr, rim, m, step, tMs, w, h, q, ivs, resolved)
            is Mode.Portion -> portion(gray, rim, m, step, tMs, w, h, q, ivs, resolved)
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

    private fun portion(gray: Mat, rim: Ellipse, m: Mode.Portion, step: Step, tMs: Long, w: Int, h: Int,
                        q: Quality, ivs: MutableList<Intervention>, resolved: MutableList<String>): Output {
        // Measure the bowl's shape on the first frames of the step, then keep it: the median of a few readings.
        if (shapes.size < SHAPE_FRAMES) FillLevel.measureShape(gray, rim)?.let { s ->
            shapes += s
            if (shapes.size >= 3) {
                val k = shapes.map { it.baseRatio }.sorted()[shapes.size / 2]
                val d = shapes.map { it.depthRatio }.sorted()[shapes.size / 2]
                prior = BowlPrior.ofShape(k, d)
                fills.clear()
            }
        }
        val targetFrac = (m.check.targetMl!! / prior.capacityMl).coerceAtMost(0.95)
        val targetH = FillLevel.heightForVolume(targetFrac, prior)
        val ripples = ripple?.let { FillLevel.ripples(it, rim) }
        val last = heldH?.let { FillLevel.surfaceAt(rim, it, prior) }
        val found = FillLevel.findSurface(gray, rim, prior, ripples = ripples, previous = last)
        found?.let { FillLevel.heightFrac(rim, it, prior) }?.let { h ->
            // The floor ring of an empty bowl looks just like a thin layer: read anything that low as empty.
            if (FillLevel.volumeFrac(h, prior) < EMPTY_FRAC) { heldH = null; fills.clear() } else { heldH = h; heldMs = tMs }
        }
        // A level only changes when something is poured in or out, and that moves the contents. So while the
        // bowl is still, keep the last reading (clear water is often only seen while it ripples); drop it once
        // things moved and nothing was read for a while.
        if (found == null && heldH != null && ripples != null && tMs - heldMs > HOLD_MS) heldH = null
        val surface = heldH?.let { FillLevel.surfaceAt(rim, it, prior) }
        val now = heldH?.let { FillLevel.volumeFrac(it, prior) }
        if (now != null) fills.addLast(tMs to now)
        while (fills.isNotEmpty() && tMs - fills.first().first > STABLE_MS) fills.removeFirst()

        val tol = m.check.rel ?: 0.3
        val smoothed = fills.map { it.second }.sorted().let { if (it.isEmpty()) null else it[it.size / 2] }
        val id = m.check.id
        var ok = false
        if (smoothed != null) {
            val err = (smoothed - targetFrac) / targetFrac
            ok = abs(err) <= tol
            overStreak = if (err > tol) overStreak + 1 else 0
            val steady = fills.size >= 3 && tMs - fills.first().first >= STABLE_MS * 0.8 &&
                (fills.maxOf { it.second } - fills.minOf { it.second }) < 0.06
            when {
                ok -> {
                    if (id + "_more" in open || id + "_less" in open) { close(resolved, id + "_more"); close(resolved, id + "_less") }
                    offer(ivs, id + "_ok", step, Severity.Info, "That's mom's amount of ${m.name}.")
                }
                overStreak >= 2 -> offer(ivs, id + "_less", step, Severity.Warn,
                    "That's more ${m.name} than mom used. Pour a little back, down to the line.", offerClip = recipe.video != null)
                err < -tol && steady -> offer(ivs, id + "_more", step, Severity.Nudge, "Thoda aur. A little more ${m.name}, up to the line.")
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
            else -> "${(smoothed / targetFrac * 100).roundToInt()}% of mom's amount"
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
        fills.clear(); overStreak = 0
        heldH = null; ripple?.release(); ripple = null
        prior = BowlPrior.KATORI; shapes.clear()
        open.clear(); offered.clear()
    }

    /** One intervention per [checkId] per step; the LiveCook gate applies spacing, cooldowns and quiet mode. */
    private fun offer(out: MutableList<Intervention>, checkId: String, step: Step, severity: Severity, text: String,
                      overlay: Overlay? = null, offerClip: Boolean = false) {
        if (!offered.add(checkId)) return
        open += checkId
        out += Intervention("cv${seq++}", checkId, step.id, severity, text, overlay = overlay, offerMomClip = offerClip)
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
        const val SHAPE_FRAMES = 6         // base-ring readings per step before the bowl's shape is fixed
        const val EMPTY_FRAC = 0.12        // readings below this share of the bowl are its floor, not contents
        const val MIN_FILL = 0.25          // smallest share of the bowl shown as a fill line
        const val HOLD_MS = 1_500L         // keep a fill reading this long through moving, unreadable frames
        const val STEADY_MOTION = 0.004    // global shift (share of width) under which frame differences are the contents moving
        const val RIPPLE_DECAY = 0.8       // per analysis frame (4 fps): a ripple fades over about a second
    }
}
