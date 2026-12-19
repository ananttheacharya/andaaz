package app.andaaz.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LiveTest {
    private fun iv(id: String, sev: Severity, check: String = id, step: String = "s1") =
        Intervention(id = id, checkId = check, stepId = step, severity = sev, text = id)

    @Test fun commands() {
        assertEquals(Command.Next, parseCommand("Next"))
        assertEquals(Command.Next, parseCommand("haan, aage chalo"))
        assertEquals(Command.PlayMom, parseCommand("show me mom"))
        assertEquals(Command.PlayMom, parseCommand("mummy ka video dikhao"))
        assertNull(parseCommand("Mom ne kitna daala tha?"))
        assertTrue(asksAmount("Mom ne kitna daala tha?"))
        assertEquals(Command.Repeat, parseCommand("phir se bolo"))
        assertEquals(Command.Quiet, parseCommand("chup"))
        assertNull(parseCommand("can I use jaggery"))
        assertNull(parseCommand("nextdoor")) // whole words only
    }

    @Test fun hysteresisNeedsTwoFailuresInARow() {
        val g = InterventionGate()
        assertFalse(g.observe("c", true))
        assertTrue(g.observe("c", true))
        assertFalse(g.observe("c", false))
        assertFalse(g.observe("c", true))
    }

    @Test fun fillConfirmationRespectsQuietModeAndResolution() {
        val gate = InterventionGate()
        val match = iv("milk_ok", Severity.Info).copy(speakInfo = true)
        gate.quiet = true
        gate.offer(match)
        assertNull(gate.next(0L, "s1", false))
        gate.quiet = false
        gate.offer(match)
        assertNull(gate.next(1000L, "s1", true))
        gate.cancel(match.checkId)
        assertNull(gate.next(2000L, "s1", false))
        gate.offer(match)
        assertTrue(gate.next(3000L, "s1", false)!!.spoken)
    }

    @Test fun spacingCooldownAndPerStepCap() {
        val g = InterventionGate()
        g.offer(iv("a", Severity.Nudge)); assertEquals("a", g.next(0, "s1", false)?.id)
        g.offer(iv("b", Severity.Nudge)); assertNull(g.next(3_000, "s1", false))       // < 6 s since a
        assertEquals("b", g.next(6_000, "s1", false)?.id)
        g.offer(iv("a2", Severity.Nudge, check = "a")); assertNull(g.next(12_000, "s1", false)) // a's 20 s cooldown: dropped
        assertNull(g.next(30_000, "s1", false))
        g.offer(iv("c", Severity.Warn)); assertEquals("c", g.next(40_000, "s1", false)?.id)
        g.offer(iv("d", Severity.Warn)); assertNull(g.next(60_000, "s1", false))       // 3 per step already
    }

    @Test fun urgentSkipsEverythingAndStaleOnesDrop() {
        val g = InterventionGate()
        g.quiet = true
        g.offer(iv("n", Severity.Nudge)); g.offer(iv("u", Severity.Urgent))
        assertEquals("u", g.next(0, "s1", userSpeaking = true)?.id)
        assertNull(g.next(10_000, "s1", false))                                         // quiet drops the nudge
        g.quiet = false
        g.offer(iv("old", Severity.Warn, step = "s1"))
        assertNull(g.next(20_000, "s2", false))                                         // step moved on
        g.offer(iv("fixed", Severity.Warn, step = "s2"))
        assertNull(g.next(30_000, "s2", false, resolved = setOf("fixed")))
    }

    @Test fun noTalkingOverTheUser() {
        val g = InterventionGate()
        g.offer(iv("a", Severity.Warn))
        assertNull(g.next(0, "s1", userSpeaking = true))
        assertEquals("a", g.next(1_000, "s1", userSpeaking = false)?.id)
    }
}

class LiveCookTest {
    private fun recipe() = app.andaaz.data.Recipe(
        id = "r", title = "Chai", titleNative = null, servings = 2, finalPhoto = null,
        ingredients = listOf(app.andaaz.data.Ingredient("water", "Water", "ek cup paani", "240 ml")),
        steps = listOf(
            app.andaaz.data.Step("s1", "Add 240 ml water.", null, maxS = 10.0, heat = "high",
                checks = listOf(app.andaaz.data.Check("s1_portion", "portion", "nudge", "water", "240 ml"))),
            app.andaaz.data.Step("s2", "Serve.", null),
        ),
        status = app.andaaz.data.RecipeStatus.Ready,
    )

    @Test fun timingNudgeThenHeatWarnThenFinish() {
        val said = mutableListOf<String>()
        val live = LiveCook(recipe()) { said += it }
        live.start(0)
        assertTrue(said.last().startsWith("Step 1. Add 240 ml water. On high flame."))
        for (t in 1..12) live.tick(t * 1_000L, userSpeaking = false)
        assertEquals(Severity.Nudge, live.active?.severity)   // over mom's 10 s, two readings in a row
        for (t in 13..30) live.tick(t * 1_000L, userSpeaking = false)
        assertEquals(Severity.Warn, live.active?.severity)    // 1.5x on high heat
        live.question("kitna paani?", 31_000)
        assertEquals("Mom used water 240 ml here.", said.last())
        live.command(Command.Next, 32_000)
        assertEquals("s2", live.step.id)
        assertNull(live.active)
        live.command(Command.Next, 33_000)
        assertTrue(live.finished)
    }

    @Test fun pausesKeepTimeStill() {
        val live = LiveCook(recipe()) {}
        live.start(0)
        live.pause(PauseReason.Background)
        live.tick(60_000, false)
        assertEquals(0L, live.stepElapsedMs)
        live.resume(60_000)
        live.tick(61_000, false)
        assertEquals(1_000L, live.stepElapsedMs)
    }
}
