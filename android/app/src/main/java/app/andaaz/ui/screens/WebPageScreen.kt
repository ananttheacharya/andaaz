package app.andaaz.ui.screens

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import app.andaaz.R
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.theme.AndaazColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.json.JSONTokener
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/** Largest page the server accepts (tools/api.py MAX_PAGE_BYTES). */
private const val MAX_PAGE_BYTES = 5_000_000

/**
 * The recipe page in an in-app browser. Many recipe sites refuse servers but open for a person, so
 * she looks at the page here and taps "Use this recipe": the app sends the page it is showing and the
 * server reads the recipe from that copy. She can scroll, close a cookie banner or follow a link first.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun WebPageScreen(url: String, onUse: (page: File, photo: File?, url: String) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var progress by remember { mutableIntStateOf(0) }
    var web by remember { mutableStateOf<WebView?>(null) }
    var canGoBack by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }

    BackHandler(enabled = canGoBack) { web?.goBack() }
    DisposableEffect(Unit) { onDispose { web?.destroy() } }

    Column(Modifier.fillMaxSize()) {
        if (progress < 100) LinearProgressIndicator(progress = { progress / 100f }, Modifier.fillMaxWidth())
        AndroidView(
            factory = { ctx ->
                WebView(ctx).apply {
                    settings.javaScriptEnabled = true // most recipe sites render the recipe with scripts
                    settings.domStorageEnabled = true
                    webViewClient = object : WebViewClient() { // links stay inside the app
                        override fun onPageStarted(view: WebView, u: String?, favicon: Bitmap?) { canGoBack = view.canGoBack() }
                        override fun onPageFinished(view: WebView, u: String?) { canGoBack = view.canGoBack() }
                    }
                    webChromeClient = object : WebChromeClient() {
                        override fun onProgressChanged(view: WebView, newProgress: Int) { progress = newProgress }
                    }
                    loadUrl(url)
                    web = this
                }
            },
            modifier = Modifier.weight(1f).fillMaxWidth(),
        )
        if (failed) {
            Text(
                stringResource(R.string.web_failed),
                style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
            )
        }
        BigButton(
            text = stringResource(if (busy) R.string.web_reading else R.string.web_use),
            onClick = click@{
                val view = web ?: return@click
                if (busy) return@click
                busy = true
                failed = false
                // The page as it is on screen now, after its scripts ran (recipe data included), and the
                // picture the site shares it with, which becomes the recipe's photo.
                view.evaluateJavascript(PAGE_JS) { result ->
                    val page = runCatching { JSONObject(JSONTokener(result).nextValue() as String) }.getOrNull()
                    val html = page?.optString("html").orEmpty()
                    if (html.isBlank()) { busy = false; failed = true; return@evaluateJavascript }
                    val image = page?.optString("image")?.takeIf { it.startsWith("http") }
                    val shownUrl = view.url ?: url
                    scope.launch {
                        val stamp = System.currentTimeMillis()
                        val (file, photo) = withContext(Dispatchers.IO) {
                            val bytes = html.toByteArray().let { if (it.size > MAX_PAGE_BYTES) it.copyOf(MAX_PAGE_BYTES) else it }
                            File(context.filesDir, "page_$stamp.html").apply { writeBytes(bytes) } to
                                image?.let { downloadImage(it, File(context.filesDir, "photo_$stamp.jpg")) }
                        }
                        onUse(file, photo, shownUrl)
                    }
                }
            },
            modifier = Modifier.fillMaxWidth().padding(16.dp),
        )
    }
}

private const val PAGE_JS = "JSON.stringify({html: document.documentElement.outerHTML, " +
    "image: (document.querySelector('meta[property=\"og:image\"]') || {}).content || null})"

/** The page's share picture, or null: a photo is nice to have, never worth failing the import. */
private fun downloadImage(link: String, dest: File): File? = runCatching {
    val conn = URL(link).openConnection() as HttpURLConnection
    conn.connectTimeout = 10_000
    conn.readTimeout = 15_000
    try {
        if (conn.responseCode != 200 || conn.contentType?.startsWith("image/") != true) return null
        conn.inputStream.use { input ->
            dest.outputStream().use { out ->
                val buf = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val n = input.read(buf).takeIf { it >= 0 } ?: break
                    total += n
                    if (total > MAX_PHOTO_BYTES) { dest.delete(); return null }
                    out.write(buf, 0, n)
                }
            }
        }
        dest
    } finally {
        conn.disconnect()
    }
}.getOrNull()

private const val MAX_PHOTO_BYTES = 8_000_000

private val VIDEO_HOSTS =listOf("youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch", "vimeo.com", "dailymotion.com")

/** Video links go to the server as before; anything else is a recipe page she opens here (same list as tools/api.py). */
fun isVideoLink(url: String): Boolean {
    val host = runCatching { java.net.URI(url).host?.lowercase() }.getOrNull() ?: return false
    return VIDEO_HOSTS.any { host == it || host.endsWith(".$it") } || url.lowercase().substringBefore('?').endsWith(".mp4")
}
