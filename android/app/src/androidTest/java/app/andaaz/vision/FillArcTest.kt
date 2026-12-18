package app.andaaz.vision

import android.graphics.Bitmap
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Canvas
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.CanvasDrawScope
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.LayoutDirection
import app.andaaz.learner.drawFillArcs
import app.andaaz.live.Overlay
import org.junit.Assert.assertTrue
import org.junit.Test

class FillArcTest {
    @Test fun bothStrokesStayInsideTiltedOpening() {
        for (angle in listOf(-24.0, 0.0, 24.0)) {
            val rim = Ellipse(200.0, 240.0, 140.0, 70.0, angle)
            fun ring(h: Double) = FillLevel.surfaceAt(rim, h).normalised(400, 600)
            for (target in listOf(true, false)) {
                val overlay = Overlay("fill_line", 0f, 0f, 1f, 1f, rim = rim.normalised(400, 600),
                    targetOval = if (target) ring(0.4) else null, nowOval = if (target) null else ring(0.65))
                val bitmap = Bitmap.createBitmap(400, 600, Bitmap.Config.ARGB_8888)
                CanvasDrawScope().draw(Density(1f), LayoutDirection.Ltr, Canvas(bitmap.asImageBitmap()), Size(400f, 600f)) {
                    drawFillArcs(overlay, 4f, PathEffect.dashPathEffect(floatArrayOf(18f, 12f)))
                }
                val pixels = IntArray(400 * 600)
                bitmap.getPixels(pixels, 0, 400, 0, 0, 400, 600)
                bitmap.recycle()
                var painted = 0
                for (i in pixels.indices) if (pixels[i] ushr 24 > 128) {
                    painted++
                    val radius = RimFinder.radial(rim, i % 400 + 0.5, i / 400 + 0.5)
                    assertTrue("stroke outside opening at $i ($angle)", radius <= 1.02)
                }
                assertTrue("missing stroke at $angle", painted > 150)
            }
        }
    }
}
