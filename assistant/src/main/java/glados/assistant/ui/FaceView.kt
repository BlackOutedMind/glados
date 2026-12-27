package glados.assistant.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.os.SystemClock
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.view.MotionEvent
import android.view.View
import glados.assistant.Doing
import glados.assistant.Status
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/** The whole screen: her, what she heard, what she says, and two small buttons. */
class FaceView(context: Context) : View(context) {
    var status = Status()
        set(value) {
            if (value.doing != field.doing) changed = SystemClock.elapsedRealtime()
            field = value
            contentDescription = "GLaDOS. ${headline(value)}. ${value.reply}"
            invalidate()
        }
    var level: () -> Float = { 0f }
    var onTap: () -> Unit = {}
    var onType: () -> Unit = {}
    var onSettings: () -> Unit = {}

    internal val face = Face()
    private var changed = SystemClock.elapsedRealtime()
    private var last = 0L
    private val dp = resources.displayMetrics.density
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val words = TextPaint(Paint.ANTI_ALIAS_FLAG)
    private val clock = DateTimeFormatter.ofPattern("H:mm")
    private val button = 56 * dp
    private var insetTop = 0
    private var insetBottom = 0

    /** Nothing has happened for a while: slower, darker, and without words. */
    private fun resting(now: Long) = status.doing == Doing.IDLE && now - changed > REST_MS

    override fun onDraw(canvas: Canvas) {
        val now = SystemClock.elapsedRealtime()
        val dt = ((now - last) / 1000f).coerceIn(0f, 0.1f)
        last = now
        face.step(dt, status.doing, level())
        render(canvas, now)
        if (!isAttachedToWindow || !isShown) return
        val resting = resting(now)
        if (status.doing == Doing.IDLE) postInvalidateDelayed(if (resting) 66 else 33) else postInvalidateOnAnimation()
    }

    internal fun render(canvas: Canvas, now: Long) {
        canvas.drawColor(Color.BLACK)
        val resting = resting(now)
        val wide = width > height
        val w = width.toFloat()
        val h = height.toFloat()
        // Slowly moves about, so that nothing burns into the screen.
        val driftX = 10 * dp * sin(now / 97_000f)
        val driftY = 10 * dp * sin(now / 71_000f)
        val unit = if (wide) min(h / 260, w / 420) else min(w / 185, h / 400)
        val cx = (if (wide) w * 0.3f else w / 2) + driftX
        val cy = (if (wide) h * 0.62f else h * 0.42f) + driftY
        if (resting) canvas.saveLayerAlpha(0f, 0f, w, h, 130)
        face.draw(canvas, cx, cy, unit)
        if (resting) canvas.restore()

        val left = if (wide) w * 0.56f else 24 * dp
        val room = w - left - 24 * dp
        val from = if (wide) h * 0.16f + insetTop else cy + 96 * unit
        val to = h - insetBottom - if (wide) 24 * dp else button + 12 * dp
        text(canvas, left + if (resting) driftX else 0f, from + if (resting) driftY else 0f, room, to - from, wide, resting)
        buttons(canvas, w, h, resting)
    }

    private fun text(canvas: Canvas, left: Float, top: Float, room: Float, height: Float, wide: Boolean, resting: Boolean) {
        val align = if (wide) Layout.Alignment.ALIGN_NORMAL else Layout.Alignment.ALIGN_CENTER
        var y = top
        fun line(text: String, size: Float, color: Int, most: Int, face: Typeface = Typeface.DEFAULT, spacing: Float = 0f) {
            if (text.isEmpty() || y > top + height) return
            words.textSize = size * dp
            words.color = color
            words.typeface = face
            words.letterSpacing = spacing
            val fits = max(1, min(most, ((top + height - y) / (words.fontSpacing * 1.12f)).toInt()))
            val layout = StaticLayout.Builder.obtain(text, 0, text.length, words, room.toInt()).setAlignment(align)
                .setLineSpacing(0f, 1.12f).setMaxLines(fits).setEllipsize(android.text.TextUtils.TruncateAt.END).build()
            canvas.save()
            canvas.translate(left, y)
            layout.draw(canvas)
            canvas.restore()
            y += layout.height + 12 * dp
        }
        if (resting) {
            line(LocalTime.now().format(clock), 40f, 0xff6b4a1c.toInt(), 1, LIGHT)
            line(status.trouble, 13f, 0xff6b5a40.toInt(), 1)
            return
        }
        val color = when (status.doing) { Doing.PROBLEM -> 0xffff5a3c.toInt(); Doing.IDLE, Doing.STARTING -> 0xff8f7a55.toInt(); else -> AMBER }
        line(headline(status), 13f, color, 1, Typeface.MONOSPACE, 0.22f)
        if (status.heard.isNotEmpty()) line("“${status.heard}”", 17f, 0xff9a9da3.toInt(), 3)
        line(status.reply, when { status.reply.length < 120 -> 24f; status.reply.length < 260 -> 20f; else -> 16f }, 0xfff2ede2.toInt(), 14)
        line(status.trouble, 16f, 0xffd08a5a.toInt(), 6)
    }

    private fun buttons(canvas: Canvas, w: Float, h: Float, resting: Boolean) {
        val y = h - insetBottom - button / 2
        val r = 9 * dp
        fill.style = Paint.Style.STROKE
        fill.strokeWidth = 1.8f * dp
        fill.strokeCap = Paint.Cap.ROUND
        fill.color = if (resting) 0xff2c2a27.toInt() else 0xff6b675f.toInt()
        // Keyboard
        var x = button / 2
        canvas.drawRoundRect(x - r * 1.2f, y - r * 0.8f, x + r * 1.2f, y + r * 0.8f, r * 0.25f, r * 0.25f, fill)
        for (key in -2..2) canvas.drawPoint(x + key * r * 0.42f, y - r * 0.25f, fill)
        canvas.drawLine(x - r * 0.5f, y + r * 0.35f, x + r * 0.5f, y + r * 0.35f, fill)
        // Settings
        x = w - button / 2
        for ((i, knob) in floatArrayOf(-0.4f, 0.45f).withIndex()) {
            val row = y + (i - 0.5f) * r * 1.1f
            canvas.drawLine(x - r, row, x + r, row, fill)
            fill.style = Paint.Style.FILL
            canvas.drawCircle(x + knob * r, row, r * 0.32f, fill)
            fill.style = Paint.Style.STROKE
        }
        fill.style = Paint.Style.FILL
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.action == MotionEvent.ACTION_UP) {
            val low = event.y > height - insetBottom - button * 1.2f
            when {
                low && event.x < button * 1.3f -> onType()
                low && event.x > width - button * 1.3f -> onSettings()
                else -> performClick()
            }
        }
        return true
    }

    override fun performClick(): Boolean {
        super.performClick()
        onTap()
        return true
    }

    fun insets(top: Int, bottom: Int) {
        insetTop = top
        insetBottom = bottom
    }

    companion object {
        private const val REST_MS = 60_000L
        private const val AMBER = 0xffffb020.toInt()
        private val LIGHT: Typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)

        fun headline(status: Status) = when (status.doing) {
            Doing.STARTING -> "WAKING UP"
            Doing.IDLE -> "TAP AND TALK"
            Doing.LISTENING -> "LISTENING"
            Doing.THINKING -> "THINKING"
            Doing.SPEAKING -> "SPEAKING"
            Doing.PROBLEM -> "PROBLEM"
        }
    }
}
