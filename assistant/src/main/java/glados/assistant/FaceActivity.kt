package glados.assistant

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.FrameLayout
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import glados.assistant.ui.FaceView
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** Her on the screen. The phone's assistant button opens it, and then she listens at once. */
class FaceActivity : Activity(), Screen {
    private val glados get() = (application as GladosApp).glados
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var view: FaceView
    private lateinit var input: EditText
    private var asking: CompletableDeferred<Boolean>? = null
    private var called = false

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        view = FaceView(this).apply {
            onTap = { hideInput(); glados.tap() }
            onType = { showInput() }
            onSettings = { startActivity(Intent(context, SettingsActivity::class.java)) }
            level = { glados.level }
        }
        input = EditText(this).apply {
            hint = "Ask her something"
            setTextColor(Color.WHITE)
            setHintTextColor(0xff8f7a55.toInt())
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            imeOptions = EditorInfo.IME_ACTION_SEND
            visibility = View.GONE
            setOnEditorActionListener { _, _, _ ->
                val words = text.toString().trim()
                hideInput()
                if (words.isNotEmpty()) glados.type(words)
                true
            }
        }
        val edge = (20 * resources.displayMetrics.density).toInt()
        val all = FrameLayout(this).apply {
            addView(view)
            addView(input, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM).apply { setMargins(edge, 0, edge, edge) })
        }
        setContentView(all)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowCompat.getInsetsController(window, view).isAppearanceLightStatusBars = false
        ViewCompat.setOnApplyWindowInsetsListener(all) { _, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.insets(bars.top, bars.bottom)
            input.translationY = -maxOf(bars.bottom, insets.getInsets(WindowInsetsCompat.Type.ime()).bottom).toFloat()
            insets
        }
        scope.launch {
            glados.status.collect {
                view.status = it
                val busy = it.doing != Doing.IDLE && it.doing != Doing.PROBLEM
                if (busy) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
        }
        if (state == null) called = isCall(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        called = isCall(intent)
    }

    private fun isCall(intent: Intent) = intent.action in listOf(Intent.ACTION_ASSIST, Intent.ACTION_VOICE_COMMAND)

    override fun onStart() {
        super.onStart()
        glados.screen = this
        glados.arrive()
    }

    override fun onResume() {
        super.onResume()
        if (called) {
            called = false
            glados.listen()
        }
    }

    override fun onStop() {
        super.onStop()
        glados.leave()
        if (glados.screen === this) glados.screen = null
    }

    override fun onDestroy() {
        asking?.complete(false)
        scope.cancel()
        super.onDestroy()
    }

    private fun showInput() {
        input.visibility = View.VISIBLE
        input.requestFocus()
        WindowCompat.getInsetsController(window, input).show(WindowInsetsCompat.Type.ime())
    }

    private fun hideInput() {
        WindowCompat.getInsetsController(window, input).hide(WindowInsetsCompat.Type.ime())
        input.setText("")
        input.visibility = View.GONE
    }

    override fun open(intent: Intent) {
        try {
            startActivity(intent)
        } catch (e: ActivityNotFoundException) {
            glados.journal.add("Nothing opens $intent")
        } catch (e: SecurityException) {
            glados.journal.add("Not allowed to open $intent: ${e.message}")
        }
    }

    override suspend fun permit(names: List<String>): Boolean {
        fun missing() = names.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing().isEmpty()) return true
        val answer = CompletableDeferred<Boolean>()
        asking?.complete(false)
        asking = answer
        requestPermissions(missing().toTypedArray(), 1)
        answer.await()
        return missing().isEmpty()
    }

    override fun onRequestPermissionsResult(code: Int, names: Array<out String>, results: IntArray) {
        asking?.complete(true)
        asking = null
    }
}
