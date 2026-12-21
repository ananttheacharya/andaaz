package app.andaaz.ui.components

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.data.AndaazRepository
import app.andaaz.ui.theme.AndaazColors
import kotlinx.coroutines.launch
import java.net.URLEncoder

/**
 * "Share recipe" for the owner: makes (or reuses) the recipe's link, then offers WhatsApp, copy, any other app,
 * and turning the link off. Whoever opens the link can sign up and cook it (docs/share-links.md).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ShareRecipeButton(recipeId: String, title: String, repository: AndaazRepository, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var link by remember { mutableStateOf<String?>(null) }
    var stopping by remember { mutableStateOf(false) } // "Stop sharing" sent: the old link must not go out meanwhile
    val failed = stringResource(R.string.share_failed)
    Pill(stringResource(if (busy) R.string.share_making else R.string.share_recipe), onClick = {
        if (!busy) {
            busy = true
            scope.launch {
                link = repository.share(recipeId)
                busy = false
                if (link == null) Toast.makeText(context, failed, Toast.LENGTH_SHORT).show()
            }
        }
    }, modifier = modifier.fillMaxWidth(), icon = Icons.Filled.Share, filled = false, height = 48.dp)

    val url = link ?: return
    val text = context.getString(R.string.share_text, title, url)
    ModalBottomSheet(onDismissRequest = { if (!stopping) link = null }, containerColor = AndaazColors.Bg) {
        Column(Modifier.padding(start = 22.dp, end = 22.dp, bottom = 28.dp).alpha(if (stopping) 0.45f else 1f)) {
            Text(stringResource(R.string.share_sheet_title, title), color = AndaazColors.Text,
                style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.SemiBold))
            Text(stringResource(R.string.share_sheet_note), color = AndaazColors.Sub, style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(top = 6.dp))
            Text(url, color = AndaazColors.Accent, style = MaterialTheme.typography.bodySmall, maxLines = 1,
                modifier = Modifier.padding(top = 14.dp).fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(AndaazColors.Chip)
                    .padding(horizontal = 12.dp, vertical = 10.dp))
            Spacer(Modifier.height(16.dp))
            Pill(stringResource(R.string.share_whatsapp), onClick = { if (!stopping) { sendOnWhatsApp(context, text); link = null } },
                modifier = Modifier.fillMaxWidth(), icon = Icons.AutoMirrored.Filled.Send, container = WhatsAppGreen,
                content = androidx.compose.ui.graphics.Color.White, height = 52.dp)
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Pill(stringResource(R.string.share_copy), onClick = copy@{
                    if (stopping) return@copy
                    val clip = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                    clip.setPrimaryClip(ClipData.newPlainText(title, url))
                    Toast.makeText(context, R.string.share_copied, Toast.LENGTH_SHORT).show()
                }, modifier = Modifier.weight(1f), icon = Icons.Filled.ContentCopy, filled = false, height = 48.dp)
                Pill(stringResource(R.string.share_more), onClick = more@{
                    if (stopping) return@more
                    context.startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), null))
                    link = null
                }, modifier = Modifier.weight(1f), icon = Icons.Filled.Share, filled = false, height = 48.dp)
            }
            Spacer(Modifier.height(6.dp))
            TextAction(stringResource(R.string.share_stop), {
                if (!stopping) {
                    stopping = true
                    scope.launch {
                        val off = repository.stopSharing(recipeId)
                        stopping = false // failure: everything works again; success: the sheet closes
                        Toast.makeText(context, if (off) R.string.share_stopped else R.string.share_failed, Toast.LENGTH_LONG).show()
                        if (off) link = null
                    }
                }
            }, Modifier.fillMaxWidth())
        }
    }
}

private val WhatsAppGreen = androidx.compose.ui.graphics.Color(0xFF1FA855)

/** WhatsApp's own chat picker when it's installed (normal or Business), else wa.me in the browser. */
private fun sendOnWhatsApp(context: Context, text: String) {
    for (pkg in listOf("com.whatsapp", "com.whatsapp.w4b")) {
        try {
            context.startActivity(Intent(Intent.ACTION_SEND).setType("text/plain").setPackage(pkg).putExtra(Intent.EXTRA_TEXT, text))
            return
        } catch (e: ActivityNotFoundException) { // not installed: try the next
        }
    }
    runCatching {
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://wa.me/?text=" + URLEncoder.encode(text, "UTF-8"))))
    }
}
