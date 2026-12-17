package app.andaaz.ui.components

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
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
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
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
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import app.andaaz.R
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.VoiceInput
import coil.compose.AsyncImage

/** The one big action on a screen. At least 72 dp tall so it works with a floury thumb. */
@Composable
fun BigButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    container: Color = AndaazColors.Amber,
    content: Color = AndaazColors.Ink,
    enabled: Boolean = true,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.fillMaxWidth().heightIn(min = 72.dp),
        shape = RoundedCornerShape(24.dp),
        colors = ButtonDefaults.buttonColors(containerColor = container, contentColor = content),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(30.dp))
            Spacer(Modifier.width(12.dp))
        }
        Text(text, style = MaterialTheme.typography.labelLarge)
    }
}

/** A quieter secondary action (Skip, Keep recording). */
@Composable
fun QuietButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, icon: ImageVector? = null) {
    Button(
        onClick = onClick,
        modifier = modifier.heightIn(min = 56.dp),
        shape = RoundedCornerShape(20.dp),
        colors = ButtonDefaults.buttonColors(containerColor = AndaazColors.BeigeDeep, contentColor = AndaazColors.Umber),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(26.dp))
            Spacer(Modifier.width(12.dp))
        }
        Text(text, style = MaterialTheme.typography.titleMedium)
    }
}

/**
 * A frame or photo from the recording. Shows a warm placeholder until the API serves real assets.
 * If [onClick] is set, a play badge hints that tapping plays the moment.
 */
@Composable
fun FramePicture(model: Any?, modifier: Modifier = Modifier, onClick: (() -> Unit)? = null) {
    Box(
        modifier
            .clip(RoundedCornerShape(24.dp))
            .background(AndaazColors.BeigeDeep)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier),
        contentAlignment = Alignment.Center,
    ) {
        if (model != null) {
            AsyncImage(model = model, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        } else {
            Icon(Icons.Outlined.Image, contentDescription = null, tint = AndaazColors.UmberSoft, modifier = Modifier.size(64.dp))
        }
        if (onClick != null) {
            Box(
                Modifier.align(Alignment.BottomEnd).padding(14.dp).size(52.dp).clip(CircleShape)
                    .background(AndaazColors.Ink.copy(alpha = 0.6f)),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Filled.PlayArrow, contentDescription = null, tint = Color.White, modifier = Modifier.size(32.dp)) }
        }
    }
}

/**
 * Hold to speak, release to finish. The only way mom answers outside the recording.
 * [onResult] gets the transcript, or null if nothing was understood.
 */
@Composable
fun HoldToTalk(voice: VoiceInput, onResult: (String?) -> Unit, modifier: Modifier = Modifier) {
    var listening by remember { mutableStateOf(false) }
    var heard by remember { mutableStateOf("") }
    val pulse by rememberInfiniteTransition(label = "pulse").animateFloat(
        initialValue = 1f, targetValue = 1.12f,
        animationSpec = infiniteRepeatable(tween(600), RepeatMode.Reverse), label = "pulse",
    )
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Box(
            Modifier
                .size(132.dp)
                .scale(if (listening) pulse else 1f)
                .clip(CircleShape)
                .background(if (listening) AndaazColors.Chili else AndaazColors.Amber)
                .pointerInput(Unit) {
                    detectTapGestures(onPress = {
                        heard = ""
                        listening = true
                        voice.start(onPartial = { heard = it }, onResult = { listening = false; onResult(it) })
                        tryAwaitRelease()
                        voice.stop()
                    })
                },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Filled.Mic, contentDescription = stringResource(R.string.hold_to_talk), tint = AndaazColors.Ink, modifier = Modifier.size(64.dp)) }
        Spacer(Modifier.height(12.dp))
        Text(
            text = when {
                listening && heard.isNotBlank() -> heard
                listening -> stringResource(R.string.listening)
                else -> stringResource(R.string.hold_to_talk)
            },
            style = MaterialTheme.typography.titleMedium,
            color = AndaazColors.Umber,
            textAlign = TextAlign.Center,
        )
    }
}

/** Large tappable choices, e.g. servings or "which bowl was this?" photos. */
@Composable
fun ChoiceRow(labels: List<String>, onPick: (Int) -> Unit, modifier: Modifier = Modifier) {
    Row(modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        labels.forEachIndexed { i, label ->
            Box(
                Modifier.weight(1f).height(72.dp).clip(RoundedCornerShape(20.dp))
                    .background(AndaazColors.BeigeDeep).clickable { onPick(i) },
                contentAlignment = Alignment.Center,
            ) { Text(label, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Umber) }
        }
    }
}

/** Asks once for camera + microphone, then shows [content]. */
@Composable
fun PermissionGate(content: @Composable () -> Unit) {
    val context = LocalContext.current
    val perms = arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
    fun granted() = perms.all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
    var ok by remember { mutableStateOf(granted()) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { ok = granted() }
    LaunchedEffect(Unit) { if (!ok) launcher.launch(perms) }
    if (ok) content() else {
        Column(
            Modifier.fillMaxSize().padding(32.dp),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(stringResource(R.string.permission_needed), style = MaterialTheme.typography.titleLarge, textAlign = TextAlign.Center)
            Spacer(Modifier.height(24.dp))
            BigButton(stringResource(R.string.allow), onClick = { launcher.launch(perms) })
        }
    }
}
