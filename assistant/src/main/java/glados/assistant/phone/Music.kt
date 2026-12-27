package glados.assistant.phone

import android.content.ComponentName
import android.content.ContentUris
import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.MediaController
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionToken
import java.text.Normalizer

/** The music files on the phone. */
object Library {
    data class Track(val file: Uri, val title: String, val artist: String, val album: String, val genre: String, val number: Int)

    /** What fits a request, and how she calls it. */
    class Match(val tracks: List<Track>, val name: String)

    fun tracks(context: Context): List<Track> {
        val columns = arrayOf(MediaStore.Audio.Media._ID, MediaStore.Audio.Media.TITLE, MediaStore.Audio.Media.ARTIST,
            MediaStore.Audio.Media.ALBUM, MediaStore.Audio.Media.GENRE, MediaStore.Audio.Media.TRACK)
        val found = mutableListOf<Track>()
        context.contentResolver.query(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, columns, "${MediaStore.Audio.Media.IS_MUSIC} != 0", null, null)?.use { row ->
            while (row.moveToNext()) {
                fun text(i: Int) = row.getString(i).orEmpty().takeIf { it != MediaStore.UNKNOWN_STRING }.orEmpty()
                found += Track(ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, row.getLong(0)), text(1), text(2), text(3), text(4), row.getInt(5))
            }
        }
        return found
    }

    /** Null if nothing fits. An empty [query] is any music. */
    fun match(tracks: List<Track>, query: String): Match? {
        if (tracks.isEmpty()) return null
        val wanted = words(query) - FILLERS
        if (wanted.isEmpty()) return Match(tracks.shuffled(), "your music")
        fun all(field: (Track) -> String) = tracks.filter { words(field(it)) - FILLERS == wanted }
        // Every word has to be there, and one of them in the name itself: "Bohemian Rhapsody by Queen"
        fun some(name: (Track) -> String) = tracks.filter { track ->
            val own = words(name(track))
            wanted.any { it in own } && (own + words(track.artist)).containsAll(wanted)
        }
        fun song(found: List<Track>) = found.minByOrNull { words(it.title).size }?.let { Match(listOf(it), named(it.title, it.artist)) }
        fun album(found: List<Track>) = found.groupBy { it.album }.values.maxByOrNull { it.size }
            ?.let { Match(it.sortedBy { track -> track.number }, "the album ${named(it[0].album, it[0].artist)}") }
        fun artist(found: List<Track>) = found.takeIf { it.isNotEmpty() }?.let { Match(it.shuffled(), it[0].artist) }
        return artist(all { it.artist }) ?: song(all { it.title }) ?: album(all { it.album })
            ?: song(some { it.title }) ?: album(some { it.album })
            ?: artist(tracks.filter { words(it.artist).containsAll(wanted) })
            ?: tracks.filter { words(it.genre).containsAll(wanted) }.takeIf { it.isNotEmpty() }?.let { Match(it.shuffled(), "some $query") }
    }

    private fun named(name: String, artist: String) = if (artist.isEmpty()) name else "$name by $artist"

    private fun words(text: String): Set<String> =
        Normalizer.normalize(text.lowercase(), Normalizer.Form.NFKD).replace(Regex("\\p{M}|['’]"), "").split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() }.toSet()

    private val FILLERS = setOf("the", "a", "an", "by", "some", "any", "of", "and", "music", "song", "songs", "album", "track", "from")
}

/** Plays files, with the usual controls in the notifications, also after her screen is closed. */
class MusicService : MediaSessionService() {
    private var session: MediaSession? = null

    override fun onCreate() {
        super.onCreate()
        val player = ExoPlayer.Builder(this).setHandleAudioBecomingNoisy(true).setWakeMode(C.WAKE_MODE_LOCAL)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true).build()
        session = MediaSession.Builder(this, player).build()
    }

    override fun onGetSession(controller: MediaSession.ControllerInfo) = session

    override fun onDestroy() {
        session?.run { player.release(); release() }
        session = null
        super.onDestroy()
    }

    companion object {
        /** From the main thread. */
        fun play(context: Context, tracks: List<Library.Track>, failed: (Exception) -> Unit) {
            val connecting = MediaController.Builder(context, SessionToken(context, ComponentName(context, MusicService::class.java))).buildAsync()
            connecting.addListener({
                try {
                    val controller = connecting.get()
                    controller.setMediaItems(tracks.map {
                        MediaItem.Builder().setUri(it.file).setMediaMetadata(MediaMetadata.Builder().setTitle(it.title).setArtist(it.artist)
                            .setAlbumTitle(it.album).build()).build()
                    })
                    controller.prepare()
                    controller.play()
                    // The service lives on by itself once it plays.
                    controller.addListener(object : androidx.media3.common.Player.Listener {
                        override fun onIsPlayingChanged(playing: Boolean) {
                            if (playing) controller.release()
                        }

                        override fun onPlayerError(error: androidx.media3.common.PlaybackException) {
                            failed(error)
                            controller.release()
                        }
                    })
                } catch (e: Exception) {
                    failed(e)
                }
            }, context.mainExecutor)
        }
    }
}
