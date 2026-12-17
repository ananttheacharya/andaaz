package app.andaaz.ui.screens

import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import app.andaaz.R
import app.andaaz.capture.CameraController
import app.andaaz.capture.LiveQuestionSource
import app.andaaz.capture.rememberLevel
import app.andaaz.data.LiveQuestion
import app.andaaz.data.PromptWindow
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import kotlinx.coroutines.delay
import java.io.File

private const val QUESTION_VISIBLE_MS = 12_000L
private const val NUDGE_GAP_MS = 60_000L

/**
 * Full-screen camera with one pause button and one Done button. Live questions (P1) appear as a
 * large bubble and are spoken; mom answers out loud into the recording. Prompt start/end times are
 * kept so the pipeline can cut the phone's own voice out of the transcripts.
 */
@Composable
fun RecordScreen(
    speaker: Speaker,
    liveQuestions: LiveQuestionSource,
    phoneMovedNudge: String,
    onFinished: (video: File?, prompts: List<PromptWindow>) -> Unit,
) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val camera = remember { CameraController(context) }
    val file = remember { File(context.filesDir, "capture_${System.currentTimeMillis()}.mp4") }
    var started by remember { mutableStateOf(false) }
    var paused by remember { mutableStateOf(false) }
    var elapsedMs by remember { mutableLongStateOf(0L) }
    var confirmStop by remember { mutableStateOf(false) }
    var question by remember { mutableStateOf<LiveQuestion?>(null) }
    val prompts = remember { mutableStateListOf<PromptWindow>() }
    val level by rememberLevel()

    DisposableEffect(Unit) { onDispose { camera.release() } }

    // Clock.
    LaunchedEffect(started) {
        while (started) { elapsedMs = camera.recordingTimeMs(); delay(500) }
    }

    // Live questions: speak, show for a while, log the prompt window.
    LaunchedEffect(started) {
        if (!started) return@LaunchedEffect
        liveQuestions.questions { camera.recordingTimeMs() }.collect { q ->
            if (paused) return@collect
            question = q
            val start = camera.recordingTimeMs()
            speaker.speak(q.textNative ?: q.text) {
                prompts += PromptWindow(q.id, start, camera.recordingTimeMs(), ignored = false)
            }
        }
    }
    LaunchedEffect(question) {
        if (question != null) { delay(QUESTION_VISIBLE_MS); question = null }
    }

    // Framing nudge: the phone moved and stayed tilted. At most once a minute; never during a question.
    var lastNudgeAt by remember { mutableLongStateOf(-NUDGE_GAP_MS) }
    LaunchedEffect(level.ok, started) {
        if (!started || level.ok || !level.available) return@LaunchedEffect
        delay(4_000)
        val now = camera.recordingTimeMs()
        if (question == null && !paused && now - lastNudgeAt >= NUDGE_GAP_MS) {
            lastNudgeAt = now
            speaker.speak(phoneMovedNudge)
        }
    }

    Box(Modifier.fillMaxSize().background(AndaazColors.Ink)) {
        AndroidView(
            factory = { ctx ->
                PreviewView(ctx).also { view ->
                    camera.bindVideo(owner, view)
                    // Start as soon as the camera is bound; the heads-up screen was the "ready" moment.
                    view.post {
                        view.postDelayed({
                            camera.startRecording(file) { saved -> onFinished(saved, prompts.toList()) }
                            started = true
                        }, 800)
                    }
                }
            },
            modifier = Modifier.fillMaxSize(),
        )

        // Top: recording dot and time.
        Row(
            Modifier.align(Alignment.TopCenter).padding(top = 24.dp).clip(RoundedCornerShape(50))
                .background(AndaazColors.Ink.copy(alpha = 0.55f)).padding(horizontal = 18.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.size(14.dp).clip(CircleShape).background(if (paused) AndaazColors.Amber else AndaazColors.Chili))
            Spacer(Modifier.width(10.dp))
            Text(
                "${stringResource(if (paused) R.string.paused else R.string.recording)}  ${formatTime(elapsedMs)}",
                style = MaterialTheme.typography.titleMedium, color = AndaazColors.Card,
            )
        }

        // Live question bubble.
        AnimatedVisibility(
            visible = question != null, enter = fadeIn(), exit = fadeOut(),
            modifier = Modifier.align(Alignment.Center).padding(24.dp),
        ) {
            val q = question
            if (q != null) {
                Column(
                    Modifier.clip(RoundedCornerShape(28.dp)).background(AndaazColors.Card).padding(24.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(q.textNative ?: q.text, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Umber)
                    if (q.textNative != null) {
                        Spacer(Modifier.height(6.dp))
                        Text(q.text, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.UmberSoft)
                    }
                }
            }
        }

        // Bottom: pause/resume and Done.
        Row(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth().padding(20.dp),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            BigButton(
                text = stringResource(if (paused) R.string.resume else R.string.pause),
                icon = if (paused) Icons.Filled.PlayArrow else Icons.Filled.Pause,
                onClick = { if (paused) camera.resume() else camera.pause(); paused = !paused },
                container = AndaazColors.Card, content = AndaazColors.Umber,
                modifier = Modifier.weight(1f), enabled = started,
            )
            BigButton(
                text = stringResource(R.string.stop), icon = Icons.Filled.Check,
                onClick = { confirmStop = true }, modifier = Modifier.weight(1f), enabled = started,
            )
        }
    }

    if (confirmStop) {
        AlertDialog(
            onDismissRequest = { confirmStop = false },
            title = { Text(stringResource(R.string.stop_confirm_title), style = MaterialTheme.typography.headlineMedium) },
            confirmButton = {
                TextButton(onClick = { confirmStop = false; started = false; speaker.stop(); camera.stop() }) {
                    Text(stringResource(R.string.stop_confirm_yes), style = MaterialTheme.typography.labelLarge)
                }
            },
            dismissButton = {
                TextButton(onClick = { confirmStop = false }) {
                    Text(stringResource(R.string.stop_confirm_no), style = MaterialTheme.typography.titleMedium)
                }
            },
        )
    }
}

private fun formatTime(ms: Long): String {
    val s = ms / 1000
    return "%d:%02d".format(s / 60, s % 60)
}
