package app.andaaz.learner

import android.graphics.Bitmap
import android.graphics.Color
import android.media.MediaMetadataRetriever
import android.os.Build
import android.util.Log
import app.andaaz.data.Step
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.abs

/**
 * One still of mom per step: three frames around the moment she says it (start + 0, 1, 2 s),
 * keeping the sharpest one that is neither too dark nor blown out. [video] is a file path or URL.
 */
internal suspend fun momFrames(video: String, steps: List<Step>): Map<String, Bitmap> = withContext(Dispatchers.IO) {
    val r = MediaMetadataRetriever()
    val local = video.startsWith("/")
    try {
        if (local) r.setDataSource(video) else r.setDataSource(video, emptyMap())
        steps.mapNotNull { s ->
            val start = s.startS ?: return@mapNotNull null
            val candidates = listOf(start, start + 1.0, start + 2.0)
                .filter { t -> s.endS == null || t <= s.endS }.ifEmpty { listOf(start) }
            // Seeking exactly is slow over the network; keyframes are close enough for a remote video.
            val best = candidates.mapNotNull { t -> grab(r, t, if (local) MediaMetadataRetriever.OPTION_CLOSEST else MediaMetadataRetriever.OPTION_CLOSEST_SYNC) }
                .maxByOrNull(::score)
            best?.let { s.id to it }
        }.toMap()
    } catch (e: Exception) {
        Log.w("MomFrames", "no stills from $video", e)
        emptyMap()
    } finally {
        r.release()
    }
}

private fun grab(r: MediaMetadataRetriever, t: Double, option: Int): Bitmap? = runCatching {
    val us = (t * 1_000_000).toLong()
    if (Build.VERSION.SDK_INT >= 27) r.getScaledFrameAtTime(us, option, 640, 640)
    else r.getFrameAtTime(us, option)?.let { Bitmap.createScaledBitmap(it, 640, 640 * it.height / it.width.coerceAtLeast(1), true) }
}.getOrNull()

/** Higher is better: edge energy (sharpness) on a small copy, cut hard when the frame is too dark or too bright. */
internal fun score(b: Bitmap): Double {
    val w = 64
    val h = (64 * b.height / b.width.coerceAtLeast(1)).coerceAtLeast(8)
    val small = Bitmap.createScaledBitmap(b, w, h, true)
    val px = IntArray(w * h).also { small.getPixels(it, 0, w, 0, 0, w, h) }
    val luma = IntArray(px.size) { (Color.red(px[it]) * 299 + Color.green(px[it]) * 587 + Color.blue(px[it]) * 114) / 1000 }
    var edges = 0L
    for (y in 0 until h - 1) for (x in 0 until w - 1) {
        val i = y * w + x
        edges += abs(luma[i] - luma[i + 1]) + abs(luma[i] - luma[i + w])
    }
    val mean = luma.average()
    val exposure = if (mean in 40.0..215.0) 1.0 else 0.3
    return edges.toDouble() / (w * h) * exposure
}
