package app.andaaz.ui.components

import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView

/** Plays a moment of mom's video; with [startMs]/[endMs] only that stretch (a step's t range). Closes at the end. */
@Composable
fun ClipDialog(url: String, onClose: () -> Unit, startMs: Long? = null, endMs: Long? = null, controls: Boolean = false) {
    val context = LocalContext.current
    val player = remember {
        val clip = MediaItem.ClippingConfiguration.Builder().apply {
            startMs?.let { setStartPositionMs(it) }
            endMs?.let { setEndPositionMs(it) }
        }.build()
        ExoPlayer.Builder(context).build().apply {
            setMediaItem(MediaItem.Builder().setUri(url).setClippingConfiguration(clip).build())
            prepare(); playWhenReady = true
        }
    }
    DisposableEffect(Unit) {
        val ended = object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) { if (state == Player.STATE_ENDED) onClose() }
        }
        player.addListener(ended)
        onDispose { player.removeListener(ended); player.release() }
    }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        AndroidView(
            factory = { PlayerView(it).apply { this.player = player; useController = controls } },
            modifier = Modifier.fillMaxWidth().aspectRatio(9f / 16f),
        )
    }
}
