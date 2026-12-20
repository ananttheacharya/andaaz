package app.andaaz.learner

import androidx.compose.ui.graphics.Brush
import androidx.compose.foundation.clickable
import app.andaaz.ui.components.ChaiCup
import android.graphics.Paint
import android.os.SystemClock
import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Replay
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView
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
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.drawscope.rotate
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
import app.andaaz.vision.ArBowlScanView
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
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.QuietButton
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.vision.OvalN
import app.andaaz.vision.VisionAnalyzer
import app.andaaz.vision.VisionEngine
import app.andaaz.BuildConfig
import app.andaaz.data.Prefs
import app.andaaz.voice.LiveVoice
import java.util.Locale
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
fun LiveCookScreen(
    recipe: Recipe, speaker: Speaker, voice: VoiceInput,
    stepVoice: suspend () -> Map<String, String> = { emptyMap() },
    onFinished: (cookedMs: Long) -> Unit,
) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val camera = remember { CameraController(context) }
    var speaking by remember { mutableStateOf(false) }
    var userSpeaking by remember { mutableStateOf(false) }
    var heard by remember { mutableStateOf("") }
    var showMom by remember { mutableStateOf(false) }
    // Voice companion (Nova 2 Sonic / Gemini Live through the server): when it's up it owns the mic and speaks
    // everything in one voice; when it isn't, live mode keeps the on-device speaker and commands below.
    val prefs = remember { Prefs(context) }
    var voiceEngine by remember { mutableStateOf(prefs.voiceEngine) }
    var companion by remember { mutableStateOf<LiveVoice?>(null) }
    var companionReady by remember { mutableStateOf(false) }
    var companionEngine by remember { mutableStateOf<String?>(null) }
    var timerEndMs by remember { mutableStateOf<Long?>(null) }
    var timerLabel by remember { mutableStateOf("") }
    // Step announcements ("Step 2. ...") play mom's step in Polly's Kajal voice when the server has it.
    var stepAudio by remember { mutableStateOf(emptyMap<String, String>()) }
    LaunchedEffect(recipe.id) { stepAudio = stepVoice() }
    fun sayLocally(text: String) {
        voice.cancel(); speaking = true
        val clip = recipe.steps.withIndex().firstOrNull { text.startsWith("Step ${it.index + 1}.") }?.let { stepAudio["step:${it.value.id}"] }
        if (clip != null) speaker.play(clip, text) { speaking = false } else speaker.speak(text) { speaking = false }
    }
    val live = remember {
        LiveCook(recipe) { text -> if (companionReady) companion?.narrate(text) else sayLocally(text) }
    }
    fun now() = SystemClock.elapsedRealtime()

    DisposableEffect(voiceEngine) {
        companionReady = false; companionEngine = null
        val lv = if (voiceEngine == Prefs.OFF) null else LiveVoice(context, BuildConfig.API_BASE_URL, object : LiveVoice.Listener {
            override fun onReady(engine: String) { companionReady = true; companionEngine = engine; voice.cancel(); speaker.stop() }
            override fun onUnavailable(reason: String) { companionReady = false; companionEngine = null; heard = "" }
            override fun onTranscript(role: String, text: String) { if (role == "user") heard = text }
            override fun onStep(index: Int) { live.jumpTo(index, now(), announce = false) }
            override fun onTimer(seconds: Int, label: String) { timerEndMs = now() + seconds * 1000L; timerLabel = label }
            override fun onShowMom() { showMom = true }
        })
        lv?.start(recipe.id, recipe.servings, live.index, voiceLang(), voiceEngine)
        companion = lv
        onDispose { lv?.stop(); companion = null; companionReady = false }
    }
    LaunchedEffect(live.index, companionReady) { if (companionReady) companion?.step(live.index) }
    LaunchedEffect(timerEndMs) {
        val end = timerEndMs ?: return@LaunchedEffect
        while (now() < end) delay(500)
        timerEndMs = null
        val done = if (timerLabel.isBlank()) "Your timer is done." else "Timer done: $timerLabel."
        if (companionReady) companion?.narrate(done) else sayLocally(done)
    }

    // Camera checks (app.andaaz.vision): OpenCV on the phone. Without it live mode still runs, on timers and steps.
    var visionOverlay by remember { mutableStateOf<Overlay?>(null) }
    var visionStatus by remember { mutableStateOf<String?>(null) }
    val engine = remember { if (VisionAnalyzer.loadOpenCv()) VisionEngine(recipe) else null }
    val cache = LocalContext.current.cacheDir
    val analyzer = remember {
        engine?.let { VisionAnalyzer(
            it, debugDir = java.io.File(cache, "fill-trace"), stepIndex = { live.index }, paused = { live.paused != null || live.finished },
            onOutput = { out ->
                visionOverlay = out.overlay
                visionStatus = out.status
                out.interventions.forEach(live::receive)
                out.resolved.forEach(live::resolve)
            },
        ) }
    }
    LaunchedEffect(live.index) { visionOverlay = null; visionStatus = null }

    // A fill step first measures its empty bowl in 3D (ARCore depth, ArBowlScanView), which needs the camera to
    // itself; then CameraX and the checks above take over. Phones without depth keep the assumed katori.
    val canScan = remember { engine != null && ArBowlScanView.available(context) }
    var scanning by remember(live.index) { mutableStateOf(canScan && engine!!.shouldScan(live.step)) }
    var scanStatus by remember { mutableStateOf<String?>(null) }
    var scanResult by remember(live.index) { mutableStateOf<String?>(null) }
    var cameraReleased by remember(live.index) { mutableStateOf(false) }
    LaunchedEffect(live.index, scanning) {
        if (scanning) {
            scanStatus = null
            camera.release()
            // CameraX unbinding is asynchronous. Leave a short gap before ARCore opens the same camera.
            delay(500)
            cameraReleased = true
        }
    }

    DisposableEffect(Unit) { onDispose { camera.release(); analyzer?.close(); voice.cancel(); speaker.stop(); companion?.stop() } }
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
    LaunchedEffect(speaking, live.finished, companionReady) {
        if (speaking || live.finished || companionReady) return@LaunchedEffect // the companion has the mic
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
    val video = recipe.video
    val momStart = step.startS
    val momAvailable = video != null && momStart != null
    // Camera and scan messages change almost every frame; only show one once it has held for a moment.
    val status = steady(
        when {
            scanning -> scanStatus ?: "Show the empty bowl"
            analyzer == null -> null
            else -> visionStatus
        },
    )
    // What the mic heard: shown while someone talks and for a moment after, never as a permanent line.
    var heardVisible by remember { mutableStateOf(false) }
    LaunchedEffect(heard, userSpeaking) {
        heardVisible = heard.isNotBlank()
        if (heardVisible && !userSpeaking) { delay(2_500); heardVisible = false }
    }
    // Mom's clip pauses guidance while it plays; a new step or "next" closes it.
    LaunchedEffect(showMom) {
        if (showMom && !momAvailable) { showMom = false; sayLocally("There's no clip of mom for this step.") }
        else if (showMom) live.pause(PauseReason.User)
    }
    LaunchedEffect(live.index) { showMom = false }
    fun closeMom() { showMom = false; if (live.paused == PauseReason.User) live.resume(now()) }

    Box(Modifier.fillMaxSize().background(AndaazColors.Cam)) {
        if (scanning) {
            val scanId = step.id
            if (cameraReleased) androidx.compose.runtime.key(scanId) {
                AndroidView(factory = { ctx ->
                    ArBowlScanView(ctx, onStatus = { scanStatus = it }, onDone = { bowl ->
                        engine?.useBowl(scanId, bowl)
                        scanResult = if (bowl == null) "Scan failed · estimated bowl"
                            else "Bowl measured · ${bowl.capacityMl.toInt()} ml"
                        scanning = false
                    }).also { v ->
                        if (!v.start()) v.post {
                            engine?.useBowl(scanId, null)
                            scanResult = "Using an estimated bowl"
                            scanning = false
                        }
                    }
                }, onRelease = { it.stop() }, modifier = Modifier.fillMaxSize())
            }
        } else AndroidView(factory = { ctx ->
            PreviewView(ctx).also { view ->
                if (analyzer != null) view.post { if (!scanning) camera.bindLive(owner, view, analyzer, analyzer.executor) }
                else camera.bindPhoto(owner, view)
            }
        }, modifier = Modifier.fillMaxSize())
        visionOverlay?.let { OverlayLayer(it) }
        active?.overlay?.let { OverlayLayer(it) }
        if (active?.severity == Severity.Urgent) Box(Modifier.fillMaxSize().border(6.dp, AndaazColors.Rec))

        StepCard(
            live, status = status ?: scanResult, cameraOn = analyzer != null,
            momAvailable = momAvailable && !showMom, onMom = { showMom = true },
            modifier = Modifier.align(Alignment.TopCenter).padding(12.dp),
        )

        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth()) {
            AnimatedVisibility(visible = showMom && momAvailable, enter = fadeIn(), exit = fadeOut()) {
                if (video != null && momStart != null) {
                    MomClip(video, (momStart * 1000).toLong(), step.endS?.let { (it * 1000).toLong() },
                        label = stringResource(R.string.moms_way_step, live.index + 1), onClose = ::closeMom)
                }
            }
            AnimatedVisibility(visible = active != null && !showMom, enter = fadeIn(), exit = fadeOut()) {
                active?.let { iv ->
                    if (iv.severity <= Severity.Nudge) Toast(iv.text)
                    else InterventionSheet(iv, onMomClip = { showMom = true }, onOkay = live::dismiss)
                }
            }
            AnimatedVisibility(visible = heardVisible && active == null && !showMom, enter = fadeIn(), exit = fadeOut()) {
                HeardLine(heard)
            }
            val left = timerEndMs?.let { ((it - now()).coerceAtLeast(0) / 1000).toInt() }
            Controls(
                live, timer = left?.let { "⏱ ${it / 60}:${"%02d".format(it % 60)} $timerLabel".trim() },
                voiceChip = {
                    VoiceEngineChip(voiceEngine, companionEngine) {
                        voiceEngine = when (voiceEngine) { Prefs.NOVA -> Prefs.GEMINI; Prefs.GEMINI -> Prefs.OFF; else -> Prefs.NOVA }
                        prefs.voiceEngine = voiceEngine
                    }
                },
                onCommand = { live.command(it, now()) },
            )
        }

        if (live.paused == PauseReason.User && !showMom) {
            Box(Modifier.fillMaxSize().background(AndaazColors.Bg.copy(alpha = 0.75f)), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(28.dp)) {
                    Text(stringResource(R.string.paused), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
                    Spacer(Modifier.height(24.dp))
                    BigButton(stringResource(R.string.resume), onClick = { live.resume(now()) }, icon = Icons.Filled.PlayArrow)
                }
            }
        }
    }
}

