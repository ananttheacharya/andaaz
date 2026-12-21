package app.andaaz.ui.components

import android.Manifest
import androidx.compose.material.icons.filled.AccountCircle
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import app.andaaz.R
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.VoiceInput
import coil.compose.AsyncImage

/** A screen below a home: the standard back arrow on top, [content] under it. */
@Composable
fun BackBar(onBack: () -> Unit, content: @Composable () -> Unit) {
    Column(Modifier.fillMaxSize()) {
        IconButton(onClick = onBack, modifier = Modifier.padding(start = 4.dp, top = 4.dp).size(48.dp)) {
            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.back), tint = AndaazColors.Text)
        }
        Box(Modifier.weight(1f)) { content() }
    }
}

/** The one saffron action on a screen. A full-width pill, at least 64 dp tall for a floury thumb. */
@Composable
fun BigButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    container: Color = AndaazColors.Pri,
    content: Color = AndaazColors.OnPri,
    enabled: Boolean = true,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.fillMaxWidth().heightIn(min = 64.dp),
        shape = CircleShape,
        colors = ButtonDefaults.buttonColors(
            containerColor = container, contentColor = content,
            disabledContainerColor = AndaazColors.Surf, disabledContentColor = AndaazColors.Idle,
        ),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(26.dp))
            Spacer(Modifier.width(10.dp))
        }
        Text(text, style = MaterialTheme.typography.labelLarge)
    }
}

/** A secondary action on a dark surface (Video, Link, Mom's clip). */
@Composable
fun QuietButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, icon: ImageVector? = null) {
    Button(
        onClick = onClick,
        modifier = modifier.heightIn(min = 52.dp),
        shape = CircleShape,
        colors = ButtonDefaults.buttonColors(containerColor = AndaazColors.Surf, contentColor = AndaazColors.Text),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(22.dp))
            Spacer(Modifier.width(8.dp))
        }
        Text(text, style = MaterialTheme.typography.titleMedium)
    }
}

/** Plain text action for the least important choice (Skip). Still a 48 dp target. */
@Composable
fun TextAction(text: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Box(
        modifier.heightIn(min = 48.dp).clip(CircleShape).clickable(onClick = onClick).padding(horizontal = 20.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Sub) }
}

/** Small saffron-on-brown status chip ("2 quick questions", "Offline"). */
@Composable
fun Chip(text: String, modifier: Modifier = Modifier, container: Color = AndaazColors.Chip, content: Color = AndaazColors.OnChip) {
    Text(
        text, style = MaterialTheme.typography.labelMedium, color = content,
        modifier = modifier.clip(CircleShape).background(container).padding(horizontal = 12.dp, vertical = 5.dp),
    )
}

/**
 * A frame or photo from the recording, with a quiet placeholder until the API serves real assets.
 * If [onClick] is set, a play badge hints that tapping plays the moment.
 */
@Composable
fun FramePicture(model: Any?, modifier: Modifier = Modifier, corner: Dp = 20.dp, onClick: (() -> Unit)? = null) {
    Box(
        modifier
            .clip(RoundedCornerShape(corner))
            .background(AndaazColors.Chip)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier),
        contentAlignment = Alignment.Center,
    ) {
        if (model != null) {
            AsyncImage(model = model, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        } else {
            Icon(Icons.Outlined.Image, contentDescription = null, tint = AndaazColors.Sub.copy(alpha = 0.5f), modifier = Modifier.size(36.dp))
        }
        if (onClick != null) {
            Box(
                Modifier.align(Alignment.BottomStart).padding(12.dp).size(44.dp).clip(CircleShape)
                    .background(AndaazColors.Bg.copy(alpha = 0.7f)),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Filled.PlayArrow, contentDescription = null, tint = AndaazColors.Text, modifier = Modifier.size(28.dp)) }
        }
    }
}

/** Home's record button: a white ring around a red dot, like a studio recorder. */
@Composable
fun RecordRing(label: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Box(
        modifier.size(96.dp).clip(CircleShape).border(5.dp, AndaazColors.Text, CircleShape)
            .clickable(onClick = onClick).semantics { contentDescription = label; role = Role.Button },
        contentAlignment = Alignment.Center,
    ) { Box(Modifier.size(70.dp).clip(CircleShape).background(AndaazColors.Rec)) }
}

/** Stop while recording: the same ring around a red rounded square. */
@Composable
fun StopRing(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    Box(
        modifier.size(84.dp).clip(CircleShape).border(5.dp, AndaazColors.Text, CircleShape)
            .clickable(enabled = enabled, onClick = onClick).semantics { contentDescription = label; role = Role.Button },
        contentAlignment = Alignment.Center,
    ) { Box(Modifier.size(34.dp).clip(RoundedCornerShape(8.dp)).background(AndaazColors.Rec)) }
}

/** A live voice meter: one bar per recent level (0..1), newest on the right; the centre bars are saffron. */
@Composable
fun Waveform(levels: List<Float>, modifier: Modifier = Modifier) {
    Row(modifier.height(44.dp), horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
        levels.forEachIndexed { i, v ->
            val centre = i in levels.size / 4 until levels.size - levels.size / 4
            Box(
                Modifier.width(5.dp).fillMaxHeight(0.12f + 0.88f * v.coerceIn(0f, 1f)).clip(CircleShape)
                    .background(if (centre) AndaazColors.Pri else AndaazColors.Idle),
            )
        }
    }
}

/**
 * Hold to speak, release to finish. The only way mom answers outside the recording.
 * [onResult] gets the transcript, or null if nothing was understood.
 */
@Composable
fun HoldToTalk(voice: VoiceInput, onResult: (String?) -> Unit, modifier: Modifier = Modifier, label: String? = null) {
    var listening by remember { mutableStateOf(false) }
    var heard by remember { mutableStateOf("") }
    // pointerInput(Unit) keeps its first lambda: read the latest onResult, or every answer goes to question 1.
    val latestOnResult by rememberUpdatedState(onResult)
    val pulse by rememberInfiniteTransition(label = "pulse").animateFloat(
        initialValue = 1f, targetValue = 1.08f,
        animationSpec = infiniteRepeatable(tween(600), RepeatMode.Reverse), label = "pulse",
    )
    val idleLabel = label ?: stringResource(R.string.hold_to_talk)
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Box(
            Modifier
                .size(138.dp)
                .scale(if (listening) pulse else 1f)
                .clip(CircleShape)
                .background(if (listening) AndaazColors.Rec else AndaazColors.Pri)
                .semantics { contentDescription = idleLabel; role = Role.Button }
                .pointerInput(Unit) {
                    detectTapGestures(onPress = {
                        heard = ""
                        listening = true
                        voice.start(onPartial = { heard = it }, onResult = { listening = false; latestOnResult(it) })
                        tryAwaitRelease()
                        voice.stop()
                    })
                },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Filled.Mic, contentDescription = null, tint = AndaazColors.OnPri, modifier = Modifier.size(60.dp)) }
        Spacer(Modifier.height(14.dp))
        Text(
            text = when {
                listening && heard.isNotBlank() -> heard
                listening -> stringResource(R.string.listening)
                else -> idleLabel
            },
            style = MaterialTheme.typography.titleMedium,
            color = AndaazColors.Sub,
            textAlign = TextAlign.Center,
        )
    }
}

/** Large tappable choices in a 2-column grid (servings, "which bowl was this?"). */
@Composable
fun ChoiceGrid(labels: List<String>, onPick: (Int) -> Unit, modifier: Modifier = Modifier, pictures: List<Any?> = emptyList()) {
    var picked by remember { mutableStateOf(-1) }
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        labels.indices.chunked(2).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                row.forEach { i ->
                    Column(
                        Modifier.weight(1f).clip(RoundedCornerShape(18.dp)).background(AndaazColors.Surf)
                            .border(2.dp, if (picked == i) AndaazColors.Accent else Color.Transparent, RoundedCornerShape(18.dp))
                            .clickable { picked = i; onPick(i) }.heightIn(min = 68.dp).padding(10.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        pictures.getOrNull(i)?.let { FramePicture(it, Modifier.fillMaxWidth().height(84.dp), corner = 12.dp); Spacer(Modifier.height(8.dp)) }
                        Text(labels[i], style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text, textAlign = TextAlign.Center)
                    }
                }
                if (row.size == 1) Spacer(Modifier.weight(1f))
            }
        }
    }
}

/** Asks once for camera + microphone, then shows [content]. */
@Composable
fun PermissionGate(message: String = stringResource(R.string.permission_needed), content: @Composable () -> Unit) {
    val context = LocalContext.current
    val perms = arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
    fun granted() = perms.all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
    var ok by remember { mutableStateOf(granted()) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { ok = granted() }
    LaunchedEffect(Unit) { if (!ok) launcher.launch(perms) }
    if (ok) content() else {
        Column(Modifier.fillMaxSize().padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.weight(1f))
            Text(message, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text, textAlign = TextAlign.Center)
            Spacer(Modifier.weight(1f))
            BigButton(stringResource(R.string.allow), onClick = { launcher.launch(perms) })
        }
    }
}

/** The round profile button at the top right of both home screens. */
@Composable
fun ProfileButton(onClick: () -> Unit, modifier: Modifier = Modifier) {
    androidx.compose.material3.IconButton(onClick = onClick, modifier = modifier.size(48.dp)) {
        // The account's photo once there is one, else the plain person icon.
        if (app.andaaz.ui.screens.AccountPhoto.file != null) app.andaaz.ui.screens.Avatar("", 36.dp)
        else Icon(androidx.compose.material.icons.Icons.Filled.AccountCircle,
            contentDescription = androidx.compose.ui.res.stringResource(app.andaaz.R.string.profile_title),
            tint = AndaazColors.Text, modifier = Modifier.size(34.dp))
    }
}

/** Who is signed in, and the way out. */
@Composable
fun ProfileDialog(email: String?, signedIn: Boolean, onSignOut: () -> Unit, onDismiss: () -> Unit) {
    val str = @Composable { id: Int -> androidx.compose.ui.res.stringResource(id) }
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = AndaazColors.Bg,
        icon = { Icon(androidx.compose.material.icons.Icons.Filled.AccountCircle, contentDescription = null, tint = AndaazColors.Accent, modifier = Modifier.size(56.dp)) },
        title = { Text(str(app.andaaz.R.string.profile_title), color = AndaazColors.Text) },
        text = {
            Column {
                // The email is only shown: a token without one still signs out.
                if (email != null) Text(str(app.andaaz.R.string.profile_signed_in_as), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
                Text(email ?: str(if (signedIn) app.andaaz.R.string.profile_signed_in else app.andaaz.R.string.profile_no_account),
                    style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text)
            }
        },
        confirmButton = { if (signedIn) BigButton(str(app.andaaz.R.string.sign_out), onSignOut) },
        dismissButton = { TextAction(str(app.andaaz.R.string.profile_close), onDismiss) },
    )
}
