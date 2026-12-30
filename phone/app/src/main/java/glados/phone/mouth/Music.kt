package glados.phone.mouth

import android.content.Context
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import glados.phone.proto.MediaPlayerState

/** What Home Assistant plays on the phone as on any other media player. Android turns it down while she talks. Main thread only. */
class Music(context: Context, private val onState: (MediaPlayerState) -> Unit) : AutoCloseable {
    private val player by lazy {
        ExoPlayer.Builder(context).setWakeMode(C.WAKE_MODE_NETWORK).setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true).build().apply {
            addListener(object : Player.Listener {
                override fun onEvents(player: Player, events: Player.Events) = onState(when {
                    player.isPlaying -> MediaPlayerState.MEDIA_PLAYER_STATE_PLAYING
                    player.playbackState == Player.STATE_READY -> MediaPlayerState.MEDIA_PLAYER_STATE_PAUSED
                    else -> MediaPlayerState.MEDIA_PLAYER_STATE_IDLE
                })
            })
        }
    }
    private var used = false

    fun play(url: String, volume: Float) {
        used = true
        player.setMediaItem(MediaItem.fromUri(url))
        player.volume = volume
        player.playWhenReady = true
        player.prepare()
    }

    fun pause(paused: Boolean) {
        if (used) player.playWhenReady = !paused
    }

    fun stop() {
        if (used) player.stop()
    }

    fun volume(volume: Float) {
        if (used) player.volume = volume
    }

    override fun close() {
        if (used) player.release()
    }
}
