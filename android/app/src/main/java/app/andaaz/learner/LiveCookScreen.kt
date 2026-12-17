package app.andaaz.learner

import android.graphics.Paint
import android.os.SystemClock
import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.ArrowForward
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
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
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import app.andaaz.R
import app.andaaz.capture.CameraController
import app.andaaz.data.Recipe
import app.andaaz.live.Command
import app.andaaz.live.Intervention
import app.andaaz.live.LiveCook
import app.andaaz.live.Overlay
import app.andaaz.live.PauseReason
import app.andaaz.live.Severity
import app.andaaz.live.parseCommand
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.Chip
import app.andaaz.ui.components.ClipDialog
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.QuietButton
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import app.andaaz.voice.VoiceInput
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/**
 * The live screen (docs/learner-ux.md §3), back to front: camera, tracked overlay, step card,
 * mom inset, intervention sheet, controls. Hands-free: it listens whenever it is not speaking.
 */
@Composable
fun LiveCookScreen(recipe: Recipe, speaker: Speaker, voice: VoiceInput, onFinished: (cookedMs: Long) -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val camera = remember { CameraController(context) }
    var speaking by remember { mutableStateOf(false) }
    var userSpeaking by remember { mutableStateOf(false) }
    var heard by remember { mutableStateOf("") }
    var showMom by remember { mutableStateOf(false) }
    val live = remember {
        LiveCook(recipe) { text -> voice.cancel(); speaking = true; speaker.speak(text) { speaking = false } }
    }
    fun now() = SystemClock.elapsedRealtime()

    DisposableEffect(Unit) { onDispose { camera.release(); voice.cancel(); speaker.stop() } }
    LaunchedEffect(Unit) { live.start(now()); while (true) { delay(1_000); live.tick(now(), userSpeaking) } }
    LaunchedEffect(live.finished) { if (live.finished) { delay(2_500); onFinished(live.totalMs) } }

    // A call or switching apps pauses guidance; coming back says where we were.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_STOP) { live.pause(PauseReason.Background); voice.cancel(); speaker.stop() }
            if (e == Lifecycle.Event.ON_START && live.paused == PauseReason.Background) live.resume(now())
        }
        owner.lifecycle.addObserver(obs)
        onDispose { owner.lifecycle.removeObserver(obs) }
    }

    // Listen whenever the app is not speaking, so it never hears (and obeys) its own voice.
    LaunchedEffect(speaking, live.finished) {
        if (speaking || live.finished) return@LaunchedEffect
        delay(400)
        while (true) {
            val text = suspendCancellableCoroutine { cont ->
                voice.start(
                    onPartial = { heard = it },
                    onResult = { if (cont.isActive) cont.resume(it) },
                    onSpeaking = { userSpeaking = it },
                )
                cont.invokeOnCancellation { voice.cancel() }
            }
            userSpeaking = false
            if (text.isNullOrBlank()) { heard = ""; delay(300); continue }
            heard = text
            when (val c = parseCommand(text)) {
                null -> live.question(text, now())
                Command.PlayMom, Command.ShowReference -> showMom = true
                else -> live.command(c, now())
            }
        }
    }

    val step = live.step
    val active = live.active
    Box(Modifier.fillMaxSize().background(AndaazColors.Cam)) {
        AndroidView(factory = { ctx -> PreviewView(ctx).also { camera.bindPhoto(owner, it) } }, modifier = Modifier.fillMaxSize())
        active?.overlay?.let { OverlayLayer(it) }
        if (active?.severity == Severity.Urgent) Box(Modifier.fillMaxSize().border(6.dp, AndaazColors.Rec))

        Column(Modifier.fillMaxWidth().padding(14.dp)) {
            StepCard(live)
            Spacer(Modifier.height(10.dp))
            // Mom inset: her reference for this step; tap (or "show me mom") plays her clip.
            Box(Modifier.align(Alignment.End)) {
                FramePicture(
                    step.picture ?: recipe.finalPhoto, Modifier.size(width = 92.dp, height = 122.dp), corner = 16.dp,
                    onClick = if (recipe.video != null && step.startS != null) ({ showMom = true }) else null,
                )
                Chip(stringResource(R.string.mom), Modifier.padding(6.dp))
            }
        }

        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth()) {
            AnimatedVisibility(visible = active != null, enter = fadeIn(), exit = fadeOut()) {
                active?.let { iv ->
                    if (iv.severity <= Severity.Nudge) NudgeChip(iv) else InterventionSheet(iv, onMomClip = { showMom = true }, onOkay = live::dismiss)
                }
            }
            Controls(live, heard, onCommand = { live.command(it, now()) })
        }

        if (live.paused == PauseReason.User) {
            Box(Modifier.fillMaxSize().background(AndaazColors.Bg.copy(alpha = 0.75f)), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(28.dp)) {
                    Text(stringResource(R.string.paused), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
                    Spacer(Modifier.height(24.dp))
                    BigButton(stringResource(R.string.resume), onClick = { live.resume(now()) }, icon = Icons.Filled.PlayArrow)
                }
            }
        }
    }

    if (showMom) {
        val video = recipe.video
        val start = step.startS
        if (video != null && start != null) {
            LaunchedEffect(Unit) { live.pause(PauseReason.User) }
            ClipDialog(video, startMs = (start * 1000).toLong(), endMs = step.endS?.let { (it * 1000).toLong() },
                onClose = { showMom = false; live.resume(now()) })
        } else {
            LaunchedEffect(Unit) { showMom = false } // a link recipe has no video of mom
        }
    }
}

