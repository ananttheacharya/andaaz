package app.andaaz.vision

import org.junit.Assert.assertNull
import org.junit.Test
import org.opencv.core.Mat
import org.opencv.core.MatOfByte
import org.opencv.imgcodecs.Imgcodecs

class ReplayTest {
    @Test fun exposureChangesOnEmptySteelDoNotStartATrack() {
        nu.pattern.OpenCV.loadLocally()
        val bytes = MatOfByte(*javaClass.getResourceAsStream("/fill/shot09.jpg")!!.use { it.readBytes() })
        val frame = Imgcodecs.imdecode(bytes, Imgcodecs.IMREAD_COLOR)
        val adjusted = Mat()
        val engine = VisionEngine(PhoneReplay.recipe())
        try {
            val gains = listOf(1.15, 1.08, 1.0, 1.0, 1.0, 0.8, 0.8, 0.8, 1.0, 1.0)
            gains.forEachIndexed { i, gain ->
                frame.convertTo(adjusted, -1, gain)
                val out = engine.process(adjusted, 200_000L + i * 250L, 0)
                assertNull("exposure frame $i", out.overlay?.nowOval)
            }
        } finally { engine.release(); bytes.release(); frame.release(); adjusted.release() }
    }

    @Test fun onePlusReplay() {
        nu.pattern.OpenCV.loadLocally()
        println(PhoneReplay.verify { javaClass.getResourceAsStream("/$it")!!.use { stream -> stream.readBytes() } })
    }
}
