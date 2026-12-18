package app.andaaz.vision

import app.andaaz.data.Check
import app.andaaz.data.Recipe
import app.andaaz.data.Step
import app.andaaz.live.Intervention
import app.andaaz.live.Overlay
import app.andaaz.live.Severity
import org.opencv.core.Mat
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
class VisionEngine(private val recipe: Recipe, private val prior: BowlPrior = BowlPrior.KATORI) {
    data class Output(
        val quality: Quality,
        val rim: Ellipse?,
        val overlay: Overlay?,
        val interventions: List<Intervention>,
        val resolved: List<String>,
        val status: String?,     // short state for the step card ("Watching the colour", "Too dark"), or null
    )

    sealed interface Mode {
        data class Portion(val check: Check, val name: String, val targetFrac: Double) : Mode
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
    private var overStreak = 0
    private val offered = mutableSetOf<String>()
    private val open = mutableSetOf<String>()
    private var seq = 0

    fun modeFor(step: Step): Mode {
        step.checks.firstOrNull { it.kind == "doneness" && it.colorRefLab != null }?.let { c ->
            return Mode.Doneness(c, Lab.of(c.colorRefLab)!!)
        }
        step.checks.firstOrNull { it.kind == "portion" && (it.targetMl ?: 0.0) > 0 && it.targetMl!! <= prior.capacityMl * 0.95 }?.let { c ->
            val name = recipe.ingredients.firstOrNull { it.id == c.ingredientId }?.name?.lowercase() ?: "it"
            return Mode.Portion(c, name, c.targetMl!! / prior.capacityMl)
        }
        return Mode.None
    }

    fun process(bgr: Mat, tMs: Long, stepIndex: Int): Output {
        val step = recipe.steps[stepIndex]
        if (step.id != stepId) startStep(step, tMs)
        val gray = Mat()
        Imgproc.cvtColor(bgr, gray, Imgproc.COLOR_BGR2GRAY)
        val q = FrameQuality.measure(gray, previous)
        previous?.release()
        previous = gray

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
        val targetH = FillLevel.heightForVolume(m.targetFrac, prior)
        val surface = FillLevel.findSurface(gray, rim, prior)
        val now = surface?.let { FillLevel.heightFrac(rim, it, prior) }?.let { FillLevel.volumeFrac(it, prior) }
        if (now != null) fills.addLast(tMs to now)
        while (fills.isNotEmpty() && tMs - fills.first().first > STABLE_MS) fills.removeFirst()

        val tol = m.check.rel ?: 0.3
        val smoothed = fills.map { it.second }.sorted().let { if (it.isEmpty()) null else it[it.size / 2] }
        val id = m.check.id
        var ok = false
        if (smoothed != null) {
            val err = (smoothed - m.targetFrac) / m.targetFrac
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
            fillTargetFrac = m.targetFrac.toFloat(), fillNowFrac = smoothed?.toFloat(),
            rim = rim.normalised(w, h), targetOval = FillLevel.surfaceAt(rim, targetH, prior).normalised(w, h),
            nowOval = surface?.normalised(w, h), fillOk = ok,
        )
        val status = when {
            smoothed == null -> "Fill to the line"
            ok -> "Mom's amount"
            else -> "${(smoothed / m.targetFrac * 100).roundToInt()}% of mom's amount"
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

    fun release() { previous?.release(); previous = null }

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
    }
}
