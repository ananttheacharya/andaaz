package app.andaaz.live

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import app.andaaz.data.Recipe
import app.andaaz.data.Step

/**
 * The on-device ("deterministic") tier of live mode: step card, timers, timing and heat checks
 * from the recipe graph, voice commands. It is also the offline fallback (docs/learner-ux.md §5).
 * Camera checks (fill line, cut size, doneness) need the perception runtime, which is not on main
 * yet; its interventions arrive through [receive] in the same shape and use the same gate.
 */
class LiveCook(private val recipe: Recipe, private val say: (String) -> Unit) {
    val gate = InterventionGate()
    var index by mutableIntStateOf(0); private set
    var stepElapsedMs by mutableLongStateOf(0L); private set
    var totalMs by mutableLongStateOf(0L); private set
    var paused by mutableStateOf<PauseReason?>(null); private set
    var active by mutableStateOf<Intervention?>(null); private set
    var finished by mutableStateOf(false); private set
    var resolvedId by mutableStateOf<String?>(null); private set // shows a quiet ✓ as the sheet closes
    var quiet by mutableStateOf(false); private set

    val steps: List<Step> get() = recipe.steps
    val step: Step get() = steps[index]

    private var lastTick = -1L
    private var activeSince = 0L
    private val offered = mutableSetOf<String>()
    private val resolved = mutableSetOf<String>()
    private var seq = 0

    fun start(nowMs: Long) { lastTick = nowMs; announce(nowMs) }

    /** Call about once a second. */
    fun tick(nowMs: Long, userSpeaking: Boolean) {
        if (finished) return
        val dt = if (lastTick < 0) 0 else nowMs - lastTick
        lastTick = nowMs
        if (paused != null) return
        stepElapsedMs += dt
        totalMs += dt
        runChecks()
        active?.let { a ->
            // Info and nudges are chips that fade; warn and urgent stay until answered.
            if (a.severity <= Severity.Nudge && nowMs - activeSince > 4_000) active = null
        }
        if (active == null) gate.next(nowMs, step.id, userSpeaking, resolved)?.let { iv ->
            active = iv
            activeSince = nowMs
            if (iv.spoken) say(iv.text)
        }
    }

    /** An intervention from the server stream (Nova/Astra tiers, camera checks). */
    fun receive(iv: Intervention) {
        resolved.remove(iv.checkId)
        gate.offer(iv)
    }

    /** intervention.resolved: the user fixed it; close without speaking. */
    fun resolve(checkId: String) {
        gate.cancel(checkId)
        resolved += checkId
        if (active?.checkId == checkId) { resolvedId = active?.id; active = null }
    }

    fun dismiss() { active = null }

    fun command(c: Command, nowMs: Long) {
        when (c) {
            Command.Next -> if (index < steps.lastIndex) goTo(index + 1, nowMs) else finish()
            Command.Back -> if (index > 0) goTo(index - 1, nowMs)
            Command.Repeat -> announce(nowMs)
            Command.Pause -> pause(PauseReason.User)
            Command.Resume -> resume(nowMs)
            Command.Quiet -> { quiet = !quiet; gate.quiet = quiet; line(if (quiet) "Okay, I'll only speak for new steps and urgent things." else "Okay, I'll guide you again.", nowMs) }
            Command.Help -> line("You can say next, back, repeat, pause, show me mom, quiet, or end.", nowMs)
            Command.End -> finish()
            Command.PlayMom, Command.ShowReference -> Unit // the screen opens mom's clip
        }
    }

    /** A free question. Offline, only amounts can be answered (from the graph); the rest needs the server. */
    fun question(heard: String, nowMs: Long) {
        if (!asksAmount(heard)) return
        val amounts = step.checks.filter { it.kind == "portion" && it.amount != null }
            .joinToString(", ") { "${ingredientName(it.ingredientId)} ${it.amount}" }
        line(if (amounts.isNotEmpty()) "Mom used $amounts here." else step.instruction, nowMs)
    }

    fun pause(reason: PauseReason) { if (paused == null) paused = reason }

    fun resume(nowMs: Long) {
        val was = paused ?: return
        paused = null
        lastTick = nowMs
        if (was != PauseReason.User) line("We were at step ${index + 1}, ${step.title ?: step.instruction}. Say next when ready.", nowMs)
        else line("Okay, carrying on.", nowMs)
    }

    /** The voice companion moved the step (it already said it out loud, so [announce] is usually false). */
    fun jumpTo(i: Int, nowMs: Long, announce: Boolean = true) {
        if (i in steps.indices && i != index) goTo(i, nowMs, announce)
    }

    private fun goTo(i: Int, nowMs: Long, announce: Boolean = true) {
        index = i
        stepElapsedMs = 0
        active = null
        if (announce) announce(nowMs) else gate.spoke(nowMs)
    }

    private fun finish() { finished = true; active = null; say("Well done! That's mom's recipe, made by you.") }

    private fun announce(nowMs: Long) {
        val heat = step.heat?.takeIf { it in setOf("low", "medium", "high") }?.let { " On $it flame." } ?: ""
        line("Step ${index + 1}. ${step.instruction}$heat", nowMs)
    }

    private fun line(text: String, nowMs: Long) { say(text); gate.spoke(nowMs) }

    private fun runChecks() {
        val s = step
        val max = s.maxS ?: s.expectedS?.times(1.4) ?: return
        val over = stepElapsedMs > max * 1000
        val timingId = s.checks.firstOrNull { it.kind == "timing" }?.id ?: "${s.id}_time"
        if (gate.observe(timingId, over) && offered.add(timingId)) {
            val sign = s.doneVisual.firstOrNull()?.let { " Stop when you see $it." } ?: ""
            gate.offer(Intervention("iv${seq++}", timingId, s.id, Severity.Nudge, "That's about mom's time.$sign Say next when it's done."))
        }
        // No flame sensing on device: a long overrun on high heat is the burn risk we can see.
        val heatId = s.checks.firstOrNull { it.kind == "heat" }?.id ?: "${s.id}_heat"
        if (s.heat == "high" && gate.observe(heatId, stepElapsedMs > max * 1500) && offered.add(heatId)) {
            gate.offer(Intervention("iv${seq++}", heatId, s.id, Severity.Warn,
                "It's been a while on high heat. Check the pan so nothing burns.", offerMomClip = recipe.video != null))
        }
    }

    private fun ingredientName(id: String?) = recipe.ingredients.firstOrNull { it.id == id }?.name?.lowercase() ?: ""
}
