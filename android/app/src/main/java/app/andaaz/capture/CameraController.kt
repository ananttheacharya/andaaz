package app.andaaz.capture

import android.annotation.SuppressLint
import android.content.Context
import android.os.SystemClock
import android.util.Log
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.core.UseCaseGroup
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.AudioStats
import androidx.camera.video.FallbackStrategy
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import java.io.File
import java.util.concurrent.Executor

/**
 * CameraX wrapper. Mom's side: full-quality local video (uploaded after she stops) and one
 * final-dish photo. Learner's side: preview plus analysis frames for the camera checks ([bindLive]). Recording time is tracked excluding pauses, so prompt windows line up with
 * the video timeline the capture pipeline sees.
 */
class CameraController(private val context: Context) {
    private var provider: ProcessCameraProvider? = null
    private var videoCapture: VideoCapture<Recorder>? = null
    private var imageCapture: ImageCapture? = null
    private var recording: Recording? = null

    private var startedAt = 0L
    private var pausedAt = 0L
    private var pausedTotal = 0L

    /**
     * Live cooking: preview plus a frame stream for the camera checks. Both use the preview's view port,
     * so each analysis frame is cropped to exactly what the learner sees and overlays line up with it.
     */
    fun bindLive(owner: LifecycleOwner, view: PreviewView, analyzer: ImageAnalysis.Analyzer, executor: Executor) {
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            val p = future.get().also { provider = it }
            val preview = Preview.Builder().build().also { it.setSurfaceProvider(view.surfaceProvider) }
            val analysis = ImageAnalysis.Builder()
                .setResolutionSelector(
                    ResolutionSelector.Builder()
                        .setResolutionStrategy(ResolutionStrategy(android.util.Size(640, 480), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                        .build(),
                )
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                .build()
                .also { it.setAnalyzer(executor, analyzer) }
            p.unbindAll()
            // The view port exists once the view is laid out; bindLive is called from view.post for that.
            val port = view.viewPort
            if (port != null) {
                p.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA,
                    UseCaseGroup.Builder().setViewPort(port).addUseCase(preview).addUseCase(analysis).build())
            } else {
                p.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
            }
        }, ContextCompat.getMainExecutor(context))
    }

    fun bindVideo(owner: LifecycleOwner, view: PreviewView) = bind(owner, view, video = true)
    fun bindPhoto(owner: LifecycleOwner, view: PreviewView) = bind(owner, view, video = false)

    private fun bind(owner: LifecycleOwner, view: PreviewView, video: Boolean) {
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            val p = future.get().also { provider = it }
            val preview = Preview.Builder().build().also { it.setSurfaceProvider(view.surfaceProvider) }
            p.unbindAll()
            if (video) {
                // Best quality the camera offers, never a crash: some cameras (emulator webcams,
                // LIMITED devices that share one stream between preview and video) reject FHD/HD.
                for (selector in VIDEO_QUALITIES) {
                    val vc = VideoCapture.withOutput(Recorder.Builder().setQualitySelector(selector).build())
                    try {
                        p.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, vc)
                        videoCapture = vc
                        break
                    } catch (e: IllegalArgumentException) {
                        Log.w(TAG, "Video quality $selector not supported, trying lower", e)
                        p.unbindAll()
                    }
                }
            } else {
                imageCapture = ImageCapture.Builder().setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY).build()
                p.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, imageCapture)
            }
        }, ContextCompat.getMainExecutor(context))
    }

    /** Caller must hold CAMERA and RECORD_AUDIO (checked by the permission gate before this screen). */
    @SuppressLint("MissingPermission")
    fun startRecording(file: File, onLevel: (Float) -> Unit = {}, onFinished: (File?) -> Unit) {
        val vc = videoCapture ?: return
        startedAt = SystemClock.elapsedRealtime()
        pausedTotal = 0L
        recording = vc.output
            .prepareRecording(context, FileOutputOptions.Builder(file).build())
            .withAudioEnabled()
            .start(ContextCompat.getMainExecutor(context)) { event ->
                when (event) {
                    is VideoRecordEvent.Finalize -> onFinished(if (event.hasError()) null else file)
                    // Peak amplitude of the recording's own audio, 0..1: drives the voice meter without a second mic.
                    is VideoRecordEvent.Status -> event.recordingStats.audioStats.audioAmplitude
                        .takeIf { it != AudioStats.AUDIO_AMPLITUDE_NONE }?.let { onLevel(it.toFloat()) }
                    else -> Unit
                }
            }
    }

    fun pause() { recording?.pause(); pausedAt = SystemClock.elapsedRealtime() }
    fun resume() { recording?.resume(); pausedTotal += SystemClock.elapsedRealtime() - pausedAt; pausedAt = 0L }
    fun stop() { recording?.stop(); recording = null }

    /** Milliseconds of recorded video so far (pauses excluded). */
    fun recordingTimeMs(): Long {
        if (startedAt == 0L) return 0L
        val now = if (pausedAt != 0L) pausedAt else SystemClock.elapsedRealtime()
        return now - startedAt - pausedTotal
    }

    fun takePhoto(file: File, onDone: (File?) -> Unit) {
        val ic = imageCapture ?: return onDone(null)
        ic.takePicture(
            ImageCapture.OutputFileOptions.Builder(file).build(),
            ContextCompat.getMainExecutor(context),
            object : ImageCapture.OnImageSavedCallback {
                override fun onImageSaved(output: ImageCapture.OutputFileResults) = onDone(file)
                override fun onError(exception: ImageCaptureException) = onDone(null)
            },
        )
    }

    fun release() { recording?.stop(); provider?.unbindAll() }

    private companion object {
        const val TAG = "CameraController"
        val VIDEO_QUALITIES = listOf(
            QualitySelector.fromOrderedList(
                listOf(Quality.FHD, Quality.HD, Quality.SD),
                FallbackStrategy.lowerQualityOrHigherThan(Quality.SD),
            ),
            QualitySelector.from(Quality.LOWEST),
        )
    }
}
