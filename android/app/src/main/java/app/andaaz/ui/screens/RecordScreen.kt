package app.andaaz.ui.screens

import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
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
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import app.andaaz.R
import app.andaaz.capture.CameraController
import app.andaaz.capture.LiveQuestionSource
import app.andaaz.capture.rememberLevel
import app.andaaz.data.LiveQuestion
import app.andaaz.data.PromptWindow
import app.andaaz.ui.components.StopRing
import app.andaaz.ui.components.Waveform
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.ui.theme.DarkWhileShown
import app.andaaz.voice.Speaker
import kotlinx.coroutines.delay
import java.io.File
import kotlin.math.sqrt

private const val QUESTION_VISIBLE_MS = 12_000L
private const val NUDGE_GAP_MS = 60_000L

/**
 * Full-screen camera, a timer pill, a live voice meter, pause and a stop ring. Live questions (P1) appear as a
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
    DarkWhileShown()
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
    val levels = remember { mutableStateListOf(*Array(14) { 0f }) }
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

    Box(Modifier.fillMaxSize().background(AndaazColors.Cam)) {
        AndroidView(
            factory = { ctx ->
                PreviewView(ctx).also { view ->
                    camera.bindVideo(owner, view)
                    // Start as soon as the camera is bound; the heads-up screen was the "ready" moment.
                    view.post {
                        view.postDelayed({
                            camera.startRecording(
                                file,
                                onLevel = { v -> levels.removeAt(0); levels.add(sqrt(v)) },
                                onFinished = { saved -> onFinished(saved, prompts.toList()) },
                            )
                            started = true
                        }, 800)
                    }
                }
            },
            modifier = Modifier.fillMaxSize(),
        )

        Column(Modifier.align(Alignment.TopCenter).fillMaxWidth().padding(top = 20.dp, start = 20.dp, end = 20.dp),
            horizontalAlignment = Alignment.CenterHorizontally) {
            // Timer pill: red while recording, grey when paused.
            Row(
                Modifier.clip(CircleShape).background(if (paused) AndaazColors.Surf else AndaazColors.Rec)
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.size(10.dp).clip(CircleShape).background(AndaazColors.Text))
                Spacer(Modifier.width(8.dp))
                Text(
                    if (paused) "${stringResource(R.string.paused)}  ${formatTime(elapsedMs)}" else formatTime(elapsedMs),
                    style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text,
                )
            }
            Spacer(Modifier.height(16.dp))
            // Live question card: spoken too; she answers out loud into the recording.
            AnimatedVisibility(visible = question != null, enter = fadeIn(), exit = fadeOut()) {
                val q = question
                if (q != null) {
                    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).background(AndaazColors.Bg.copy(alpha = 0.92f)).padding(20.dp)) {
                        Text(q.textNative ?: q.text, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text)
                        Spacer(Modifier.height(6.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Filled.Mic, null, tint = AndaazColors.Pri, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.width(6.dp))
                            Text(stringResource(R.string.answer_out_loud), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
                        }
                    }
                }
            }
        }

        // Bottom panel: voice meter, pause, stop.
        Column(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth()
                .clip(RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp)).background(AndaazColors.Bg.copy(alpha = 0.92f))
                .padding(top = 18.dp, bottom = 22.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Waveform(if (paused) levels.map { 0f } else levels.toList())
            Spacer(Modifier.height(18.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                val pauseLabel = stringResource(if (paused) R.string.resume else R.string.pause)
                Column(Modifier.width(96.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Box(Modifier.size(84.dp), contentAlignment = Alignment.Center) { // same height as the stop ring, so labels line up
                        Box(
                            Modifier.size(60.dp).clip(CircleShape).background(AndaazColors.Surf)
                                .clickable(enabled = started) { if (paused) camera.resume() else camera.pause(); paused = !paused },
                            contentAlignment = Alignment.Center,
                        ) { Icon(if (paused) Icons.Filled.PlayArrow else Icons.Filled.Pause, pauseLabel, tint = AndaazColors.Text, modifier = Modifier.size(30.dp)) }
                    }
                    Spacer(Modifier.height(6.dp))
                    Text(pauseLabel, style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
                }
                val stopLabel = stringResource(R.string.stop)
                Column(Modifier.width(96.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    StopRing(stopLabel, onClick = { confirmStop = true }, enabled = started)
                    Spacer(Modifier.height(6.dp))
                    Text(stopLabel, style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
                }
                Spacer(Modifier.width(96.dp))
            }
        }
    }

    if (confirmStop) {
        AlertDialog(
            onDismissRequest = { confirmStop = false },
            containerColor = AndaazColors.Surf,
            title = { Text(stringResource(R.string.stop_confirm_title), style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text) },
            confirmButton = {
                TextButton(onClick = { confirmStop = false; started = false; speaker.stop(); camera.stop() }) {
                    Text(stringResource(R.string.stop_confirm_yes), style = MaterialTheme.typography.labelLarge, color = AndaazColors.Pri)
                }
            },
            dismissButton = {
                TextButton(onClick = { confirmStop = false }) {
                    Text(stringResource(R.string.stop_confirm_no), style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text)
                }
            },
        )
    }
}

private fun formatTime(ms: Long): String {
    val s = ms / 1000
    return "%d:%02d".format(s / 60, s % 60)
}
