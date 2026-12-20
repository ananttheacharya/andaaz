package app.andaaz.eval

import app.andaaz.data.Check
import app.andaaz.data.Ingredient
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.data.Step
import app.andaaz.live.Command
import app.andaaz.live.LiveCook
import app.andaaz.live.asksAmount
import app.andaaz.live.parseCommand
import app.andaaz.vision.Ellipse
import app.andaaz.vision.Lab
import app.andaaz.vision.PanColor
import app.andaaz.vision.RimFinder
import app.andaaz.vision.VisionEngine
import app.andaaz.vision.ciede2000
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.opencv.core.Mat
import org.opencv.core.Point
import org.opencv.core.RotatedRect
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.imgcodecs.Imgcodecs
import org.opencv.imgproc.Imgproc
import java.io.File

/**
 * Live mode on real cooking footage: frames from YouTube clips (eval/data/live/<scenario>/, made by
 * `uv run python -m andaaz_eval.live_prep`) go through the phone's own [VisionEngine] and [LiveCook],
 * with the scenario's timed voice lines through [parseCommand]. Everything the phone would say or show
 * is written to events.tsv beside the frames; `andaaz_eval.live_score` checks it against the scenario's eval/live/<scenario>.yaml.
 *
 * debug/ gets the rim the phone used on mom's frame and every 2 s, for a person to check.
 * Skips when no scenario has been prepared (the frames are not in git). The voice corpus test always runs.
 */
class LiveReplaySuite {
    private val repo = generateSequence(File(System.getProperty("user.dir")).absoluteFile) { it.parentFile }
        .firstOrNull { File(it, "eval/live").isDirectory }

    @Test fun replayPreparedScenarios() {
        val root = System.getenv("ANDAAZ_LIVE_DIR")?.let(::File) ?: repo?.let { File(it, "eval/data/live") }
        val scenarios = root?.listFiles { f -> File(f, "scenario.tsv").exists() }?.sortedBy { it.name }.orEmpty()
        assumeTrue("no prepared live scenarios (run andaaz_eval.live_prep)", scenarios.isNotEmpty())
        nu.pattern.OpenCV.loadLocally()
        for (dir in scenarios) {
            val n = replay(dir)
            println("live replay ${dir.name}: $n frames -> ${File(dir, "events.tsv")}")
            assertTrue("${dir.name}: no frames replayed", n > 0)
        }
    }

    /** eval/live/voice_commands.tsv: what the cook says -> the command, "question" (amount) or "none". Only "must" lines fail. */
    @Test fun voiceCommandCorpus() {
        val file = repo?.let { File(it, "eval/live/voice_commands.tsv") }
        assumeTrue("no voice corpus", file?.exists() == true)
        val rows = file!!.readLines().filter { it.isNotBlank() && !it.startsWith("#") }.map { it.split('\t') }
        val wrong = rows.mapNotNull { parts ->
            val (heard, want, tier) = Triple(parts[0], parts[1].trim().lowercase(), parts.getOrElse(2) { "must" }.trim())
            val got = parseCommand(heard)?.name?.lowercase() ?: if (asksAmount(heard)) "question" else "none"
            if (got != want) tier to "\"$heard\": got $got, want $want" else null
        }
        val must = wrong.filter { it.first == "must" }.map { it.second }
        println("voice corpus: ${rows.size} lines, ${must.size} must-fail, ${wrong.size - must.size} known gaps")
        wrong.forEach { (tier, msg) -> println("  [$tier] $msg") }
        assertEquals("voice commands misunderstood:\n" + must.joinToString("\n"), 0, must.size)
    }

    private class Scenario(val values: Map<String, String>, val voice: List<Pair<Long, String>>) {
        operator fun get(key: String) = values[key]
    }

    private fun load(dir: File): Scenario {
        val values = HashMap<String, String>()
        val voice = ArrayList<Pair<Long, String>>()
        File(dir, "scenario.tsv").readLines().filter { it.isNotBlank() }.forEach { line ->
            val parts = line.split('\t')
            if (parts[0] == "voice") voice += parts[1].toLong() to parts[2] else values[parts[0]] = parts.getOrElse(1) { "" }
        }
        return Scenario(values, voice.sortedBy { it.first })
    }

    /** Mom's "done" colour, measured the phone's way on her reference frame (rim, then surround-balanced Lab). */
    private fun momColour(frame: File, debug: File): Lab? {
        val bgr = Imgcodecs.imread(frame.path)
        val gray = Mat()
        try {
            Imgproc.cvtColor(bgr, gray, Imgproc.COLOR_BGR2GRAY)
            val rim = RimFinder().let { it.outermost(it.find(gray)) }?.ellipse
            saveDebug(bgr, rim, File(debug, "mom_ref.jpg"))
            return rim?.let { PanColor.measure(bgr, it) }
        } finally { bgr.release(); gray.release() }
    }