@Composable
private fun StepCard(live: LiveCook) {
    val step = live.step
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(22.dp)).background(AndaazColors.Bg.copy(alpha = 0.9f)).padding(16.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.step_of, live.index + 1, live.steps.size), style = MaterialTheme.typography.labelMedium,
                color = AndaazColors.Sub, modifier = Modifier.weight(1f))
            step.heat?.takeIf { it in setOf("low", "medium", "high") }?.let { Chip(stringResource(R.string.flame, it.replaceFirstChar(Char::uppercase))) }
            Chip(stringResource(R.string.on_device), container = AndaazColors.Surf, content = AndaazColors.Sub)
        }
        Spacer(Modifier.height(6.dp))
        Text(step.title ?: step.instruction, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
        if (step.title != null) {
            Text(step.instruction, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, maxLines = 3, overflow = TextOverflow.Ellipsis)
        }
        val limit = step.maxS ?: step.expectedS
        if (limit != null) {
            // Timer: fills over mom's time range; red once past it.
            val frac = (live.stepElapsedMs / (limit * 1000)).toFloat()
            Spacer(Modifier.height(12.dp))
            Box(Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(AndaazColors.Line)) {
                Box(Modifier.fillMaxWidth(frac.coerceIn(0f, 1f)).height(6.dp).clip(CircleShape)
                    .background(if (frac > 1f) AndaazColors.Rec else AndaazColors.Pri))
            }
            Spacer(Modifier.height(6.dp))
            Row {
                Text(clock(live.stepElapsedMs), style = MaterialTheme.typography.labelMedium, color = AndaazColors.Text, modifier = Modifier.weight(1f))
                Text(stringResource(R.string.mom_time, approx(step.expectedS ?: limit).removePrefix("~")), style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
            }
        }
    }
}

