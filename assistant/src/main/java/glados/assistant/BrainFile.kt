package glados.assistant

import android.app.DownloadManager
import android.content.Context
import android.net.Uri
import java.io.File
import java.security.MessageDigest

/** Her brain is too large for the app, so Android downloads it once, also while the app is closed. */
class BrainFile(private val context: Context, private val url: String = BuildConfig.BRAIN_URL, private val size: Long = SIZE, private val hash: String = SHA256) {
    private val folder = context.getExternalFilesDir(null) ?: context.filesDir
    val file = File(folder, "gemma-4-E2B-it.litertlm")
    private val arriving = File(folder, "gemma-4-E2B-it.part")
    private val store = context.getSharedPreferences("brain", Context.MODE_PRIVATE)
    private val downloads = context.getSystemService(DownloadManager::class.java)

    val ready get() = file.length() == size
    val room get() = folder.usableSpace > size + (1L shl 30)

    sealed interface Progress {
        data object None : Progress
        class Running(val percent: Int, val waiting: Boolean) : Progress
        data object Arrived : Progress
        class Failed(val why: String) : Progress
    }

    fun start(anyNetwork: Boolean) {
        store.getLong("id", -1).takeIf { it >= 0 }?.let { downloads.remove(it) }
        arriving.delete()
        val request = DownloadManager.Request(Uri.parse(url)).setTitle("GLaDOS' brain").setAllowedOverMetered(anyNetwork).setAllowedOverRoaming(false)
            .setDestinationUri(Uri.fromFile(arriving))
        store.edit().putLong("id", downloads.enqueue(request)).commit()
    }

    fun progress(): Progress {
        val id = store.getLong("id", -1)
        if (id < 0) return Progress.None
        downloads.query(DownloadManager.Query().setFilterById(id))?.use { row ->
            if (!row.moveToFirst()) return Progress.None
            fun number(column: String) = row.getLong(row.getColumnIndexOrThrow(column))
            return when (number(DownloadManager.COLUMN_STATUS).toInt()) {
                DownloadManager.STATUS_SUCCESSFUL -> Progress.Arrived
                DownloadManager.STATUS_FAILED -> Progress.Failed("error ${number(DownloadManager.COLUMN_REASON)}")
                else -> Progress.Running((number(DownloadManager.COLUMN_BYTES_DOWNLOADED_SO_FAR) * 100 / size).toInt(),
                    number(DownloadManager.COLUMN_STATUS).toInt() != DownloadManager.STATUS_RUNNING)
            }
        }
        return Progress.None
    }

    /** Whether what arrived is the right file. Puts it in place if so. */
    fun accept(): Boolean {
        val digest = MessageDigest.getInstance("SHA-256")
        val good = arriving.length() == size && arriving.inputStream().use { from ->
            val part = ByteArray(1 shl 20)
            while (true) digest.update(part, 0, from.read(part).takeIf { it > 0 } ?: break)
            digest.digest().joinToString("") { "%02x".format(it) } == hash
        }
        // Renamed first: Android deletes the file along with its entry.
        val moved = good && arriving.renameTo(file)
        store.getLong("id", -1).takeIf { it >= 0 }?.let { downloads.remove(it) }
        store.edit().remove("id").commit()
        if (!moved) arriving.delete()
        return moved
    }

    companion object {
        const val SIZE = 2_481_831_936L
        const val SHA256 = "3bbd6af6e175fec302cf1a0ebbbf13a0dd15a446215e20abec980042d9f27415"
    }
}
