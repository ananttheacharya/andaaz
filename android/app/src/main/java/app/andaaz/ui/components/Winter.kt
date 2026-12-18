package app.andaaz.ui.components

import android.provider.Settings
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import app.andaaz.ui.theme.AndaazColors

/** Winter theme pieces: rising steam, the chai-cup step timer and the faint rajai (quilt-stitch) background. */

@Composable
private fun reducedMotion(): Boolean {
    val ctx = LocalContext.current
    return remember { Settings.Global.getFloat(ctx.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }
}

/** Three steam curls drifting up; still (half visible) when the phone has animations off. */
@Composable
fun Steam(modifier: Modifier, strength: Float = 1f) {
    val still = reducedMotion()
    val t by rememberInfiniteTransition(label = "steam").animateFloat(
        0f, 1f, infiniteRepeatable(tween(3200, easing = LinearEasing), RepeatMode.Restart), label = "t",
    )
    Canvas(modifier) {
        val w = size.width; val h = size.height
        val stroke = Stroke(width = w * 0.035f, cap = StrokeCap.Round)
        for (i in 0 until 3) {
            val p = if (still) 0.5f else (t + i / 3f) % 1f
            val alpha = (if (still) 0.5f else 1f - kotlin.math.abs(p - 0.5f) * 2f) * 0.6f * strength
            val x = w * (0.3f + 0.2f * i); val lift = h * 0.25f * (p - 0.5f)
            val curl = Path().apply {
                moveTo(x, h - lift)
                cubicTo(x - w * 0.08f, h * 0.7f - lift, x + w * 0.08f, h * 0.45f - lift, x, h * 0.25f - lift)
                cubicTo(x - w * 0.06f, h * 0.12f - lift, x + w * 0.04f, h * 0.05f - lift, x, -lift)
            }
            drawPath(curl, AndaazColors.Fog.copy(alpha = alpha.coerceIn(0f, 1f)), style = stroke)
        }
    }
}

/** Step timer as a chai cup that fills over mom's time; past it the chai turns ember and steams harder. */
@Composable
fun ChaiCup(frac: Float, modifier: Modifier) {
    Box(modifier) {
        Steam(Modifier.matchParentSize(), strength = if (frac > 1f) 1.6f else 0.8f)
        Canvas(Modifier.matchParentSize()) {
            val w = size.width; val h = size.height
            val cup = Path().apply {
                moveTo(w * 0.12f, h * 0.38f); lineTo(w * 0.78f, h * 0.38f)
                lineTo(w * 0.72f, h * 0.92f); quadraticTo(w * 0.71f, h * 0.98f, w * 0.64f, h * 0.98f)
                lineTo(w * 0.26f, h * 0.98f); quadraticTo(w * 0.19f, h * 0.98f, w * 0.18f, h * 0.92f); close()
            }
            drawPath(cup, AndaazColors.Surf)
            val top = h * 0.98f - (h * 0.6f) * frac.coerceIn(0f, 1f)
            clipPath(cup) { drawRect(if (frac > 1f) AndaazColors.Rec else AndaazColors.Chai, Offset(0f, top)) }
            val line = Stroke(width = 2.4.dp.toPx())
            drawPath(cup, AndaazColors.Text, style = line)
            drawPath(Path().apply { moveTo(w * 0.78f, h * 0.48f); cubicTo(w, h * 0.48f, w, h * 0.78f, w * 0.75f, h * 0.78f) }, AndaazColors.Text, style = line)
        }
    }
}

/** Faint quilt-stitch diamonds behind a screen. */
fun Modifier.rajai(): Modifier = drawBehind {
    val cell = 48.dp.toPx(); val half = cell / 2
    val stitch = Stroke(width = 1.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(3.dp.toPx(), 4.dp.toPx())))
    var y = 0f
    while (y < size.height) {
        var x = 0f
        while (x < size.width) {
            drawPath(Path().apply { moveTo(x + half, y + 4); lineTo(x + cell - 4, y + half); lineTo(x + half, y + cell - 4); lineTo(x + 4, y + half); close() },
                AndaazColors.Stitch, style = stitch)
            x += cell
        }
        y += cell
    }
}
