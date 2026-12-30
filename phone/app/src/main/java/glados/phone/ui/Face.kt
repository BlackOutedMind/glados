package glados.phone.ui

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import glados.phone.home.Doing
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.sin
import kotlin.random.Random

/**
 * Her, hanging from the ceiling. Moves towards a pose that depends on what she is doing, and draws it.
 * All sizes are in units of her head, about 100 wide.
 */
class Face(private val random: Random = Random.Default) {
    private class Eased(var now: Float, private val speed: Float) {
        var goal = now
        fun step(dt: Float) {
            now += (goal - now) * (1 - exp(-speed * dt))
        }
    }

    // Where she looks (-1 to 1), how far she leans in, tilt in degrees, how open and bright the eye is
    private val lookX = Eased(0f, 4f)
    private val lookY = Eased(0f, 4f)
    private val near = Eased(0.9f, 3f)
    private val tilt = Eased(0f, 3.5f)
    private val droop = Eased(1f, 2.2f)
    private val open = Eased(0f, 9f)
    private val bright = Eased(0f, 5f)
    private val angry = Eased(0f, 5f)
    private val loud = Eased(0f, 22f)
    private val busy = Eased(0f, 4f)
    private var time = 0f
    private var spin = 0f
    private var glance = 3f
    private var blink = 5f
    private var closed = 0f

    /** Moves on by [dt] seconds. [level] is how loud she is, or you are. */
    fun step(dt: Float, doing: Doing, muted: Boolean, level: Float) {
        time += dt
        glance -= dt
        blink -= dt
        if (blink < 0) {
            closed = 1f
            blink = 3f + random.nextFloat() * 6
        }
        closed = maxOf(0f, closed - dt * 7)
        val off = doing == Doing.OFFLINE || doing == Doing.STARTING
        droop.goal = when (doing) { Doing.OFFLINE, Doing.STARTING -> 1f; Doing.PROBLEM -> 0.45f; else -> 0f }
        bright.goal = when (doing) { Doing.OFFLINE, Doing.STARTING -> 0.06f; Doing.IDLE -> 0.55f; Doing.THINKING -> 0.8f; else -> 1f }
        open.goal = when { off -> 0.12f; muted && doing == Doing.IDLE -> 0.3f; doing == Doing.IDLE -> 0.8f; doing == Doing.THINKING -> 0.62f; else -> 1f }
        angry.goal = if (doing == Doing.PROBLEM) 1f else 0f
        busy.goal = if (doing == Doing.THINKING) 1f else 0f
        near.goal = when (doing) { Doing.LISTENING -> 1.13f; Doing.SPEAKING, Doing.RINGING -> 1.05f; else -> 0.94f }
        loud.goal = level
        when (doing) {
            Doing.LISTENING -> {
                look(0f, 0.15f)
                tilt.goal = 7f
            }
            Doing.THINKING -> {
                if (glance < 0) {
                    look(if (lookX.goal > 0) -0.7f else 0.7f, -0.6f + random.nextFloat() * 0.3f)
                    glance = 0.9f + random.nextFloat()
                }
                tilt.goal = -lookX.goal * 6
            }
            Doing.SPEAKING -> {
                if (glance < 0) {
                    look(random.nextFloat() * 0.7f - 0.35f, random.nextFloat() * 0.3f)
                    tilt.goal = random.nextFloat() * 14 - 7
                    glance = 0.8f + random.nextFloat() * 1.6f
                }
            }
            Doing.RINGING -> {
                look(0f, 0f)
                tilt.goal = 13 * sin(time * 16)
            }
            Doing.IDLE -> if (glance < 0) {
                look(random.nextFloat() * 2 - 1, random.nextFloat() * 1.1f - 0.5f)
                tilt.goal = random.nextFloat() * 8 - 4
                glance = 4f + random.nextFloat() * 7
            }
            else -> {
                look(0f, 0.7f)
                tilt.goal = 4 * sin(time * 0.5f)
            }
        }
        spin += dt * (12 + 300 * busy.now)
        for (part in listOf(lookX, lookY, near, tilt, droop, open, bright, angry, loud, busy)) part.step(dt)
    }

    private fun look(x: Float, y: Float) {
        lookX.goal = x
        lookY.goal = y
    }

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()
    private val box = RectF()

