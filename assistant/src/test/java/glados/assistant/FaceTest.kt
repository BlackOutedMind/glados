package glados.assistant

import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.SystemClock
import android.view.View
import glados.assistant.ui.FaceView
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Draws her in every state. With GLADOS_PICTURES set to a folder, the pictures are kept there. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = android.app.Application::class, qualifiers = "w412dp-h915dp-xhdpi")
class FaceTest {
    private fun picture(name: String, status: Status, level: Float = 0f, wide: Boolean = false, later: Long = 0) {
        val view = FaceView(RuntimeEnvironment.getApplication())
        val (w, h) = if (wide) 1830 to 824 else 824 to 1830
        view.measure(View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(h, View.MeasureSpec.EXACTLY))
        view.layout(0, 0, w, h)
        view.status = status
        repeat(150) { view.face.step(1 / 60f, status.doing, level) }
        val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        view.render(Canvas(bitmap), SystemClock.elapsedRealtime() + later)
        val folder = System.getenv("GLADOS_PICTURES") ?: return
        File(folder, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test
    fun `every state`() {
        val reply = "It is 23 degrees, with a forty percent chance of rain. I would suggest an umbrella, but I enjoy the footage."
        picture("idle", Status(Doing.IDLE))
        picture("resting", Status(Doing.IDLE), later = 100_000)
        picture("starting", Status(Doing.STARTING, trouble = "My brain isn't on this phone yet. Tap to download it: 2.5 GB, over Wi-Fi, once."))
        picture("listening", Status(Doing.LISTENING), 0.6f)
        picture("thinking", Status(Doing.THINKING, heard = "What's the weather like tomorrow?"))
        picture("speaking", Status(Doing.SPEAKING, heard = "What's the weather like tomorrow?", reply = reply), 0.8f)
        picture("problem", Status(Doing.PROBLEM, trouble = "My brain didn't load. Close other apps, and tap to try again."))
        picture("wide", Status(Doing.SPEAKING, heard = "What's the weather like tomorrow?", reply = reply), 0.8f, wide = true)
    }
}
