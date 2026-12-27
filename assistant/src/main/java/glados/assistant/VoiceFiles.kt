package glados.assistant

import android.content.Context
import glados.assistant.voice.Voice
import java.io.File
import java.io.IOException

/** The voice is compressed in the app and has to be unpacked once after each update. */
object VoiceFiles {
    fun ready(context: Context, onStart: () -> Unit): File {
        val folder = File(context.filesDir, "voice")
        val stamp = File(folder, "from")
        val version = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime.toString()
        if (stamp.exists() && stamp.readText() == version) return folder
        if ("language.onnx" !in context.assets.list("voice").orEmpty()) throw IOException("this app was built without her voice")
        onStart()
        folder.deleteRecursively()
        folder.mkdirs()
        for (name in Voice.FILES) context.assets.open("voice/$name").use { from -> File(folder, name).outputStream().use { from.copyTo(it, 1 shl 18) } }
        stamp.writeText(version)
        return folder
    }
}
