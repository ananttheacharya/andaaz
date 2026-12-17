package app.andaaz.voice

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import java.util.Locale

/**
 * Hold-to-talk recogniser for answers outside recording (dish name, follow-up questions).
 * During recording mom just talks: her answers are in the video's audio and transcribed server-side.
 * Replace with an upload of the audio to POST /recipes/{id}/answers (audio_s3) once the API exists;
 * on-device recognition is only a convenience for showing what was heard.
 */
class VoiceInput(context: Context, private val locale: Locale = Locale.getDefault()) {
    private val recognizer: SpeechRecognizer? =
        if (SpeechRecognizer.isRecognitionAvailable(context)) SpeechRecognizer.createSpeechRecognizer(context) else null

    val available: Boolean get() = recognizer != null

    fun start(onPartial: (String) -> Unit, onResult: (String?) -> Unit, onSpeaking: (Boolean) -> Unit = {}) {
        val r = recognizer ?: run { onResult(null); return }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onResults(results: Bundle?) =
                onResult(results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull())
            override fun onPartialResults(partial: Bundle?) {
                partial?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let(onPartial)
            }
            override fun onError(error: Int) { onSpeaking(false); onResult(null) }
            override fun onReadyForSpeech(params: Bundle?) = Unit
            override fun onBeginningOfSpeech() = onSpeaking(true)
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onEndOfSpeech() = onSpeaking(false)
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, locale.toLanguageTag())
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        }
        r.startListening(intent)
    }

    fun stop() { recognizer?.stopListening() }
    /** Stops without delivering a result (the app is about to speak and must not hear itself). */
    fun cancel() { recognizer?.cancel() }
    fun destroy() { recognizer?.destroy() }
}

@Composable
fun rememberVoiceInput(): VoiceInput {
    val context = LocalContext.current
    val input = remember { VoiceInput(context) }
    DisposableEffect(input) { onDispose { input.destroy() } }
    return input
}
