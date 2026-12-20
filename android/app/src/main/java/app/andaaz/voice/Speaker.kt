package app.andaaz.voice

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import java.util.Locale
import java.util.UUID

/**
 * Speaks prompts in mom's language. On-device TextToSpeech for now; swap for Polly audio_url
 * (or pre-recorded clips for languages Polly cannot voice, see docs/mom-ux.md) when the API exists.
 */
class Speaker(context: Context) {
    private var ready = false
    private val pending = mutableListOf<Pair<String, (() -> Unit)?>>()
    private val callbacks = mutableMapOf<String, () -> Unit>()
    private var player: MediaPlayer? = null
    private var english: Voice? = null
    private var hindi: Voice? = null

    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status ->
        ready = status == TextToSpeech.SUCCESS
        if (ready) {
            // The phone's default may be en-GB; recipes need an Indian voice. Best installed en-IN / hi-IN voice wins.
            tts.language = Locale("en", "IN")
            english = best("en"); hindi = best("hi")
            tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(id: String?) = Unit
                override fun onDone(id: String?) { id?.let { callbacks.remove(it)?.invoke() } }
                @Deprecated("Deprecated in Java")
                override fun onError(id: String?) { id?.let { callbacks.remove(it)?.invoke() } }
            })
            pending.forEach { (text, done) -> speak(text, done) }
            pending.clear()
        }
    }

    /** Speaks [text], replacing anything already playing. [onDone] runs on a background thread. */
    fun speak(text: String, onDone: (() -> Unit)? = null) {
        stopClip()
        if (!ready) { pending += text to onDone; return }
        (if (text.any { it in '\u0900'..'\u097F' }) hindi else english)?.let { tts.voice = it }
        val id = UUID.randomUUID().toString()
        onDone?.let { callbacks[id] = it }
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, id)
    }

    private fun best(lang: String): Voice? = runCatching { tts.voices }.getOrNull().orEmpty()
        .filter { it.locale.language == lang && it.locale.country == "IN" &&
            TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features }
        .maxByOrNull { it.quality }

    /** Plays a recorded line (Polly mp3) by URL; if it can't play, speaks [fallback] on-device instead. */
    fun play(url: String, fallback: String, onDone: (() -> Unit)? = null) {
        tts.stop(); stopClip()
        val mp = MediaPlayer()
        player = mp
        fun fail() { if (player === mp) { mp.release(); player = null; speak(fallback, onDone) } }
        mp.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
        mp.setOnPreparedListener { it.start() }
        mp.setOnCompletionListener { if (player === mp) { mp.release(); player = null }; onDone?.invoke() }
        mp.setOnErrorListener { _, _, _ -> fail(); true }
        try { mp.setDataSource(url); mp.prepareAsync() } catch (e: Exception) { fail() }
    }

    private fun stopClip() { player?.release(); player = null }

    fun stop() { tts.stop(); stopClip() }
    fun shutdown() { stopClip(); tts.shutdown() }
}

@Composable
fun rememberSpeaker(): Speaker {
    val context = LocalContext.current
    val speaker = remember { Speaker(context) }
    DisposableEffect(speaker) { onDispose { speaker.shutdown() } }
    return speaker
}