    /** The frame with the rim the phone used (green) and the colour area inside it (yellow), for a person to check. */
    private fun saveDebug(bgr: Mat, rim: Ellipse?, file: File) {
        val img = bgr.clone()
        rim?.let {
            val box = RotatedRect(Point(it.cx, it.cy), Size(it.a * 2, it.b * 2), it.angleDeg)
            Imgproc.ellipse(img, box, Scalar(0.0, 255.0, 0.0), 2)
            Imgproc.ellipse(img, RotatedRect(box.center, Size(it.a * 2 * PanColor.SHRINK, it.b * 2 * PanColor.SHRINK), it.angleDeg),
                Scalar(0.0, 255.0, 255.0), 1)
        }
        file.parentFile.mkdirs()
        Imgcodecs.imwrite(file.path, img)
        img.release()
    }

    private fun recipe(s: Scenario, momLab: Lab?): Recipe {
        val checks = buildList {
            when (s["check"]) {
                "doneness" -> if (momLab != null) add(Check("c_done", "doneness", "warn", null, null,
                    colorRefLab = listOf(momLab.l, momLab.a, momLab.b), deltaE = s["delta_e"]?.toDouble()))
                "portion" -> add(Check("c_fill", "portion", "warn", "i_main", s["amount"],
                    targetMl = s["target_ml"]?.toDouble(), rel = 0.15))
            }
            s["extra_amount"]?.let { add(Check("c_extra", "portion", "info", "i_extra", it, targetMl = 15.0)) }
        }
        val step = Step("s1", s["instruction"] ?: "Cook.", null, expectedS = s["expected_s"]?.toDouble(),
            maxS = s["max_s"]?.toDouble(), heat = s["heat"], doneVisual = listOfNotNull(s["done_visual"]), checks = checks)
        return Recipe("replay", s["id"] ?: "replay", null, 2, null,
            listOf(Ingredient("i_main", s["ingredient"] ?: "onion", null),
                Ingredient("i_extra", s["extra_ingredient"] ?: "oil", null, s["extra_amount"])),
            listOf(step, Step("s2", "Serve it hot.", null)), RecipeStatus.Ready, video = "mom.mp4")
    }

    private fun replay(dir: File): Int {
        val s = load(dir)
        val momLab = s["mom_ref_frame"]?.let { momColour(File(dir, it), File(dir, "debug")) }
        val out = StringBuilder("t_ms\tkind\tvalue\n")
        fun log(t: Long, kind: String, value: Any?) { out.append(t).append('\t').append(kind).append('\t').append(value ?: "").append('\n') }
        log(0, "mom_lab", momLab?.let { "%.1f,%.1f,%.1f".format(it.l, it.a, it.b) } ?: "none")

        var now = 0L
        val recipe = recipe(s, momLab)
        val cook = LiveCook(recipe) { line -> log(now, "say", line) }
        val engine = VisionEngine(recipe)
        val frames = File(dir, "frames").listFiles { f -> f.extension == "jpg" }.orEmpty()
            .map { it.nameWithoutExtension.toLong() to it }.sortedBy { it.first }
        val voice = ArrayDeque(s.voice)
        var lastStatus: String? = null
        var lastIndex = 0
        try {
            frames.firstOrNull()?.let { (t, _) -> now = t; cook.start(t) }
            for ((i, pair) in frames.withIndex()) {
                val (t, file) = pair
                now = t
                while (voice.isNotEmpty() && voice.first().first <= t) {
                    val heard = voice.removeFirst().second
                    log(t, "heard", heard)
                    val c = parseCommand(heard)
                    if (c != null) { log(t, "command", c.name); cook.command(c, t) } else cook.question(heard, t)
                }
                if (cook.finished) break
                val bgr = Imgcodecs.imread(file.path)
                val o = engine.process(bgr, t, cook.index)
                if (i % DEBUG_EVERY == 0) saveDebug(bgr, o.rim, File(dir, "debug/$t.jpg"))
                // Raw (unsmoothed) ΔE00 to mom's colour on this frame's rim, to see why "done" did or didn't come.
                val de = if (momLab != null && o.rim != null) PanColor.measure(bgr, o.rim!!)?.let { ciede2000(it, momLab) } else null
                bgr.release()
                o.interventions.forEach { log(t, "intervention", "${it.checkId}|${it.severity}|${it.text}"); cook.receive(it) }
                o.resolved.forEach { log(t, "resolved", it); cook.resolve(it) }
                cook.tick(t, userSpeaking = false)
                log(t, "frame", listOf(if (o.rim != null) 1 else 0, o.quality.issue?.name ?: "-", o.overlay?.match ?: "",
                    "%.3f".format(o.quality.motion), de?.let { "%.1f".format(it) } ?: "").joinToString(","))
                if (o.status != lastStatus) { log(t, "status", o.status); lastStatus = o.status }
                if (cook.index != lastIndex) { log(t, "step", cook.index); lastIndex = cook.index }
            }
        } finally { engine.release() }
        File(dir, "events.tsv").writeText(out.toString())
        return frames.size
    }

    private companion object {
        const val DEBUG_EVERY = 8 // one picture every 2 s at 4 fps
    }
}
