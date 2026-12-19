package app.andaaz.vision

import app.andaaz.data.Check
import app.andaaz.data.Ingredient
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.data.Step
import org.junit.Assert.*
import org.opencv.core.MatOfByte
import org.opencv.imgcodecs.Imgcodecs
import java.util.Locale

/** Cropped OnePlus frames, including the old UI. Compare with hand-read boundary positions, never its chip. */
object PhoneReplay {
    fun recipe(): Recipe {
        val step = Step("milk", "Add milk", null, checks = listOf(
            Check("milk", "portion", "warn", "milk", "63 ml", targetMl = 63.2, rel = 0.4)))
        return Recipe("r", "Tea", null, 1, null, listOf(Ingredient("milk", "Milk", null)), listOf(step), RecipeStatus.Ready)
    }

    fun verify(read: (String) -> ByteArray): String {
        val recipe = recipe()
        val timings = mutableListOf<Long>()
        fun replay(names: List<String>): List<VisionEngine.Output> {
            val engine = VisionEngine(recipe)
            try {
                return names.mapIndexed { i, name ->
                    val bytes = MatOfByte(*read("fill/$name.jpg"))
                    val frame = try { Imgcodecs.imdecode(bytes, Imgcodecs.IMREAD_COLOR) } finally { bytes.release() }
                    try {
                        assertFalse(name, frame.empty())
                        val start = System.nanoTime()
                        engine.process(frame, 1_000_000L + i * 250L, 0).also { timings += (System.nanoTime() - start) / 1_000_000 }
                    } finally { frame.release() }
                }
            } finally { engine.release() }
        }
        fun top(out: VisionEngine.Output): Double {
            val arc = requireNotNull(out.overlay?.nowOval) { "Missing waterline: $out" }
            return arc.cy * 336 - arc.ry * 400
        }
        fun empty(out: VisionEngine.Output) {
            val overlay = requireNotNull(out.overlay)
            assertNotNull(overlay.targetOval)
            assertNull(overlay.fillNowFrac)
            assertNull(overlay.nowOval)
            assertFalse(overlay.fillOk)
            assertTrue(out.interventions.isEmpty())
        }
        for (name in listOf("shot06", "shot09")) replay(List(6) { name }).forEach(::empty)
        // The white ring in shot04 is on the lip at y~92. The actual blue edge is around y=141.
        for ((name, y) in mapOf("shot01" to 139, "shot02" to 105, "shot04" to 141,
            "shot05" to 162, "shot07" to 143, "shot08" to 121)) {
            val out = replay(List(6) { name }).last()
            assertEquals(name, y.toDouble(), top(out), 17.0)
        }
        // A single static clear frame has no empty reference. Don't invent a measurement from a floor ring.
        replay(List(6) { "settled" }).forEach(::empty)
        val clip = replay((0..105).map { "pour%03d".format(Locale.ROOT, it) })
        clip.take(10).forEach(::empty)
        assertEquals(130.0, top(clip[19]), 13.0)
        assertTrue(clip[25].overlay!!.fillNowFrac!! > clip[19].overlay!!.fillNowFrac!!)
        for (i in 32..72) assertEquals("first plateau $i", 103.0, top(clip[i]), 9.0)
        for (i in 73..88) assertNotNull("second pour $i", clip[i].overlay?.nowOval)
        for (i in 90..105) assertEquals("second plateau $i", 80.0, top(clip[i]), 9.0)
        assertTrue(clip.last().overlay!!.fillNowFrac!! > clip[40].overlay!!.fillNowFrac!!)
        assertTrue(clip.flatMap { it.interventions }.any { it.checkId == "milk_less" })
        assertFalse(clip.last().overlay!!.fillOk)
        timings.sort()
        return "${timings.size} frames, median ${timings[timings.size/2]} ms, p95 ${timings[timings.size*95/100]} ms, max ${timings.last()} ms"
    }
}
