package app.andaaz.vision

/** Where the pan's colour is on the way to mom's "done" colour. */
enum class DoneState { Starting, Cooking, Close, Done, PastDone, Uninformative }

data class DonenessReading(val state: DoneState, val progress: Double, val deltaE: Double, val lab: Lab)

/**
 * Doneness by colour (docs/perception-spec.md, Doneness): progress = 1 − ΔE00(now, mom) / ΔE00(start, mom),
 * smoothed over about 5 samples, "done" when within the check's ΔE00 tolerance with progress ≥ 0.85 for
 * 2 samples in a row. Time comes first (docs/learner-ux.md principle 3): "done" is never called before
 * [minTimeFrac] of mom's time. Going on past her colour in the same direction (darker halwa, browner
 * onions) is [DoneState.PastDone]. When the start colour is already within tolerance of mom's, colour
 * can't tell anything here and the tracker says [DoneState.Uninformative].
 */
class DonenessTracker(
    private val momDone: Lab,
    private val tolDeltaE: Double = 8.0,
    private val expectedS: Double? = null,
    private val minTimeFrac: Double = 0.4,
    private val startSamples: Int = 3,
) {
    private val first = ArrayList<Lab>()
    private var start: Lab? = null
    private var smooth: Lab? = null
    private var progress = 0.0
    private var doneStreak = 0
    private var reachedDone = false
    private val alpha = 2.0 / (5 + 1) // EMA over 5 samples

    fun update(lab: Lab, elapsedS: Double): DonenessReading {
        val s = smooth?.let { Lab(it.l + alpha * (lab.l - it.l), it.a + alpha * (lab.a - it.a), it.b + alpha * (lab.b - it.b)) } ?: lab
        smooth = s
        val dE = ciede2000(s, momDone)
        val st = start ?: run {
            first += lab
            if (first.size < startSamples) return DonenessReading(DoneState.Starting, 0.0, dE, s)
            Lab(first.map { it.l }.sorted()[first.size / 2], first.map { it.a }.sorted()[first.size / 2], first.map { it.b }.sorted()[first.size / 2])
                .also { start = it }
        }
        val total = ciede2000(st, momDone)
        if (total < tolDeltaE) return DonenessReading(DoneState.Uninformative, 1.0, dE, s)

        val raw = (1 - dE / total).coerceIn(0.0, 1.0)
        progress += alpha * (raw - progress)

        // Overshoot: projected along start -> mom's done in L*a*b*, the pan has gone well past her colour.
        val dir = momDone - st
        val along = (s - st).dot(dir) / dir.dot(dir)
        if (along > 1.3 && dE > 1.5 * tolDeltaE) return DonenessReading(DoneState.PastDone, progress, dE, s)

        val timeOk = expectedS == null || elapsedS >= minTimeFrac * expectedS
        doneStreak = if (dE <= tolDeltaE && progress >= 0.85 && timeOk) doneStreak + 1 else 0
        if (doneStreak >= 2) reachedDone = true
        val state = when {
            doneStreak >= 2 -> DoneState.Done
            reachedDone && dE <= tolDeltaE * 1.5 -> DoneState.Done
            progress >= 0.6 -> DoneState.Close
            else -> DoneState.Cooking
        }
        return DonenessReading(state, progress, dE, s)
    }
}
