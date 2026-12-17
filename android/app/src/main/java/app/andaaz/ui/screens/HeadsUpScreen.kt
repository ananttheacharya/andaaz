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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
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
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.capture.Level
import app.andaaz.capture.rememberLevel
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.QuietButton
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

    Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center) {
            tips.indices.forEach { i ->
                Box(
                    Modifier.padding(6.dp).size(12.dp).clip(CircleShape)
                        .background(if (i == index) AndaazColors.Amber else AndaazColors.BeigeDeep),
                )
            }
        }
        Spacer(Modifier.weight(1f))
        AnimatedContent(targetState = index, label = "tip") { i ->
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Box(
                    Modifier.size(160.dp).clip(RoundedCornerShape(40.dp)).background(AndaazColors.Card),
                    contentAlignment = Alignment.Center,
                ) { Icon(tips[i].icon, null, tint = AndaazColors.Umber, modifier = Modifier.size(88.dp)) }
                Spacer(Modifier.height(28.dp))
                Text(stringResource(tips[i].title), style = MaterialTheme.typography.headlineMedium,
                    color = AndaazColors.Umber, textAlign = TextAlign.Center)
                Spacer(Modifier.height(12.dp))
                Text(stringResource(tips[i].body), style = MaterialTheme.typography.bodyLarge,
                    color = AndaazColors.Ink, textAlign = TextAlign.Center)
                if (i == 1) {
                    Spacer(Modifier.height(24.dp))
                    val level by rememberLevel()
                    LevelGuide(level)
                }
            }
        }
        Spacer(Modifier.weight(1f))
        val last = index == tips.lastIndex
        BigButton(
            text = stringResource(if (last) R.string.start_recording else R.string.next),
            onClick = { if (last) { speaker.stop(); onStart() } else index++ },
        )
        if (canSkip && !last) {
            Spacer(Modifier.height(12.dp))
            QuietButton(stringResource(R.string.skip_tips), onClick = { speaker.stop(); onStart() }, Modifier.fillMaxWidth())
        }
    }
}

/** A bubble-level line. Green when level and still; otherwise tilts with the phone. Never blocks. */
@Composable
fun LevelGuide(level: Level, modifier: Modifier = Modifier) {
    if (!level.available) return
    val color = if (level.ok) AndaazColors.Leaf else AndaazColors.AmberDeep
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Canvas(Modifier.size(width = 220.dp, height = 40.dp)) {
            rotate(degrees = -level.rollDeg.coerceIn(-30f, 30f)) {
                drawLine(color, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), strokeWidth = 14f,
                    cap = androidx.compose.ui.graphics.StrokeCap.Round)
            }
        }
        Text(stringResource(if (level.ok) R.string.level_ok else R.string.level_tilted),
            style = MaterialTheme.typography.titleMedium, color = color)
    }
}
