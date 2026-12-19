package app.andaaz.vision

import android.util.Log
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertTrue
import org.junit.Test

class OnDeviceReplayTest {
    @Test fun onePlusReplay() {
        assertTrue(VisionAnalyzer.loadOpenCv())
        val assets = InstrumentationRegistry.getInstrumentation().context.assets
        Log.i("FillReplay", PhoneReplay.verify { assets.open(it).use { stream -> stream.readBytes() } })
    }
}
