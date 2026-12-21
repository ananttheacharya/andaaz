package app.andaaz.voice

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/**
 * The learner's voice companion (server: tools/api.py /live/voice, engines Nova 2 Sonic or Gemini Live).
 *
 * Streams 16 kHz mono PCM16 from the mic (VOICE_COMMUNICATION + echo canceller, so it doesn't hear itself)
 * and plays the 24 kHz reply, flushing playback the moment the server says the cook interrupted. Callbacks run on
 * the main thread. If the server or every engine is unavailable, [Listener.onUnavailable] fires once and the
 * screen keeps using on-device speech.
 */
class LiveVoice(
    private val context: Context,
    private val baseUrl: String,
    private val listener: Listener,
    private val idToken: () -> String? = { null }, // blocking; called on OkHttp's thread, never logged
) {
    interface Listener {
        fun onReady(engine: String) {}
        fun onUnavailable(reason: String) {}
        fun onTranscript(role: String, text: String) {}
        fun onSpeaking(speaking: Boolean) {}
        fun onStep(index: Int) {}
        fun onTimer(seconds: Int, label: String) {}
        fun onShowMom() {}
    }

    @Volatile var ready = false; private set
    private val main = Handler(Looper.getMainLooper())
    private val http = OkHttpClient.Builder().pingInterval(20, TimeUnit.SECONDS).readTimeout(0, TimeUnit.MILLISECONDS)
        .addInterceptor { chain -> // the server checks this on the WebSocket handshake
            val token = idToken()
            chain.proceed(if (token == null) chain.request() else chain.request().newBuilder().header("Authorization", "Bearer $token").build())
        }.build()
    private var ws: WebSocket? = null
    private var record: AudioRecord? = null
    private var track: AudioTrack? = null
    private var aec: AcousticEchoCanceler? = null
    private var ns: NoiseSuppressor? = null
    @Volatile private var running = false
    @Volatile private var gaveUp = false
    @Volatile private var lastAudioMs = 0L
    private val playback = LinkedBlockingQueue<ByteArray>() // the socket thread never blocks on the speaker
    private val audio = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager

    fun start(recipeId: String, servings: Int?, step: Int, lang: String, engine: String) {
        val url = baseUrl.replaceFirst("http", "ws").trimEnd('/') + "/live/voice"
        ws = http.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                val start = JSONObject().put("type", "start").put("recipe_id", recipeId).put("step", step)
                    .put("lang", lang).put("engine", engine)
                servings?.let { start.put("servings", it) }
                webSocket.send(start.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) = handle(JSONObject(text))

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                lastAudioMs = System.currentTimeMillis()
                playback.offer(bytes.toByteArray())
                main.post { listener.onSpeaking(true) }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) =
                giveUp("voice server unreachable: ${t.message}")

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) { if (!ready) giveUp("closed: $reason") }
        })
    }

    private fun handle(msg: JSONObject) {
        when (msg.optString("type")) {
            "ready" -> { ready = true; startAudio(); main.post { listener.onReady(msg.optString("engine")) } }
            "error" -> if (!ready || msg.optString("code") == "voice_closed") giveUp(msg.optString("message"))
            "transcript" -> main.post { listener.onTranscript(msg.optString("role"), msg.optString("text")) }
            "interrupted" -> { // the cook talked over it: drop what's queued and what's in the speaker
                playback.clear(); track?.let { it.pause(); it.flush(); it.play() }; main.post { listener.onSpeaking(false) }
            }
            "turn_end" -> main.postDelayed({ if (System.currentTimeMillis() - lastAudioMs > 600) listener.onSpeaking(false) }, 700)
            "step_update" -> main.post { listener.onStep(msg.optInt("index")) }
            "timer" -> main.post { listener.onTimer(msg.optInt("seconds"), msg.optString("label")) }
            "show_mom_clip" -> main.post { listener.onShowMom() }
        }
    }

    /** The phone moved step (button or on-device command): the server re-grounds the model. */
    fun step(index: Int) { if (ready) ws?.send(JSONObject().put("type", "step").put("index", index).toString()) }

    /** Say [text] through the companion's voice (step announcements, nudges), so there is one voice, not two. */
    fun narrate(text: String) {
        if (ready) ws?.send(JSONObject().put("type", "narrate").put("text", text).toString())
    }

    @SuppressLint("MissingPermission") // live mode asks for RECORD_AUDIO before it opens
    private fun startAudio() {
        if (running) return
        running = true
        useSpeakerForCall(true)
        val outMin = AudioTrack.getMinBufferSize(OUT_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        track = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(OUT_RATE)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(maxOf(outMin, OUT_RATE / 2)).setTransferMode(AudioTrack.MODE_STREAM).build()
            .also { it.play() }
        thread(name = "andaaz-speaker") {
            while (running) {
                val chunk = playback.poll(200, TimeUnit.MILLISECONDS) ?: continue
                track?.write(chunk, 0, chunk.size)
            }
        }
        val inMin = AudioRecord.getMinBufferSize(IN_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, IN_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(inMin, FRAME_BYTES * 4))
        } catch (e: Exception) { giveUp("microphone unavailable: ${e.message}"); return }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); giveUp("microphone unavailable"); return }
        if (AcousticEchoCanceler.isAvailable()) aec = AcousticEchoCanceler.create(rec.audioSessionId)?.apply { enabled = true }
        if (NoiseSuppressor.isAvailable()) ns = NoiseSuppressor.create(rec.audioSessionId)?.apply { enabled = true }
        record = rec
        thread(name = "andaaz-mic") {
            val buf = ByteArray(FRAME_BYTES)
            rec.startRecording()
            while (running) {
                val n = rec.read(buf, 0, buf.size)
                if (n > 0) ws?.send(buf.toByteString(0, n))
            }
        }
    }

    private fun useSpeakerForCall(on: Boolean) {
        try {
            if (on) audio.mode = AudioManager.MODE_IN_COMMUNICATION else audio.mode = AudioManager.MODE_NORMAL
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                if (on) audio.availableCommunicationDevices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
                    ?.let { audio.setCommunicationDevice(it) }
                else audio.clearCommunicationDevice()
            } else @Suppress("DEPRECATION") { audio.isSpeakerphoneOn = on }
        } catch (e: Exception) { Log.w(TAG, "speakerphone", e) }
    }

    private fun giveUp(reason: String) {
        if (gaveUp) return
        gaveUp = true
        Log.w(TAG, "voice companion off: $reason")
        val wasReady = ready
        stop()
        main.post { listener.onSpeaking(false); listener.onUnavailable(if (wasReady) "lost: $reason" else reason) }
    }

    fun stop() {
        ready = false
        running = false
        playback.clear()
        ws?.let { it.send(JSONObject().put("type", "stop").toString()); it.close(1000, "bye") }
        ws = null
        record?.let { runCatching { it.stop() }; it.release() }
        record = null
        aec?.release(); ns?.release(); aec = null; ns = null
        track?.let { runCatching { it.stop() }; it.release() }
        track = null
        useSpeakerForCall(false)
    }

    companion object {
        private const val TAG = "LiveVoice"
        const val IN_RATE = 16_000
        const val OUT_RATE = 24_000
        private const val FRAME_BYTES = IN_RATE / 10 * 2 // 100 ms of 16-bit mono
    }
}
