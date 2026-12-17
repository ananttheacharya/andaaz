package app.andaaz.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.media3.common.MediaItem
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.runtime.DisposableEffect
import app.andaaz.R
import app.andaaz.data.FollowUpQuestion
import app.andaaz.ui.components.ChoiceGrid
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.HoldToTalk
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import app.andaaz.voice.VoiceInput

/**
 * One question per screen: a large still of the moment, the question spoken in her language,
 * a hold-to-talk button, and sometimes 2–4 choices to tap. Tapping the picture plays the ±4 s clip.
 */
@Composable
fun FollowUpScreen(
    questions: List<FollowUpQuestion>,
    speaker: Speaker,
    voice: VoiceInput,
    onAnswer: (questionId: String, transcript: String?, optionId: String?) -> Unit,
    onFinished: () -> Unit,
) {
    var index by remember { mutableIntStateOf(0) }
    var playing by remember { mutableStateOf<String?>(null) }
    if (questions.isEmpty() || index > questions.lastIndex) {
        LaunchedEffect(Unit) { onFinished() }
        return
    }
    val q = questions[index]
    val spoken = q.questionNative ?: q.question
    LaunchedEffect(q.id) { speaker.speak(spoken) }
    fun next() { index++ }

    Column(Modifier.fillMaxSize().padding(horizontal = 20.dp, vertical = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(R.string.question_counter, index + 1, questions.size),
            style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
        Spacer(Modifier.height(12.dp))
        FramePicture(
            model = q.frame,
            modifier = Modifier.fillMaxWidth().aspectRatio(4f / 3f),
            corner = 24.dp,
            onClick = q.clip?.let { clip -> { playing = clip } },
        )
        Spacer(Modifier.height(20.dp))
        Text(spoken, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text, textAlign = TextAlign.Center)
        if (q.questionNative != null) {
            Spacer(Modifier.height(6.dp))
            Text(q.question, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, textAlign = TextAlign.Center)
        }
        Spacer(Modifier.weight(1f))
        if (q.options.isNotEmpty()) {
            ChoiceGrid(q.options.map { it.label }, pictures = q.options.map { it.picture },
                onPick = { i -> onAnswer(q.id, null, q.options[i].id); next() })
            Spacer(Modifier.height(20.dp))
        }
        HoldToTalk(voice, label = stringResource(R.string.hold_and_answer),
            onResult = { heard -> if (!heard.isNullOrBlank()) { onAnswer(q.id, heard, null); next() } })
        Spacer(Modifier.height(12.dp))
    }

    playing?.let { url -> ClipDialog(url, onClose = { playing = null }) }
}

@Composable
private fun ClipDialog(url: String, onClose: () -> Unit) {
    val context = LocalContext.current
    val player = remember {
        ExoPlayer.Builder(context).build().apply {
            setMediaItem(MediaItem.fromUri(url)); prepare(); playWhenReady = true
        }
    }
    DisposableEffect(Unit) { onDispose { player.release() } }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        AndroidView(
            factory = { PlayerView(it).apply { this.player = player; useController = false } },
            modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9f),
        )
    }
}
