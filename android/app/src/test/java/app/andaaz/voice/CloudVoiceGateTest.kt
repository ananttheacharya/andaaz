package app.andaaz.voice

import org.junit.After
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** After a run of failed cloud-voice sessions, live mode uses the phone's own voice for a while. */
class CloudVoiceGateTest {
    @After
    fun reset() = CloudVoiceGate.reset()

    @Test
    fun threeFailuresInARowSwitchToOnDeviceForTenMinutes() {
        val t = 1_000_000L
        CloudVoiceGate.failure(t); CloudVoiceGate.failure(t)
        assertTrue("two failures still try the cloud", CloudVoiceGate.allowed(t))
        CloudVoiceGate.failure(t)
        assertFalse("third failure: on-device voice", CloudVoiceGate.allowed(t + 1))
        assertFalse(CloudVoiceGate.allowed(t + CloudVoiceGate.COOL_OFF_MS - 1))
        assertTrue("tries the cloud again after the cool-off", CloudVoiceGate.allowed(t + CloudVoiceGate.COOL_OFF_MS))
    }

    @Test
    fun speechInBetweenResetsTheCount() {
        val t = 5_000L
        CloudVoiceGate.failure(t); CloudVoiceGate.failure(t)
        CloudVoiceGate.success()
        CloudVoiceGate.failure(t); CloudVoiceGate.failure(t)
        assertTrue("not three in a row", CloudVoiceGate.allowed(t))
    }
}
