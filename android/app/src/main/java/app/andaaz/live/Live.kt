package app.andaaz.live

/**
 * Learner live mode, shaped like schemas/live_protocol.schema.json so a server stream can replace
 * the on-device engine ([LiveCook]) without touching the screen. Includes the additions proposed in
 * docs/learner-ux.md §6: overlay kinds, intervention.resolved, quiet/help commands, pause reasons.
 */
enum class Severity { Info, Nudge, Warn, Urgent }

enum class StepState { Pending, Active, Verifying, Done, Skipped }

enum class PauseReason { User, Call, Background, Away }

/** intervention.overlay. Box is normalised (0..1) to the camera frame, from kitchen_state.objects[track_id]. */
data class Overlay(
    val kind: String,                 // fill_line | spoon_count | pour_meter | cut_grid | swatch | timer_ring | heat | tag | ghost | frame_guide
    val left: Float, val top: Float, val right: Float, val bottom: Float,
    val label: String? = null,
    val fillTargetFrac: Float? = null,
    val fillNowFrac: Float? = null,
    // Camera checks (app.andaaz.vision) draw on the tracked rim itself, in the frame's normalised coordinates.
    val rim: app.andaaz.vision.OvalN? = null,
    val targetOval: app.andaaz.vision.OvalN? = null,   // fill_line: where the surface should reach
    val nowOval: app.andaaz.vision.OvalN? = null,      // fill_line: where it is now
    val fillOk: Boolean = false,
    val swatchYours: Int? = null,                      // swatch: 0xAARRGGBB of the pan now
    val swatchMom: Int? = null,                        // swatch: mom's colour at "done"
    val match: Float? = null,                          // swatch: 0..1, how close (drawn as 5 dots)
)

data class Intervention(
    val id: String,
    val checkId: String,
    val stepId: String,
    val severity: Severity,
    val text: String,
    val refImageUrl: String? = null,
    val refIsIllustration: Boolean = false, // ref_image_kind = generated
    val offerMomClip: Boolean = false,
    val overlay: Overlay? = null,
    val expectsResponse: Boolean = false,
    val tier: String = "deterministic",
    val speakInfo: Boolean = false,
) {
    val spoken get() = severity != Severity.Info || speakInfo
}

enum class Command { Next, Back, Repeat, Pause, Resume, PlayMom, ShowReference, Quiet, Help, End }

/** Voice barge-in (docs/learner-ux.md §5): English and Hinglish words for each command; null = a free question. */
fun parseCommand(heard: String): Command? {
    val t = " " + heard.lowercase().replace(Regex("[^\\p{L}\\p{M}\\p{N}]+"), " ").trim() + " "
    fun has(vararg w: String) = w.any { t.contains(" $it ") }
    val mom = has("mom", "maa", "mummy", "mumma", "mom's", "माँ", "मम्मी")
    return when {
        // "show me mom" plays her clip; "Mom ne kitna daala tha?" is a question, not a command.
        mom && (has("show", "play", "clip", "video", "dikhao", "dikha", "दिखाओ") || t.trim() in setOf("mom", "maa", "mummy")) -> Command.PlayMom
        mom -> null
        has("next", "aage", "agla", "agle", "आगे", "अगला") -> Command.Next
        has("back", "previous", "peeche", "pichla", "पीछे", "पिछला") -> Command.Back
        has("repeat", "again", "dobara", "phir se", "दोबारा", "फिर से") -> Command.Repeat
        has("resume", "continue", "chalo", "shuru", "चलो", "शुरू") -> Command.Resume
        has("pause", "wait", "ruko", "rukho", "रुको") -> Command.Pause
        has("quiet", "chup", "shh", "चुप") -> Command.Quiet
        has("reference", "picture", "photo", "tasveer") -> Command.ShowReference
        has("help", "madad", "मदद") -> Command.Help
        has("end", "stop", "finish", "khatam", "खत्म", "ख़त्म") -> Command.End
        else -> null
    }
}

/** A free question that asks for an amount ("kitna daala?", "how much salt?"): answered from the recipe graph. */
fun asksAmount(heard: String): Boolean = Regex("kitna|kitni|kitne|how much|how many|कितना|कितनी").containsMatchIn(heard.lowercase())

/**
 * The client side of the speaking rules in docs/learner-ux.md §5, in order: hysteresis, urgent skips
 * everything, don't talk over the user, quiet mode, 6 s between lines, 20 s per check, at most 3
 * nudges/warns per step, one active intervention with a severity queue that drops stale ones.
 */
class InterventionGate(
    private val minGapMs: Long = 6_000,
    private val checkCooldownMs: Long = 20_000,
    private val maxPerStep: Int = 3,
    private val hysteresis: Int = 2,
) {
    var quiet = false
    private var lastSpokeAt = Long.MIN_VALUE / 2
    private val lastByCheck = mutableMapOf<String, Long>()
    private val perStep = mutableMapOf<String, Int>()
    private val streak = mutableMapOf<String, Int>()
    private val queue = mutableListOf<Intervention>()

    /** One reading of a check; true once it has failed [hysteresis] times in a row. A pass resets it. */
    fun observe(checkId: String, failing: Boolean): Boolean {
        val n = if (failing) (streak[checkId] ?: 0) + 1 else 0
        streak[checkId] = n
        return n >= hysteresis
    }

    fun offer(iv: Intervention) { queue += iv }
    fun cancel(checkId: String) { queue.removeAll { it.checkId == checkId } }

    /** A step line or answer was spoken: it counts toward the 6 s spacing. */
    fun spoke(nowMs: Long) { lastSpokeAt = nowMs }

    /** The intervention to show now, or null. Drops ones whose moment passed or that are already resolved. */
    fun next(nowMs: Long, currentStepId: String, userSpeaking: Boolean, resolved: Set<String> = emptySet()): Intervention? {
        queue.removeAll { (it.stepId != currentStepId && it.severity != Severity.Urgent) || it.checkId in resolved }
        val iv = queue.maxByOrNull { it.severity.ordinal } ?: return null
        if (iv.severity == Severity.Urgent) return take(iv, nowMs)
        if (iv.spoken) {
            if (quiet) { queue.remove(iv); return null }
            if (userSpeaking || nowMs - lastSpokeAt < minGapMs) return null
            if ((perStep[iv.stepId] ?: 0) >= maxPerStep) { queue.remove(iv); return null }
        }
        lastByCheck[iv.checkId]?.let { if (nowMs - it < checkCooldownMs) { queue.remove(iv); return null } }
        if (iv.spoken) perStep[iv.stepId] = (perStep[iv.stepId] ?: 0) + 1
        return take(iv, nowMs)
    }

    private fun take(iv: Intervention, nowMs: Long): Intervention {
        queue.remove(iv)
        lastByCheck[iv.checkId] = nowMs
        if (iv.spoken) lastSpokeAt = nowMs
        return iv
    }
}
