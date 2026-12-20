package app.andaaz.ui.screens

import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.RecordVoiceOver
import androidx.compose.material.icons.filled.StayCurrentPortrait
import androidx.compose.material.icons.filled.Straighten
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.capture.Level
import app.andaaz.capture.rememberLevel
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.TextAction
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker

private data class Tip(val title: Int, val body: Int, val icon: androidx.compose.ui.graphics.vector.ImageVector)

private val tips = listOf(
    Tip(R.string.tip1_title, R.string.tip1_body, Icons.Filled.StayCurrentPortrait),
    Tip(R.string.tip2_title, R.string.tip2_body, Icons.Filled.Straighten),
    Tip(R.string.tip3_title, R.string.tip3_body, Icons.Filled.RecordVoiceOver),
)

/** Three spoken tips before every recording. Skippable after three recordings; Start never blocked. */
@Composable
fun HeadsUpScreen(speaker: Speaker, canSkip: Boolean, onStart: () -> Unit) {
    var index by remember { mutableIntStateOf(0) }
    val tip = tips[index]
    val title = stringResource(tip.title)
    val body = stringResource(tip.body)
    LaunchedEffect(index) { speaker.speak("$title. $body") }

    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp, vertical = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            tips.indices.forEach { i ->
                Box(Modifier.weight(1f).height(4.dp).clip(CircleShape).background(if (i <= index) AndaazColors.Pri else AndaazColors.Line))
            }
        }
        Spacer(Modifier.weight(1f))
        AnimatedContent(targetState = index, label = "tip") { i ->
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                if (i == 1) {
                    val level by rememberLevel()
                    LevelGuide(level)
                } else {
                    Box(Modifier.size(150.dp).clip(CircleShape).background(AndaazColors.Surf), contentAlignment = Alignment.Center) {
                        Icon(tips[i].icon, null, tint = AndaazColors.Pri, modifier = Modifier.size(72.dp))
                    }
                }
                Spacer(Modifier.height(32.dp))
                Text(stringResource(tips[i].title), style = MaterialTheme.typography.headlineMedium,
                    color = AndaazColors.Text, textAlign = TextAlign.Center)
                Spacer(Modifier.height(10.dp))
                Text(stringResource(tips[i].body), style = MaterialTheme.typography.bodyLarge,
                    color = AndaazColors.Sub, textAlign = TextAlign.Center)
            }
        }
        Spacer(Modifier.weight(1f))
        val last = index == tips.lastIndex
        BigButton(
            text = stringResource(if (last) R.string.start_recording else R.string.next),
            onClick = { if (last) { speaker.stop(); onStart() } else index++ },
        )
        if (canSkip && !last) {
            Spacer(Modifier.height(6.dp))
            TextAction(stringResource(R.string.skip_tips), onClick = { speaker.stop(); onStart() })
        }
    }
}

/**
 * A round spirit level: a fixed horizon, a line that tilts with the phone, a dot that turns green
 * when level and still. A guide only: it never blocks anything.
 */
@Composable
fun LevelGuide(level: Level, modifier: Modifier = Modifier) {
    if (!level.available) return
    val color = if (level.ok) AndaazColors.Ok else AndaazColors.Accent
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Canvas(Modifier.size(210.dp)) {
            val r = size.minDimension / 2
            drawCircle(AndaazColors.Surf)
            drawCircle(AndaazColors.Line, style = Stroke(width = 3.dp.toPx()))
            val y = center.y
            drawLine(AndaazColors.Idle, Offset(0f, y), Offset(r * 0.28f, y), strokeWidth = 3.dp.toPx())
            drawLine(AndaazColors.Idle, Offset(size.width - r * 0.28f, y), Offset(size.width, y), strokeWidth = 3.dp.toPx())
            rotate(degrees = -level.rollDeg.coerceIn(-30f, 30f)) {
                drawLine(color, Offset(r * 0.36f, y), Offset(size.width - r * 0.36f, y), strokeWidth = 5.dp.toPx(), cap = StrokeCap.Round)
            }
            drawCircle(color, radius = 9.dp.toPx())
        }
        Spacer(Modifier.height(10.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(10.dp).clip(CircleShape).background(color))
            Spacer(Modifier.width(8.dp))
            Text(stringResource(if (level.ok) R.string.level_ok else R.string.level_tilted),
                style = MaterialTheme.typography.titleMedium, color = color)
        }
    }
}