    /** Draws her with her head around ([cx], [cy]), hanging from the top edge, [unit] pixels to a hundredth of her head. */
    fun draw(canvas: Canvas, cx: Float, cy: Float, unit: Float) {
        canvas.save()
        canvas.translate(cx, cy)
        canvas.scale(unit, unit)
        val top = -cy / unit
        val sway = 3 * sin(time * 0.55f) * (1 - 0.5f * droop.now)
        val headX = sway + lookX.now * 9
        val headY = 3 * sin(time * 0.8f) + lookY.now * 5 + droop.now * 16 + (near.now - 1) * 30
        val bodyX = sway * 0.5f
        val bodyY = -112f + 1.5f * sin(time * 0.8f + 0.6f)
        glow(canvas, headX, headY)
        cables(canvas, top, bodyX, bodyY, headX, headY)
        body(canvas, top, bodyX, bodyY)
        neck(canvas, bodyX, bodyY + 22, headX, headY - 60)
        canvas.save()
        canvas.translate(headX, headY)
        canvas.rotate(tilt.now + sway * 0.4f, 0f, -60f)
        canvas.scale(near.now * (1 - 0.05f * abs(lookX.now)), near.now)
        head(canvas)
        canvas.restore()
        canvas.restore()
    }

    private fun eyeColor(alpha: Float): Int {
        val warm = angry.now
        return Color.argb((255 * alpha.coerceIn(0f, 1f)).toInt(), 255, (176 - 140 * warm).toInt(), (32 - 6 * warm).toInt())
    }

