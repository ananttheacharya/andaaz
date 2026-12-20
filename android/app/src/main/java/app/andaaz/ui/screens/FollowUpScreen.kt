package app.andaaz.ui.screens

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import android.util.Log
import app.andaaz.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import app.andaaz.data.FollowUpQuestion
import app.andaaz.ui.components.ChoiceGrid
import app.andaaz.ui.components.ClipDialog
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.HoldToTalk
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import app.andaaz.voice.VoiceInput

/**
 * One question per screen: a large still of the moment, the question spoken in her language,
 * a hold-to-talk button, and sometimes 2–4 choices to tap. Tapping the picture plays the ±4 s clip.
 */
@Composable
fun FollowUpScreen(
    questions: List<FollowUpQuestion>,
    speaker: Speaker,
    voice: VoiceInput,
    voiceLines: suspend () -> Map<String, String> = { emptyMap() },
    onAnswer: (questionId: String, transcript: String?, optionId: String?) -> Unit,
    onFinished: () -> Unit,
) {
    var index by remember { mutableIntStateOf(0) }
    var playing by remember { mutableStateOf<FollowUpQuestion?>(null) }
    if (questions.isEmpty() || index > questions.lastIndex) {
        LaunchedEffect(Unit) { onFinished() }
        return
    }
    val q = questions[index]
    val spoken = q.questionNative ?: q.question
    // Kajal (Polly) reads the question when the server has it; first render can be slow, so don't wait long.
    val lines by produceState<Map<String, String>?>(null) { value = withTimeoutOrNull(5_000) { voiceLines() } ?: emptyMap() }
    LaunchedEffect(q.id, lines != null) {
        val l = lines ?: return@LaunchedEffect
        l["question:${q.id}"]?.let { speaker.play(it, spoken) } ?: speaker.speak(spoken)
    }
    val still by produceState<Any?>(q.frame, q.id) { if (value == null) value = frameAt(q.clip, q.t) }
    fun next() { index++ }

    Column(Modifier.fillMaxSize().padding(horizontal = 20.dp, vertical = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(R.string.question_counter, index + 1, questions.size),
            style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
        Spacer(Modifier.height(12.dp))
        FramePicture(
            model = still,
            modifier = Modifier.fillMaxWidth().aspectRatio(4f / 3f),
            corner = 24.dp,
            onClick = q.clip?.let { { playing = q } },
        )
        Spacer(Modifier.height(20.dp))
        Text(spoken, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text, textAlign = TextAlign.Center)
        if (q.questionNative != null) {
            Spacer(Modifier.height(6.dp))
            Text(q.question, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, textAlign = TextAlign.Center)
        }
        Spacer(Modifier.weight(1f))
        if (q.options.isNotEmpty()) {
            ChoiceGrid(q.options.map { it.label }, pictures = q.options.map { it.picture },
                onPick = { i -> onAnswer(q.id, null, q.options[i].id); next() })
            Spacer(Modifier.height(20.dp))
        }
        HoldToTalk(voice, label = stringResource(R.string.hold_and_answer),
            onResult = { heard -> if (!heard.isNullOrBlank()) { onAnswer(q.id, heard, null); next() } })
        Spacer(Modifier.height(12.dp))
    }

    playing?.let { p ->
        val atMs = p.t?.let { (it * 1000).toLong() }
        ClipDialog(p.clip!!, onClose = { playing = null }, startMs = atMs?.let { (it - 4000).coerceAtLeast(0) }, endMs = atMs?.plus(4000))
    }
}

/** The video frame at [t] seconds, for a question that has no picture of its own. Null if it can't be read. */
private suspend fun frameAt(url: String?, t: Double?): Bitmap? {
    if (url == null || t == null) return null
    return withContext(Dispatchers.IO) {
        val r = MediaMetadataRetriever()
        try {
            if (url.startsWith("/")) r.setDataSource(url) else r.setDataSource(url, emptyMap())
            r.getFrameAtTime((t * 1_000_000).toLong(), MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
        } catch (e: Exception) {
            Log.w("FollowUp", "no frame at $t s", e)
            null
        } finally {
            r.release()
        }
    }
}
