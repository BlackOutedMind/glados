package glados.assistant

import android.util.Log
import java.io.File
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/** The last few hundred things that happened, kept over restarts, to share when something goes wrong. */
class Journal(private val file: File) {
    private val time = DateTimeFormatter.ofPattern("MM-dd HH:mm:ss.SSS")
    private var lines = 0

    @Synchronized
    fun add(text: String) {
        Log.i("glados", text)
        runCatching {
            if (lines == 0) lines = if (file.exists()) file.readLines().size else 0
            if (lines > 2 * KEPT) {
                file.writeText(file.readLines().takeLast(KEPT).joinToString("\n", postfix = "\n"))
                lines = KEPT
            }
            file.appendText("${LocalDateTime.now().format(time)} ${text.replace('\n', ' ')}\n")
            lines++
        }
    }

    @Synchronized
    fun text() = if (file.exists()) file.readText() else ""

    private companion object {
        const val KEPT = 500
    }
}