/** [value] once it has stayed the same for [holdMs]; stops per-frame messages from flickering. */
@Composable
private fun <T> steady(value: T, holdMs: Long = 1_200): T {
    var shown by remember { mutableStateOf(value) }
    LaunchedEffect(value) { if (value != shown) { delay(holdMs); shown = value } }
    return shown
}

/** Tap to switch the voice: AI voice (Nova) -> AI voice (Gemini) -> on-device. Shows what is actually running. */
@Composable
private fun VoiceEngineChip(engine: String, running: String?, onClick: () -> Unit) {
    val text = when {
        engine == Prefs.OFF -> stringResource(R.string.voice_off)
        running != null -> stringResource(R.string.voice_ai, running.replaceFirstChar(Char::uppercase))
        else -> stringResource(R.string.voice_on_device)
    }
    Chip(text, Modifier.clip(RoundedCornerShape(12.dp)).clickable(onClick = onClick), container = AndaazColors.Surf, content = AndaazColors.Sub)
}

/** Locale for the companion: Indian languages as xx-IN (Nova speaks hi-IN and en-IN; the server sends others to Gemini). */
private fun voiceLang(): String {
    val l = Locale.getDefault().language
    return if (l in setOf("hi", "ta", "te", "kn", "ml", "mr", "bn", "gu", "pa", "or")) "$l-IN" else "en-IN"
}

/** Top card: where you are, what to do, mom's time, and a quiet status line. Fixed size so nothing jumps. */
@Composable
private fun StepCard(
    live: LiveCook, status: String?, cameraOn: Boolean, momAvailable: Boolean, onMom: () -> Unit, modifier: Modifier = Modifier,
) {
    val step = live.step
    Column(
        modifier.fillMaxWidth().clip(RoundedCornerShape(22.dp)).background(AndaazColors.Bg.copy(alpha = 0.78f))
            .padding(horizontal = 16.dp, vertical = 12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.step_of, live.index + 1, live.steps.size), style = MaterialTheme.typography.labelLarge,
                color = AndaazColors.Pri)
            Spacer(Modifier.width(10.dp))
            LinearProgressIndicator(
                progress = { (live.index + 1f) / live.steps.size.coerceAtLeast(1) },
                modifier = Modifier.weight(1f).height(4.dp).clip(CircleShape),
                color = AndaazColors.Pri, trackColor = AndaazColors.Line, drawStopIndicator = {},
            )
            step.heat?.takeIf { it in setOf("low", "medium", "high") }?.let {
                Spacer(Modifier.width(10.dp))
                Chip(stringResource(R.string.flame, it.replaceFirstChar(Char::uppercase)))
            }
        }
        Spacer(Modifier.height(8.dp))
        Text(step.title ?: step.instruction, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text,
            maxLines = 2, overflow = TextOverflow.Ellipsis)
        if (step.title != null) {
            Text(step.instruction, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        val limit = step.maxS ?: step.expectedS
        if (limit != null || momAvailable) {
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (limit != null) {
                    // A chai cup that fills over mom's time; ember and steaming harder once past it.
                    val frac = (live.stepElapsedMs / (limit * 1000)).toFloat()
                    ChaiCup(frac, Modifier.size(34.dp, 38.dp))
                    Spacer(Modifier.width(10.dp))
                    Text(clock(live.stepElapsedMs), style = MaterialTheme.typography.titleMedium,
                        color = if (frac > 1f) AndaazColors.Rec else AndaazColors.Text)
                    Spacer(Modifier.width(6.dp))
                    Text(stringResource(R.string.mom_time, approx(step.expectedS ?: limit).removePrefix("~")),
                        style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
                }
                Spacer(Modifier.weight(1f))
                if (momAvailable) {
                    Row(
                        Modifier.clip(CircleShape).background(AndaazColors.Surf).clickable(onClick = onMom)
                            .padding(start = 10.dp, end = 14.dp, top = 8.dp, bottom = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Filled.PlayArrow, null, tint = AndaazColors.Pri, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(4.dp))
                        Text(stringResource(R.string.moms_way), style = MaterialTheme.typography.labelLarge, color = AndaazColors.Text)
                    }
                }
            }
        }
        // One quiet line, always the same height, so the card never jumps.
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(8.dp).clip(CircleShape).background(if (cameraOn) AndaazColors.Ok else AndaazColors.Idle))
            Spacer(Modifier.width(8.dp))
            Text(status ?: stringResource(if (cameraOn) R.string.camera_on else R.string.on_device),
                style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** Mom's clip for this step, in place above the controls: plays her t range, closes at the end or on X. */
@Composable
private fun MomClip(url: String, startMs: Long, endMs: Long?, label: String, onClose: () -> Unit) {
    val context = LocalContext.current
    var failed by remember(url, startMs) { mutableStateOf(false) }
    val player = remember(url, startMs) {
        val clip = MediaItem.ClippingConfiguration.Builder().setStartPositionMs(startMs)
            .apply { endMs?.takeIf { it > startMs }?.let { setEndPositionMs(it) } }.build()
        ExoPlayer.Builder(context).build().apply {
            setMediaItem(MediaItem.Builder().setUri(url).setClippingConfiguration(clip).build())
            prepare(); playWhenReady = true
        }
    }
    DisposableEffect(player) {
        val listener = object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) { if (state == Player.STATE_ENDED) onClose() }
            override fun onPlayerError(error: PlaybackException) { failed = true }
        }
        player.addListener(listener)
        onDispose { player.removeListener(listener); player.release() }
    }
    Column(
        Modifier.padding(horizontal = 12.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(22.dp))
            .background(AndaazColors.Bg),
    ) {
        Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(Color.Black), contentAlignment = Alignment.Center) {
            if (failed) {
                Text(stringResource(R.string.moms_clip_failed), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
            } else {
                AndroidView(factory = {
                    PlayerView(it).apply {
                        this.player = player; useController = false
                        resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT
                    }
                }, modifier = Modifier.fillMaxSize())
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 6.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = MaterialTheme.typography.titleSmall, color = AndaazColors.Text, modifier = Modifier.weight(1f))
            IconButton(onClick = { player.seekTo(0); player.play() }) {
                Icon(Icons.Filled.Replay, stringResource(R.string.replay), tint = AndaazColors.Sub)
            }
            IconButton(onClick = onClose) {
                Icon(Icons.Filled.Close, stringResource(R.string.close), tint = AndaazColors.Text)
            }
        }
    }
}

/** A gentle nudge: two lines at most, above the controls. */
@Composable
private fun Toast(text: String) {
    Text(
        text, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text, maxLines = 2, overflow = TextOverflow.Ellipsis,
        modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(18.dp))
            .background(AndaazColors.Bg.copy(alpha = 0.92f)).border(1.dp, AndaazColors.Pri, RoundedCornerShape(18.dp))
            .padding(horizontal = 16.dp, vertical = 12.dp),
    )
}

/** warn and urgent: what happened, mom's reference, one fix; buttons work by voice too. Compact so the pan stays visible. */
@Composable
private fun InterventionSheet(iv: Intervention, onMomClip: () -> Unit, onOkay: () -> Unit) {
    val urgent = iv.severity == Severity.Urgent
    Column(
        Modifier.padding(horizontal = 12.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(24.dp))
            .background(if (urgent) AndaazColors.Rec else AndaazColors.Bg).padding(16.dp),
    ) {
        Text(iv.text, style = MaterialTheme.typography.titleLarge, color = if (urgent) AndaazColors.Bg else AndaazColors.Text,
            maxLines = 3, overflow = TextOverflow.Ellipsis)
        iv.refImageUrl?.let { url ->
            Spacer(Modifier.height(10.dp))
            Box {
                FramePicture(url, Modifier.fillMaxWidth().height(110.dp))
                if (iv.refIsIllustration) Chip(stringResource(R.string.illustration), Modifier.padding(8.dp))
            }
        }
        Spacer(Modifier.height(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            if (iv.offerMomClip) QuietButton(stringResource(R.string.moms_clip), onMomClip, icon = Icons.Filled.PlayArrow)
            BigButton(stringResource(R.string.okay), onClick = onOkay, modifier = Modifier.weight(1f),
                container = if (urgent) AndaazColors.Bg else AndaazColors.Pri, content = if (urgent) AndaazColors.Text else AndaazColors.OnPri)
        }
    }
}

/** What the mic just heard, one line. */
@Composable
private fun HeardLine(heard: String) {
    Row(
        Modifier.padding(horizontal = 12.dp, vertical = 4.dp).clip(CircleShape).background(AndaazColors.Bg.copy(alpha = 0.85f))
            .padding(horizontal = 14.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Filled.Mic, null, tint = AndaazColors.Pri, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(8.dp))
        Text("\u201C$heard\u201D", style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Bottom bar: timer and voice on one small row, then back · pause · next. */
@Composable
private fun Controls(live: LiveCook, timer: String?, voiceChip: @Composable () -> Unit, onCommand: (Command) -> Unit) {
    Column(
        Modifier.fillMaxWidth()
            .background(Brush.verticalGradient(listOf(Color.Transparent, AndaazColors.Bg.copy(alpha = 0.7f))))
            .padding(top = 10.dp, bottom = 12.dp),
    ) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            if (timer != null) Chip(timer)
            Spacer(Modifier.weight(1f))
            voiceChip()
        }
        Spacer(Modifier.height(10.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
            RoundIcon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), enabled = live.index > 0, size = 52.dp) { onCommand(Command.Back) }
            RoundIcon(Icons.Filled.Pause, stringResource(R.string.pause), size = 52.dp) { onCommand(Command.Pause) }
            RoundIcon(Icons.AutoMirrored.Filled.ArrowForward, stringResource(R.string.next), size = 64.dp,
                container = AndaazColors.Pri, tint = AndaazColors.OnPri) { onCommand(Command.Next) }
        }
    }
}

/** Draws an overlay on its tracked object (docs/learner-ux.md §4): camera checks draw on the rim itself. */
@Composable
private fun OverlayLayer(o: Overlay) {
    Canvas(Modifier.fillMaxSize()) {
        val l = o.left * size.width; val t = o.top * size.height
        val w = (o.right - o.left) * size.width; val h = (o.bottom - o.top) * size.height
        val dash = PathEffect.dashPathEffect(floatArrayOf(18f, 12f))
        val stroke = 3.dp.toPx()
        when {
            o.kind == "fill_line" && o.rim != null -> {
                oval(o.rim, AndaazColors.Ov.copy(alpha = 0.6f), Stroke(stroke * 0.7f))
                drawFillArcs(o, stroke, dash)
            }
            o.kind == "fill_line" -> {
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
            o.kind == "swatch" -> {
                o.rim?.let { oval(it, AndaazColors.Ov.copy(alpha = 0.6f), Stroke(stroke * 0.7f)) }
                // Two chips over the pan, yours and mom's at "done", and a 5-dot match meter.
                val r = 16.dp.toPx()
                val cx = (l + w - r * 3).coerceAtMost(size.width - r * 3); val cy = (t - r * 2).coerceAtLeast(r * 2)
                o.swatchYours?.let { drawCircle(Color(it), r, Offset(cx, cy)) }
                drawCircle(AndaazColors.Text, r, Offset(cx, cy), style = Stroke(2.dp.toPx()))
                o.swatchMom?.let { drawCircle(Color(it), r, Offset(cx + r * 2.4f, cy)) }
                drawCircle(AndaazColors.Ov, r, Offset(cx + r * 2.4f, cy), style = Stroke(2.dp.toPx()))
                o.match?.let { m ->
                    val lit = Math.round(m.coerceIn(0f, 1f) * 5)
                    for (i in 0 until 5) drawCircle(if (i < lit) AndaazColors.Ok else AndaazColors.Idle, 4.dp.toPx(),
                        Offset(cx - r + i * 10.dp.toPx(), cy + r + 10.dp.toPx()))
                }
            }
            else -> drawRoundRect(AndaazColors.Ov, Offset(l, t), Size(w, h), style = Stroke(stroke, pathEffect = dash))
        }
        o.label?.let { label ->
            drawContext.canvas.nativeCanvas.drawText(label, l, (t - 10.dp.toPx()).coerceAtLeast(18.dp.toPx()), Paint().apply {
                color = AndaazColors.Ov.toArgb(); textSize = 16.dp.toPx(); isAntiAlias = true; isFakeBoldText = true
            })
        }
    }
}

internal fun DrawScope.drawFillArcs(o: Overlay, stroke: Float, dash: PathEffect) {
    // Rotate the clip with the rim. Both water planes share its axes, even on a tilted phone.
    val rim = o.rim ?: return
    val centre = Offset((rim.cx * size.width).toFloat(), (rim.cy * size.height).toFloat())
    val rx = (rim.rx * size.width).toFloat()
    val ry = (rim.ry * size.width).toFloat()
    rotate(rim.angleDeg.toFloat(), centre) {
        val opening = Path().apply {
            addOval(Rect(centre.x - rx, centre.y - ry, centre.x + rx, centre.y + ry))
        }
        clipPath(opening) {
            rotate(-rim.angleDeg.toFloat(), centre) {
                o.targetOval?.let { oval(it, AndaazColors.Ov, Stroke(stroke, pathEffect = dash)) }
                o.nowOval?.let { oval(it, if (o.fillOk) AndaazColors.Ok else AndaazColors.Text, Stroke(stroke * 1.5f)) }
            }
        }
    }
}

/** An ellipse in frame-normalised coordinates (x by width, y by height, radii by width), rotated about its centre. */
private fun DrawScope.oval(o: OvalN, color: Color, style: Stroke) {
    val cx = (o.cx * size.width).toFloat(); val cy = (o.cy * size.height).toFloat()
    val rx = (o.rx * size.width).toFloat(); val ry = (o.ry * size.width).toFloat()
    rotate(o.angleDeg.toFloat(), Offset(cx, cy)) { drawOval(color, Offset(cx - rx, cy - ry), Size(2 * rx, 2 * ry), style = style) }
}

private fun clock(ms: Long): String { val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }
