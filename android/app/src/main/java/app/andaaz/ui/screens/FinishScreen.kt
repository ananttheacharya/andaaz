package app.andaaz.ui.screens

import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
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
import androidx.compose.material.icons.filled.CheckCircle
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
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import app.andaaz.R
import app.andaaz.capture.CameraController
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.ChoiceRow
import app.andaaz.ui.components.HoldToTalk
import app.andaaz.ui.components.QuietButton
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
    Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Spacer(Modifier.weight(1f))
        Text(prompt, style = MaterialTheme.typography.displaySmall, color = AndaazColors.Umber, textAlign = TextAlign.Center)
        Spacer(Modifier.height(40.dp))
        HoldToTalk(voice, onResult = { heard -> if (!heard.isNullOrBlank()) onAnswer(heard) })
        if (choices.isNotEmpty()) {
            Spacer(Modifier.height(32.dp))
            ChoiceRow(choices, onPick = { onAnswer(choices[it]) })
        }
        Spacer(Modifier.weight(1f))
        QuietButton(stringResource(R.string.skip), onClick = onSkip, Modifier.fillMaxWidth())
    }
}

@Composable
private fun FinalPhoto(prompt: String, onTaken: (File) -> Unit, onSkip: () -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val camera = remember { CameraController(context) }
    var busy by remember { mutableStateOf(false) }
    DisposableEffect(Unit) { onDispose { camera.release() } }

    Column(Modifier.fillMaxSize().padding(20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(prompt, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Umber, textAlign = TextAlign.Center)
        Spacer(Modifier.height(16.dp))
        AndroidView(
            factory = { ctx -> PreviewView(ctx).also { camera.bindPhoto(owner, it) } },
            modifier = Modifier.fillMaxWidth().aspectRatio(3f / 4f).clip(RoundedCornerShape(28.dp)),
        )
        Spacer(Modifier.weight(1f))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
            QuietButton(stringResource(R.string.skip), onClick = onSkip, Modifier.weight(1f))
            BigButton(
                text = stringResource(R.string.take_photo), icon = Icons.Filled.CameraAlt, enabled = !busy,
                modifier = Modifier.weight(2f),
                onClick = {
                    busy = true
                    val file = File(context.filesDir, "final_${System.currentTimeMillis()}.jpg")
                    camera.takePhoto(file) { saved -> busy = false; if (saved != null) onTaken(saved) }
                },
            )
        }
    }
}

@Composable
private fun Saved(onDone: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Spacer(Modifier.weight(1f))
        Box(Modifier.size(140.dp).clip(CircleShape).background(AndaazColors.Card), contentAlignment = Alignment.Center) {
            Icon(Icons.Filled.CheckCircle, null, tint = AndaazColors.Leaf, modifier = Modifier.size(96.dp))
        }
        Spacer(Modifier.height(24.dp))
        Text(stringResource(R.string.saved), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Umber)
        Spacer(Modifier.height(12.dp))
        Text(stringResource(R.string.saved_body), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Ink, textAlign = TextAlign.Center)
        Spacer(Modifier.weight(1f))
        BigButton(stringResource(R.string.done), onClick = onDone)
    }
}
