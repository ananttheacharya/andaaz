package app.andaaz.vision

import org.junit.Test

class ReplayTest {
    @Test fun onePlusReplay() {
        nu.pattern.OpenCV.loadLocally()
        println(PhoneReplay.verify { javaClass.getResourceAsStream("/$it")!!.use { stream -> stream.readBytes() } })
    }
}
