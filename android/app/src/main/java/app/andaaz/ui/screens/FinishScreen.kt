package app.andaaz.ui.screens

import app.andaaz.ui.components.Steam
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import app.andaaz.R
import app.andaaz.capture.CameraController
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.ChoiceGrid
import app.andaaz.ui.components.HoldToTalk
import app.andaaz.ui.components.TextAction
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import app.andaaz.voice.VoiceInput
import java.io.File

private enum class FinishStep { Dish, Servings, Photo, Saved }

/**
 * After recording: dish name and servings by voice (both optional, worked out from the video if
 * skipped), then one photo of the finished dish, then "Saved".
 */
@Composable
fun FinishScreen(
    speaker: Speaker,
    voice: VoiceInput,
    onDish: (String?) -> Unit,
    onServings: (String?) -> Unit,
    onPhoto: (File?) -> Unit,
    onDone: () -> Unit,
) {
    var step by remember { mutableStateOf(FinishStep.Dish) }
    val prompt = when (step) {
        FinishStep.Dish -> stringResource(R.string.ask_dish)
        FinishStep.Servings -> stringResource(R.string.ask_servings)
        FinishStep.Photo -> stringResource(R.string.ask_photo)
        FinishStep.Saved -> stringResource(R.string.saved_body)
    }
    LaunchedEffect(step) { speaker.speak(prompt) }

    when (step) {
        FinishStep.Dish -> AskByVoice(prompt, voice,
            onAnswer = { onDish(it); step = FinishStep.Servings },
            onSkip = { onDish(null); step = FinishStep.Servings })
        FinishStep.Servings -> AskByVoice(prompt, voice,
            choices = listOf(
                stringResource(R.string.servings_1_2), stringResource(R.string.servings_3_4),
                stringResource(R.string.servings_5_6), stringResource(R.string.servings_more),
            ),
            onAnswer = { onServings(it); step = FinishStep.Photo },
            onSkip = { onServings(null); step = FinishStep.Photo })
        FinishStep.Photo -> FinalPhoto(prompt,
            onTaken = { onPhoto(it); step = FinishStep.Saved },
            onSkip = { onPhoto(null); step = FinishStep.Saved })
        FinishStep.Saved -> Saved(onDone)
    }
}

@Composable
private fun AskByVoice(
    prompt: String,
    voice: VoiceInput,
    onAnswer: (String) -> Unit,
    onSkip: () -> Unit,
    choices: List<String> = emptyList(),
) {
    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp, vertical = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Spacer(Modifier.weight(1f))
        Text(prompt, style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text, textAlign = TextAlign.Center)
        Spacer(Modifier.height(36.dp))
        HoldToTalk(voice, onResult = { heard -> if (!heard.isNullOrBlank()) onAnswer(heard) })
        if (choices.isNotEmpty()) {
            Spacer(Modifier.height(28.dp))
            ChoiceGrid(choices, onPick = { onAnswer(choices[it]) })
        }
        Spacer(Modifier.weight(1f))
        TextAction(stringResource(R.string.skip), onClick = onSkip)
    }
}

@Composable
private fun FinalPhoto(prompt: String, onTaken: (File) -> Unit, onSkip: () -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val camera = remember { CameraController(context) }
    var busy by remember { mutableStateOf(false) }
    DisposableEffect(Unit) { onDispose { camera.release() } }

    Column(Modifier.fillMaxSize().padding(horizontal = 20.dp, vertical = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(prompt, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text, textAlign = TextAlign.Center)
        Spacer(Modifier.height(18.dp))
        AndroidView(
            factory = { ctx -> PreviewView(ctx).also { camera.bindPhoto(owner, it) } },
            modifier = Modifier.fillMaxWidth().weight(1f, fill = false).aspectRatio(3f / 4f).clip(RoundedCornerShape(24.dp)).background(AndaazColors.Cam),
        )
        Spacer(Modifier.height(20.dp))
        BigButton(
            text = stringResource(R.string.take_photo), icon = Icons.Filled.CameraAlt, enabled = !busy,
            onClick = {
                busy = true
                val file = File(context.filesDir, "final_${System.currentTimeMillis()}.jpg")
                camera.takePhoto(file) { saved -> busy = false; if (saved != null) onTaken(saved) }
            },
        )
        Spacer(Modifier.height(4.dp))
        TextAction(stringResource(R.string.skip), onClick = onSkip)
    }
}

@Composable
private fun Saved(onDone: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp, vertical = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Spacer(Modifier.weight(1f))
        Steam(Modifier.size(100.dp, 64.dp))
        Box(Modifier.size(120.dp).clip(CircleShape).background(AndaazColors.Chip), contentAlignment = Alignment.Center) {
            Icon(Icons.Filled.Check, null, tint = AndaazColors.OnChip, modifier = Modifier.size(64.dp))
        }
        Spacer(Modifier.height(28.dp))
        Text(stringResource(R.string.saved), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
        Spacer(Modifier.height(10.dp))
        Text(stringResource(R.string.saved_body), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub, textAlign = TextAlign.Center)
        Spacer(Modifier.weight(1f))
        BigButton(stringResource(R.string.done), onClick = onDone)
    }
}