    /** Her light on the wall behind her. */
    private fun glow(canvas: Canvas, x: Float, y: Float) {
        val strength = bright.now * (0.2f + 0.16f * loud.now)
        paint.color = OPAQUE
        paint.shader = RadialGradient(x, y + 10, 230f, intArrayOf(eyeColor(strength), eyeColor(strength * 0.35f), 0), floatArrayOf(0f, 0.45f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(x, y + 10, 230f, paint)
        paint.shader = null
    }

    private fun cables(canvas: Canvas, top: Float, bx: Float, by: Float, hx: Float, hy: Float) {
        paint.style = Paint.Style.STROKE
        paint.strokeCap = Paint.Cap.ROUND
        for (i in 0 until 6) {
            val side = if (i % 2 == 0) -1 else 1
            val spread = 14f + 11 * (i / 2)
            val move = 5 * sin(time * (0.5f + 0.07f * i) + i)
            path.reset()
            if (i < 4) {
                // From the ceiling into her body
                path.moveTo(bx + side * (spread + 26), top - 4)
                path.cubicTo(bx + side * (spread + 58) + move, by - 74, bx + side * (spread + 46), by - 14, bx + side * (spread + 14), by + 6)
            } else {
                // From her body to the back of her head
                path.moveTo(bx + side * 40, by + 12)
                path.cubicTo(bx + side * 78 + move, by + 34, hx + side * 66 + move, hy - 52, hx + side * 26, hy - 44)
            }
            paint.strokeWidth = if (i % 3 == 0) 4.2f else 2.8f
            paint.color = if (i == 1) 0xff4a2f12.toInt() else 0xff1b1d21.toInt()
            canvas.drawPath(path, paint)
            paint.strokeWidth *= 0.3f
            paint.color = 0x28ffffff
            canvas.drawPath(path, paint)
        }
        paint.style = Paint.Style.FILL
    }

    /** The big part under the ceiling. */
    private fun body(canvas: Canvas, top: Float, x: Float, y: Float) {
        // The shaft that holds her
        paint.color = OPAQUE
        paint.shader = LinearGradient(x - 13, 0f, x + 13, 0f, intArrayOf(DARK, STEEL, DARK), null, Shader.TileMode.CLAMP)
        canvas.drawRect(x - 13, top - 2, x + 13, y, paint)
        paint.shader = null
        paint.color = 0xff0b0c0e.toInt()
        var ring = y - 34
        while (ring > top) {
            canvas.drawRect(x - 15, ring, x + 15, ring + 4, paint)
            ring -= 22
        }
        // A wide ring, seen from slightly below
        canvas.save()
        canvas.rotate(2.5f * sin(time * 0.4f), x, y)
        box.set(x - 74, y - 24, x + 74, y + 22)
        paint.color = OPAQUE
        paint.shader = LinearGradient(0f, box.top, 0f, box.bottom, intArrayOf(0xffa9adb3.toInt(), 0xff6d7178.toInt(), 0xff24262a.toInt()), floatArrayOf(0f, 0.35f, 1f), Shader.TileMode.CLAMP)
        canvas.drawOval(box, paint)
        paint.shader = null
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 1f
        paint.color = 0x90000000.toInt()
        for (i in 0 until 14) {
            val a = (i * 2 * PI / 14 + spin * 0.0012f).toFloat()
            canvas.drawLine(x + cos(a) * 46, y - 1 + sin(a) * 13, x + cos(a) * 74, y - 1 + sin(a) * 23, paint)
        }
        paint.style = Paint.Style.FILL
        box.set(x - 50, y - 9, x + 50, y + 17)
        paint.color = 0xff0d0e10.toInt()
        canvas.drawOval(box, paint)
        // Small lights that run while she thinks
        for (i in 0 until 9) {
            val a = (PI * (i + 0.5) / 9).toFloat()
            val on = 0.5f + 0.5f * sin(time * (2 + 9 * busy.now) + i * (1.7f + busy.now))
            paint.color = eyeColor((0.12f + 0.75f * on) * bright.now)
            canvas.drawCircle(x + cos(a) * 60, y + 1 + sin(a) * 15.5f, 1.5f, paint)
        }
        canvas.restore()
    }

    private fun neck(canvas: Canvas, x1: Float, y1: Float, x2: Float, y2: Float) {
        val ex = (x1 + x2) / 2 + 12 + droop.now * 5
        val ey = (y1 + y2) / 2
        bone(canvas, x1, y1 - 10, ex, ey, 15f)
        bone(canvas, ex, ey, x2, y2 + 12, 12f)
        for ((x, y, r) in listOf(Triple(ex, ey, 10f), Triple(x1, y1 - 8, 12f))) {
            paint.color = OPAQUE
            paint.shader = RadialGradient(x - 3, y - 3, r * 1.3f, intArrayOf(0xffb9bdc3.toInt(), 0xff4a4d53.toInt(), DARK), null, Shader.TileMode.CLAMP)
            canvas.drawCircle(x, y, r, paint)
            paint.shader = null
            paint.color = 0xff101114.toInt()
            canvas.drawCircle(x, y, r * 0.42f, paint)
        }
    }

    private fun bone(canvas: Canvas, x1: Float, y1: Float, x2: Float, y2: Float, width: Float) {
        val angle = Math.toDegrees(kotlin.math.atan2((y2 - y1).toDouble(), (x2 - x1).toDouble())).toFloat()
        val length = kotlin.math.hypot(x2 - x1, y2 - y1)
        canvas.save()
        canvas.translate(x1, y1)
        canvas.rotate(angle)
        paint.color = OPAQUE
        paint.shader = LinearGradient(0f, -width / 2, 0f, width / 2, intArrayOf(DARK, STEEL, 0xff33363b.toInt()), null, Shader.TileMode.CLAMP)
        box.set(0f, -width / 2, length, width / 2)
        canvas.drawRoundRect(box, 4f, 4f, paint)
        paint.shader = null
        canvas.restore()
    }

    private fun head(canvas: Canvas) {
        // The black inside, which shows between the white shells
        paint.color = 0xff08090a.toInt()
        box.set(-44f, -62f, 44f, 64f)
        canvas.drawOval(box, paint)
        shell(canvas, -1)
        shell(canvas, 1)
        jaw(canvas)
        val x = lookX.now * 7
        val y = 2 + lookY.now * 6
        eye(canvas, x, y)
    }

    /** One white half of her head. The gap between the two moves as she turns. */
    private fun shell(canvas: Canvas, side: Int) {
        val turn = lookX.now * 6
        val inner = side * 3.2f + turn * 0.7f
        path.reset()
        path.moveTo(inner, -68f)
        path.cubicTo(side * 38f, -70f, side * 54f, -34f, side * 52f, 4f)
        path.cubicTo(side * 50f, 34f, side * 38f, 50f, side * 26f, 56f)
        path.lineTo(side * 21f + turn, 40f)
        path.cubicTo(side * 40f + turn, 26f, side * 40f + turn, -20f, inner + side * 4f, -30f)
        path.close()
        val light = 0.62f + 0.38f * bright.now
        fun gray(v: Int) = Color.rgb((v * light).toInt(), (v * light).toInt(), ((v + 5).coerceAtMost(255) * light).toInt())
        paint.color = OPAQUE
        paint.shader = LinearGradient(side * 54f, -60f, 0f, 44f, intArrayOf(gray(150), gray(244), gray(222), gray(128)),
            floatArrayOf(0f, 0.32f, 0.62f, 1f), Shader.TileMode.CLAMP)
        canvas.drawPath(path, paint)
        // Her own light on the inner edge
        paint.color = OPAQUE
        paint.shader = RadialGradient(turn, 2f, 52f, intArrayOf(eyeColor(0.6f * bright.now), eyeColor(0.22f * bright.now), 0), floatArrayOf(0.4f, 0.7f, 1f), Shader.TileMode.CLAMP)
        canvas.drawPath(path, paint)
        paint.shader = null
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 0.8f
        paint.color = 0x70000000
        canvas.drawPath(path, paint)
        // A seam
        path.reset()
        path.moveTo(side * 50f, -12f)
        path.quadTo(side * 44f, -16f, side * 36f + turn * 0.6f, -16f)
        canvas.drawPath(path, paint)
        paint.style = Paint.Style.FILL
    }

    private fun jaw(canvas: Canvas) {
        val drop = 2 + 7 * loud.now + 2 * droop.now
        val x = lookX.now * 5
        path.reset()
        path.moveTo(x - 19, 43 + drop)
        path.quadTo(x, 50 + drop, x + 19, 43 + drop)
        path.lineTo(x + 13, 60 + drop)
        path.quadTo(x, 68 + drop, x - 13, 60 + drop)
        path.close()
        paint.color = OPAQUE
        paint.shader = LinearGradient(0f, 42 + drop, 0f, 66 + drop, 0xffc9ccd2.toInt(), 0xff5b5e64.toInt(), Shader.TileMode.CLAMP)
        canvas.drawPath(path, paint)
        paint.shader = null
        paint.color = 0xff17181b.toInt()
        for (i in -2..2) {
            box.set(x + i * 5f - 1.2f, 51 + drop, x + i * 5f + 1.2f, 59 + drop)
            canvas.drawRoundRect(box, 1f, 1f, paint)
        }
    }

    private fun eye(canvas: Canvas, x: Float, y: Float) {
        val power = bright.now * (0.82f + 0.18f * loud.now)
        // Socket
        paint.color = OPAQUE
        paint.shader = RadialGradient(x, y, 34f, intArrayOf(0xff000000.toInt(), 0xff15171a.toInt(), 0xff3a3d42.toInt(), 0xff0a0b0c.toInt()), floatArrayOf(0f, 0.74f, 0.88f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(x, y, 33f, paint)
        paint.shader = null
        // Turning segments
        paint.style = Paint.Style.STROKE
        paint.strokeCap = Paint.Cap.BUTT
        paint.strokeWidth = 2.6f
        for (i in 0 until 8) {
            paint.color = eyeColor((0.25f + 0.6f * busy.now * ((i % 4) / 3f)) * bright.now)
            box.set(x - 27, y - 27, x + 27, y + 27)
            canvas.drawArc(box, spin + i * 45f, 30f, false, paint)
        }
        // How loud you are, while she listens
        paint.strokeWidth = 1.6f
        paint.color = eyeColor(0.9f * loud.now)
        canvas.drawCircle(x, y, 29.5f + 3 * loud.now, paint)
        paint.style = Paint.Style.FILL

        // The light itself, behind two lids
        canvas.save()
        val lid = 22 * (open.now * (1 - 0.95f * sin(closed * PI.toFloat() / 2))).coerceIn(0.02f, 1f)
        path.reset()
        box.set(x - 23, y - lid, x + 23, y + lid)
        path.addOval(box, Path.Direction.CW)
        canvas.clipPath(path)
        val size = 21 + 2.5f * loud.now
        paint.color = OPAQUE
        paint.shader = RadialGradient(x, y, size, intArrayOf(blend(eyeColor(1f), 0xfffff6d8.toInt(), power), blend(0xff1a0d02.toInt(), eyeColor(1f), power),
            blend(0xff120a02.toInt(), eyeColor(1f), power * 0.75f), blend(0xff0a0602.toInt(), eyeColor(1f), power * 0.28f)), floatArrayOf(0f, 0.34f, 0.72f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(x, y, size, paint)
        paint.shader = null
        // Lens rings and a reflection
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 0.9f
        paint.color = 0x55301500
        for (r in floatArrayOf(8f, 12.5f, 17f)) canvas.drawCircle(x, y, r, paint)
        paint.style = Paint.Style.FILL
        paint.color = 0x50ffffff
        canvas.drawCircle(x - 7 - lookX.now * 2, y - 8, 2.8f, paint)
        canvas.restore()

        // Glare over everything
        val reach = 46f + 26 * loud.now
        paint.color = OPAQUE
        paint.shader = RadialGradient(x, y, reach, intArrayOf(eyeColor(0.42f * power * open.now), eyeColor(0.12f * power * open.now), 0), floatArrayOf(0f, 0.5f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(x, y, reach, paint)
        paint.shader = null
    }

    private fun blend(a: Int, b: Int, t: Float): Int {
        val k = t.coerceIn(0f, 1f)
        fun mix(from: Int, to: Int) = (from + (to - from) * k).toInt()
        return Color.rgb(mix(Color.red(a), Color.red(b)), mix(Color.green(a), Color.green(b)), mix(Color.blue(a), Color.blue(b)))
    }

    private companion object {
        const val OPAQUE = 0xff000000.toInt()   // a shader is drawn with the alpha of the color before it
        const val DARK = 0xff17181b.toInt()
        const val STEEL = 0xff7d8188.toInt()
    }
}