@Composable
private fun NudgeChip(iv: Intervention) {
    Row(
        Modifier.padding(horizontal = 14.dp, vertical = 8.dp).clip(RoundedCornerShape(18.dp)).background(AndaazColors.Bg.copy(alpha = 0.92f))
            .border(1.dp, AndaazColors.Pri, RoundedCornerShape(18.dp)).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { Text(iv.text, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text) }
}

/** warn and urgent: what happened, mom's reference, one fix; buttons work by voice too. */
@Composable
private fun InterventionSheet(iv: Intervention, onMomClip: () -> Unit, onOkay: () -> Unit) {
    val urgent = iv.severity == Severity.Urgent
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp))
            .background(if (urgent) AndaazColors.Rec else AndaazColors.Bg).padding(20.dp),
    ) {
        Text(iv.text, style = if (urgent) MaterialTheme.typography.displaySmall else MaterialTheme.typography.headlineMedium,
            color = if (urgent) AndaazColors.Bg else AndaazColors.Text)
        iv.refImageUrl?.let { url ->
            Spacer(Modifier.height(12.dp))
            Box {
                FramePicture(url, Modifier.fillMaxWidth().height(140.dp))
                if (iv.refIsIllustration) Chip(stringResource(R.string.illustration), Modifier.padding(8.dp))
            }
        }
        Spacer(Modifier.height(16.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            if (iv.offerMomClip) QuietButton(stringResource(R.string.moms_clip), onMomClip, icon = Icons.Filled.PlayArrow)
            BigButton(stringResource(R.string.okay), onClick = onOkay, modifier = Modifier.weight(1f),
                container = if (urgent) AndaazColors.Bg else AndaazColors.Pri, content = if (urgent) AndaazColors.Text else AndaazColors.OnPri)
        }
    }
}

@Composable
private fun Controls(live: LiveCook, heard: String, onCommand: (Command) -> Unit) {
    Column(
        Modifier.fillMaxWidth().background(AndaazColors.Bg.copy(alpha = 0.92f)).padding(top = 12.dp, bottom = 16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Filled.Mic, null, tint = AndaazColors.Pri, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text(heard.ifBlank { stringResource(R.string.listening_hint) }, style = MaterialTheme.typography.bodyMedium,
                color = AndaazColors.Sub, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Spacer(Modifier.height(12.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
            RoundIcon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), enabled = live.index > 0, size = 60.dp) { onCommand(Command.Back) }
            RoundIcon(Icons.Filled.Pause, stringResource(R.string.pause), size = 60.dp) { onCommand(Command.Pause) }
            RoundIcon(Icons.AutoMirrored.Filled.ArrowForward, stringResource(R.string.next), size = 76.dp,
                container = AndaazColors.Pri, tint = AndaazColors.OnPri) { onCommand(Command.Next) }
        }
    }
}

/** Draws an overlay on its tracked object (docs/learner-ux.md §4). Only server/camera checks send these. */
@Composable
private fun OverlayLayer(o: Overlay) {
    Canvas(Modifier.fillMaxSize()) {
        val l = o.left * size.width; val t = o.top * size.height
        val w = (o.right - o.left) * size.width; val h = (o.bottom - o.top) * size.height
        val dash = PathEffect.dashPathEffect(floatArrayOf(18f, 12f))
        val stroke = 3.dp.toPx()
        when (o.kind) {
            "fill_line" -> {
                drawOval(AndaazColors.Ov, Offset(l, t), Size(w, h * 0.22f), style = Stroke(stroke)) // rim
                o.fillTargetFrac?.let { f ->
                    val y = t + h - h * f
                    drawLine(AndaazColors.Ov, Offset(l, y), Offset(l + w, y), strokeWidth = stroke, pathEffect = dash)
                }
                o.fillNowFrac?.let { f ->
                    val ok = o.fillTargetFrac != null && kotlin.math.abs(f - o.fillTargetFrac) < 0.05f
                    val y = t + h - h * f
                    drawLine(if (ok) AndaazColors.Ok else AndaazColors.Text, Offset(l, y), Offset(l + w, y), strokeWidth = stroke * 1.5f)
                }
            }
            else -> drawRoundRect(AndaazColors.Ov, Offset(l, t), Size(w, h), style = Stroke(stroke, pathEffect = dash))
        }
        o.label?.let { label ->
            drawContext.canvas.nativeCanvas.drawText(label, l, t - 10.dp.toPx(), Paint().apply {
                color = AndaazColors.Ov.toArgb(); textSize = 16.dp.toPx(); isAntiAlias = true; isFakeBoldText = true
            })
        }
    }
}

private fun clock(ms: Long): String { val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }
