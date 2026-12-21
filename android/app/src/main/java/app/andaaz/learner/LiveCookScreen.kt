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
import androidx.compose.material.icons.filled.Check
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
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
import androidx.compose.animation.scaleIn
import androidx.compose.foundation.Image
import androidx.compose.material.icons.filled.Image
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.produceState
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import app.andaaz.ui.components.TextAction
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
import app.andaaz.ui.theme.DarkWhileShown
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
    idToken: () -> String? = { null },
    onFinished: (cookedMs: Long) -> Unit,
) {
    DarkWhileShown()
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val camera = remember { CameraController(context) }
    var speaking by remember { mutableStateOf(false) }
    var userSpeaking by remember { mutableStateOf(false) }
    var heard by remember { mutableStateOf("") }
    var showMom by remember { mutableStateOf(false) } // mom's video clip for this step
    var peekRequest by remember { mutableIntStateOf(0) } // bumps to show mom's still again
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
        // After a run of failed sessions the phone's own voice is used for a while (CloudVoiceGate).
        val lv = if (voiceEngine == Prefs.OFF || !app.andaaz.voice.CloudVoiceGate.allowed()) null else LiveVoice(context, BuildConfig.API_BASE_URL, idToken = idToken, listener = object : LiveVoice.Listener {
            override fun onReady(engine: String) { companionReady = true; companionEngine = engine; voice.cancel(); speaker.stop() }
            override fun onUnavailable(reason: String) { companionReady = false; companionEngine = null; heard = "" }
            override fun onTranscript(role: String, text: String) { if (role == "user") heard = text }
            override fun onStep(index: Int) { live.jumpTo(index, now(), announce = false) }
            override fun onTimer(seconds: Int, label: String) { timerEndMs = now() + seconds * 1000L; timerLabel = label }
            override fun onShowMom() { showMom = true }
            override fun onUnspoken(text: String) { sayLocally(text) }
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
                Command.PlayMom -> showMom = true
                Command.ShowReference -> peekRequest++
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
    ) ?: scanResult
    // What the mic heard: shown while someone talks and for a moment after, never as a permanent line.
    var heardVisible by remember { mutableStateOf(false) }
    LaunchedEffect(heard, userSpeaking) {
        heardVisible = heard.isNotBlank()
        if (heardVisible && !userSpeaking) { delay(2_000); heardVisible = false }
    }

    // Mom's still for each step, picked from frames around her moment; it pops up briefly when a step starts.
    val stills by produceState(emptyMap<String, ImageBitmap>(), video) {
        value = video?.let { v -> momFrames(v, recipe.steps).mapValues { it.value.asImageBitmap() } }.orEmpty()
    }
    val still = stills[step.id]
    var peek by remember { mutableStateOf(false) }
    LaunchedEffect(live.index, still != null, scanning) {
        peek = false
        if (still == null || scanning) return@LaunchedEffect
        delay(900); peek = true; delay(2_200); peek = false
    }
    LaunchedEffect(peekRequest) {
        if (peekRequest == 0) return@LaunchedEffect
        if (still == null) { if (momAvailable) showMom = true; return@LaunchedEffect }
        peek = true; delay(4_000); peek = false
    }

    // Mom's video pauses guidance while it plays; a new step closes it.
    LaunchedEffect(showMom) {
        if (showMom && !momAvailable) { showMom = false; sayLocally("There's no clip of mom for this step.") }
        else if (showMom) { peek = false; live.pause(PauseReason.User) }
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

        Header(
            live, status = status, cameraOn = analyzer != null, hasMom = still != null || momAvailable,
            onMom = { peekRequest++ }, modifier = Modifier.align(Alignment.TopCenter),
        )

        // Mom's still: a small card on the right that appears for a moment, then gets out of the way.
        AnimatedVisibility(
            visible = peek && still != null && !showMom, enter = fadeIn() + scaleIn(initialScale = 0.9f), exit = fadeOut(),
            modifier = Modifier.align(Alignment.CenterEnd).padding(end = 12.dp),
        ) {
            still?.let { MomStill(it, canPlay = momAvailable, onPlay = { showMom = true }, onTap = { peek = false }) }
        }

        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth()) {
            AnimatedVisibility(visible = showMom && momAvailable, enter = fadeIn(), exit = fadeOut()) {
                if (video != null && momStart != null) {
                    MomClip(video, (momStart * 1000).toLong(), step.endS?.let { (it * 1000).toLong() }, onClose = ::closeMom)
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
            Controls(live, timer = left?.let { "${it / 60}:${"%02d".format(it % 60)} $timerLabel".trim() }, onCommand = { live.command(it, now()) })
        }

        if (live.paused == PauseReason.User && !showMom) {
            Box(Modifier.fillMaxSize().background(AndaazColors.Bg.copy(alpha = 0.75f)), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(28.dp)) {
                    Text(stringResource(R.string.paused), style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text)
                    Spacer(Modifier.height(20.dp))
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

/** Locale for the companion: Indian languages as xx-IN (Nova speaks hi-IN and en-IN; the server sends others to Gemini). */
private fun voiceLang(): String {
    val l = Locale.getDefault().language
    return if (l in setOf("hi", "ta", "te", "kn", "ml", "mr", "bn", "gu", "pa", "or")) "$l-IN" else "en-IN"
}

/** Text drawn straight on the camera: a soft shadow keeps it readable without a box. */
private val OnCamera = Shadow(Color.Black.copy(alpha = 0.95f), Offset(0f, 2f), blurRadius = 14f)

/** Step info on a top fade instead of a card: where you are, what to do, the time, one quiet status line. */
@Composable
private fun Header(live: LiveCook, status: String?, cameraOn: Boolean, hasMom: Boolean, onMom: () -> Unit, modifier: Modifier = Modifier) {
    val step = live.step
    val type = MaterialTheme.typography
    Column(
        modifier.fillMaxWidth()
            .background(Brush.verticalGradient(listOf(Color.Black.copy(alpha = 0.75f), Color.Black.copy(alpha = 0.5f), Color.Black.copy(alpha = 0.2f), Color.Transparent)))
            .padding(start = 18.dp, end = 18.dp, top = 14.dp, bottom = 28.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.step_of, live.index + 1, live.steps.size),
                style = type.labelMedium.copy(shadow = OnCamera), color = AndaazColors.Pri)
            Spacer(Modifier.width(10.dp))
            LinearProgressIndicator(
                progress = { (live.index + 1f) / live.steps.size.coerceAtLeast(1) },
                modifier = Modifier.weight(1f).height(3.dp).clip(CircleShape),
                color = AndaazColors.Pri, trackColor = Color.White.copy(alpha = 0.2f), drawStopIndicator = {},
            )
            step.heat?.takeIf { it in setOf("low", "medium", "high") }?.let {
                Spacer(Modifier.width(10.dp))
                Text(stringResource(R.string.flame, it.replaceFirstChar(Char::uppercase)),
                    style = type.labelMedium.copy(shadow = OnCamera), color = AndaazColors.Text)
            }
            if (hasMom) {
                Spacer(Modifier.width(8.dp))
                // Small and quiet: brings mom's still back for a few seconds.
                Box(
                    Modifier.size(32.dp).clip(CircleShape).background(Color.White.copy(alpha = 0.16f)).clickable(onClick = onMom)
                        .semantics { contentDescription = "Show mom" },
                    contentAlignment = Alignment.Center,
                ) { Icon(Icons.Filled.Image, null, tint = AndaazColors.Text, modifier = Modifier.size(17.dp)) }
            }
        }
        Spacer(Modifier.height(6.dp))
        // Long steps fold to two lines; a tap opens the whole text (and folds it again).
        var expanded by remember(step.id) { mutableStateOf(false) }
        var clipped by remember(step.id) { mutableStateOf(false) }
        val lines = if (expanded) Int.MAX_VALUE else 2
        Column(Modifier.clickable(enabled = clipped || expanded, onClickLabel = stringResource(R.string.show_tap_more)) { expanded = !expanded }) {
            Text(step.title ?: step.instruction, style = type.titleMedium.copy(shadow = OnCamera), color = AndaazColors.Text,
                maxLines = lines, overflow = TextOverflow.Ellipsis, onTextLayout = { if (it.hasVisualOverflow) clipped = true })
            if (step.title != null) {
                Text(step.instruction, style = type.bodySmall.copy(shadow = OnCamera), color = AndaazColors.Text.copy(alpha = 0.92f),
                    maxLines = lines, overflow = TextOverflow.Ellipsis, onTextLayout = { if (it.hasVisualOverflow) clipped = true })
            }
            if (clipped && !expanded) {
                Text(stringResource(R.string.show_tap_more), style = type.labelSmall.copy(shadow = OnCamera), color = AndaazColors.Ov)
            }
        }
        if (step.needs.isNotEmpty()) {
            Spacer(Modifier.height(8.dp))
            Needs(step)
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            val limit = step.maxS ?: step.expectedS
            if (limit != null) {
                val frac = (live.stepElapsedMs / (limit * 1000)).toFloat()
                ChaiCup(frac, Modifier.size(18.dp, 20.dp))
                Spacer(Modifier.width(6.dp))
                Text(clock(live.stepElapsedMs), style = type.labelLarge.copy(shadow = OnCamera),
                    color = if (frac > 1f) AndaazColors.Rec else AndaazColors.Text)
                Spacer(Modifier.width(6.dp))
                Text(stringResource(R.string.mom_time, approx(step.expectedS ?: limit).removePrefix("~")),
                    style = type.labelSmall.copy(shadow = OnCamera), color = AndaazColors.Text.copy(alpha = 0.88f))
                Spacer(Modifier.width(14.dp))
            }
            Box(Modifier.size(6.dp).clip(CircleShape).background(if (cameraOn) AndaazColors.Ok else AndaazColors.Idle))
            Spacer(Modifier.width(6.dp))
            Text(status ?: stringResource(if (cameraOn) R.string.camera_on else R.string.on_device),
                style = type.labelSmall.copy(shadow = OnCamera), color = AndaazColors.Text.copy(alpha = 0.88f),
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

/**
 * What this step uses, as chips the cook taps once it's at hand. The camera can't tell every ingredient
 * apart, so this is the hand check; it never blocks Next.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Needs(step: app.andaaz.data.Step) {
    val got = remember(step.id) { mutableStateListOf<String>() }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        step.needs.forEach { need ->
            val on = need.ingredientId in got
            val label = listOfNotNull(need.name, need.amount).joinToString(" · ")
            Row(
                Modifier.heightIn(min = 44.dp).clip(CircleShape)
                    .background(if (on) AndaazColors.Pri else Color.Black.copy(alpha = 0.55f))
                    .border(1.dp, if (on) AndaazColors.Pri else Color.White.copy(alpha = 0.35f), CircleShape)
                    .toggleable(value = on, role = Role.Checkbox) { if (on) got -= need.ingredientId else got += need.ingredientId }
                    .padding(horizontal = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (on) {
                    Icon(Icons.Filled.Check, null, tint = AndaazColors.OnPri, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(6.dp))
                }
                Text(label, style = MaterialTheme.typography.labelMedium, color = if (on) AndaazColors.OnPri else AndaazColors.Text)
            }
        }
    }
}

/** Mom's still for this step: a small framed photo with a tiny play button for her video. */
@Composable
private fun MomStill(image: ImageBitmap, canPlay: Boolean, onPlay: () -> Unit, onTap: () -> Unit) {
    Box(
        Modifier.width(150.dp).aspectRatio(image.width.toFloat() / image.height.coerceAtLeast(1)).clip(RoundedCornerShape(14.dp))
            .border(1.5.dp, Color.White.copy(alpha = 0.85f), RoundedCornerShape(14.dp)).clickable(onClick = onTap),
    ) {
        Image(image, contentDescription = "Mom at this step", contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        Text(stringResource(R.string.mom), style = MaterialTheme.typography.labelSmall, color = AndaazColors.Text,
            modifier = Modifier.align(Alignment.BottomStart).padding(6.dp).clip(CircleShape)
                .background(Color.Black.copy(alpha = 0.55f)).padding(horizontal = 8.dp, vertical = 2.dp))
        if (canPlay) {
            Box(
                Modifier.align(Alignment.BottomEnd).padding(4.dp).size(36.dp).clip(CircleShape).clickable(onClick = onPlay)
                    .semantics { contentDescription = "Play mom's video" },
                contentAlignment = Alignment.Center,
            ) {
                Box(Modifier.size(26.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.6f)), contentAlignment = Alignment.Center) {
                    Icon(Icons.Filled.PlayArrow, null, tint = AndaazColors.Text, modifier = Modifier.size(16.dp))
                }
            }
        }
    }
}

/** Mom's video for this step, only when asked: plays her t range above the controls, closes at the end or on X. */
@Composable
private fun MomClip(url: String, startMs: Long, endMs: Long?, onClose: () -> Unit) {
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
    Box(
        Modifier.padding(horizontal = 16.dp, vertical = 8.dp).fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(16.dp))
            .background(Color.Black),
        contentAlignment = Alignment.Center,
    ) {
        if (failed) {
            Text(stringResource(R.string.moms_clip_failed), style = MaterialTheme.typography.bodySmall, color = AndaazColors.Sub)
        } else {
            AndroidView(factory = {
                PlayerView(it).apply { this.player = player; useController = false; resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT }
            }, modifier = Modifier.fillMaxSize())
        }
        Row(Modifier.align(Alignment.TopEnd).padding(6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            SmallRound(Icons.Filled.Replay, stringResource(R.string.replay)) { player.seekTo(0); player.play() }
            SmallRound(Icons.Filled.Close, stringResource(R.string.close), onClose)
        }
    }
}

@Composable
private fun SmallRound(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit) {
    Box(Modifier.size(36.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.55f)).clickable(onClick = onClick)
        .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Icon(icon, null, tint = AndaazColors.Text, modifier = Modifier.size(18.dp))
    }
}

/** A gentle nudge: two lines on a light pill, above the controls. */
@Composable
private fun Toast(text: String) {
    Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp), contentAlignment = Alignment.Center) {
        Text(
            text, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Text, maxLines = 4, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.clip(RoundedCornerShape(16.dp)).background(Color.Black.copy(alpha = 0.6f))
                .padding(horizontal = 14.dp, vertical = 8.dp),
        )
    }
}

/** warn and urgent: what happened, mom's reference, one fix; buttons work by voice too. Compact so the pan stays visible. */
@Composable
private fun InterventionSheet(iv: Intervention, onMomClip: () -> Unit, onOkay: () -> Unit) {
    val urgent = iv.severity == Severity.Urgent
    Column(
        Modifier.padding(horizontal = 12.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp))
            .background(if (urgent) AndaazColors.Rec else Color.Black.copy(alpha = 0.78f)).padding(14.dp),
    ) {
        Text(iv.text, style = MaterialTheme.typography.titleMedium, color = if (urgent) AndaazColors.Bg else AndaazColors.Text,
            maxLines = 3, overflow = TextOverflow.Ellipsis)
        iv.refImageUrl?.let { url ->
            Spacer(Modifier.height(8.dp))
            Box {
                FramePicture(url, Modifier.fillMaxWidth().height(96.dp), corner = 12.dp)
                if (iv.refIsIllustration) Chip(stringResource(R.string.illustration), Modifier.padding(6.dp))
            }
        }
        Spacer(Modifier.height(10.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            if (iv.offerMomClip) TextAction(stringResource(R.string.moms_clip), onMomClip)
            Spacer(Modifier.weight(1f))
            Text(stringResource(R.string.okay), style = MaterialTheme.typography.labelLarge,
                color = if (urgent) AndaazColors.Rec else AndaazColors.OnPri,
                modifier = Modifier.clip(CircleShape).background(if (urgent) AndaazColors.Bg else AndaazColors.Pri)
                    .clickable(onClick = onOkay).padding(horizontal = 22.dp, vertical = 10.dp))
        }
    }
}

/** What the mic just heard, one small line. */
@Composable
private fun HeardLine(heard: String) {
    Box(Modifier.fillMaxWidth().padding(vertical = 4.dp), contentAlignment = Alignment.Center) {
        Row(
            Modifier.clip(CircleShape).background(Color.Black.copy(alpha = 0.5f)).padding(horizontal = 12.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Filled.Mic, null, tint = AndaazColors.Pri, modifier = Modifier.size(14.dp))
            Spacer(Modifier.width(6.dp))
            Text("\u201C$heard\u201D", style = MaterialTheme.typography.labelMedium, color = AndaazColors.Text,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** Bottom fade with back · pause · next; a running timer sits just above, only while it runs. */
@Composable
private fun Controls(live: LiveCook, timer: String?, onCommand: (Command) -> Unit) {
    Column(
        Modifier.fillMaxWidth()
            .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = 0.6f))))
            .padding(top = 20.dp, bottom = 14.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (timer != null) {
            Text("\u23F1 $timer", style = MaterialTheme.typography.labelLarge.copy(shadow = OnCamera), color = AndaazColors.Text)
            Spacer(Modifier.height(10.dp))
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
            val glass = Color.White.copy(alpha = 0.14f)
            RoundIcon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), enabled = live.index > 0, size = 48.dp, container = glass) { onCommand(Command.Back) }
            RoundIcon(Icons.Filled.Pause, stringResource(R.string.pause), size = 48.dp, container = glass) { onCommand(Command.Pause) }
            RoundIcon(Icons.AutoMirrored.Filled.ArrowForward, stringResource(R.string.next), size = 58.dp,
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
