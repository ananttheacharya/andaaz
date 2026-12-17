package app.andaaz.ui.screens

import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ContentPaste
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker

/** First http(s) link in shared or copied text ("Watch this! https://youtu.be/…" -> the link). */
fun findLink(text: CharSequence?): String? = text?.let { Regex("https?://\\S+").find(it)?.value }

/** A YouTube/Instagram video or a recipe website. No typing: the link comes from the clipboard or a share. */
@Composable
fun LinkScreen(speaker: Speaker, initial: String?, onNext: (String) -> Unit) {
    val context = LocalContext.current
    fun clipboardLink() = findLink(
        context.getSystemService(ClipboardManager::class.java).primaryClip?.getItemAt(0)?.coerceToText(context),
    )
    var link by remember { mutableStateOf(initial ?: clipboardLink()) }
    val prompt = stringResource(R.string.link_body)
    LaunchedEffect(Unit) { speaker.speak(prompt) }

    Column(
        Modifier.fillMaxSize().padding(horizontal = 22.dp, vertical = 20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(stringResource(R.string.link_title), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text, textAlign = TextAlign.Center)
        Spacer(Modifier.height(12.dp))
        Text(prompt, style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub, textAlign = TextAlign.Center)
        Spacer(Modifier.height(24.dp))
        Box(
            Modifier.fillMaxWidth().heightIn(min = 120.dp).clip(RoundedCornerShape(24.dp)).background(AndaazColors.Surf).padding(20.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                link ?: stringResource(R.string.link_none),
                style = MaterialTheme.typography.titleMedium,
                color = if (link != null) AndaazColors.Text else AndaazColors.Sub,
                textAlign = TextAlign.Center,
            )
        }
        Spacer(Modifier.weight(1f))
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            BigButton(
                text = stringResource(R.string.link_paste),
                onClick = { link = clipboardLink() ?: link },
                icon = Icons.Filled.ContentPaste,
                container = if (link == null) AndaazColors.Pri else AndaazColors.Surf,
                content = if (link == null) AndaazColors.OnPri else AndaazColors.Text,
            )
            if (link != null) BigButton(text = stringResource(R.string.next), onClick = { onNext(link!!) })
        }
    }
}

/** Copies a picked or shared video into app storage, so it survives until the upload finishes. */
fun copyVideo(context: Context, uri: android.net.Uri): java.io.File =
    java.io.File(context.filesDir, "upload_${System.currentTimeMillis()}.mp4").also { f ->
        (context.contentResolver.openInputStream(uri) ?: error("cannot open $uri")).use { input ->
            f.outputStream().use { input.copyTo(it) }
        }
    }
