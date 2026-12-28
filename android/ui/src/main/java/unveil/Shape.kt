package unveil

import androidx.compose.ui.geometry.Offset
import org.json.JSONObject
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin

/** A gradient (full effect at `a`, none at `b`) or an ellipse (middle `a`) of a mask, in pixels of the
 *  finished photo. at: which of the mask's shapes it is. */
data class Shape(val at: Int, val gradient: Boolean, val a: Offset, val b: Offset = Offset.Zero, val rx: Float = 0f, val ry: Float = 0f,
    val angle: Float = 0f, val feather: Float = 0.3f, val invert: Boolean = false) {

    enum class Handle { A, B, MIDDLE, RX, RY, FEATHER }

    private fun out(along: Float, across: Float) = (angle * PI / 180).toFloat().let {
        a + Offset(cos(it) * along - sin(it) * across, sin(it) * along + cos(it) * across)
    }

    /** What a finger can take hold of. */
    val handles: Map<Handle, Offset>
        get() = if (gradient) mapOf(Handle.A to a, Handle.B to b, Handle.MIDDLE to (a + b) / 2f)
        else mapOf(Handle.MIDDLE to a, Handle.RX to out(rx, 0f), Handle.RY to out(0f, ry), Handle.FEATHER to out(rx * (1 - feather), 0f))

    /** This shape after a handle was dragged by `by`. */
    fun dragged(handle: Handle, by: Offset): Shape {
        val to = handles.getValue(handle) + by
        val far = (to - a).getDistance()
        return when (handle) {
            Handle.A -> copy(a = a + by)
            Handle.B -> copy(b = b + by)
            Handle.MIDDLE -> copy(a = a + by, b = b + by)
            Handle.RX -> copy(rx = maxOf(2f, far), angle = (atan2(to.y - a.y, to.x - a.x) * 180 / PI).toFloat())
            Handle.RY -> copy(ry = maxOf(2f, far))
            Handle.FEATHER -> copy(feather = (1 - far / maxOf(rx, 1f)).coerceIn(0f, 0.99f))
        }
    }

    fun json(): String = (if (gradient) JSONObject(mapOf("type" to "gradient", "x1" to a.x, "y1" to a.y, "x2" to b.x, "y2" to b.y))
        else JSONObject(mapOf("type" to "ellipse", "x" to a.x, "y" to a.y, "rx" to rx, "ry" to ry, "angle" to angle, "feather" to feather,
            "invert" to invert))).toString()

    companion object {
        fun of(j: JSONObject): Shape {
            fun n(key: String) = j.getDouble(key).toFloat()
            val at = j.getInt("at")
            return if (j.getString("type") == "gradient") Shape(at, true, Offset(n("x1"), n("y1")), Offset(n("x2"), n("y2")))
            else Shape(at, false, Offset(n("x"), n("y")), rx = n("rx"), ry = n("ry"), angle = n("angle"), feather = n("feather"),
                invert = j.optBoolean("invert"))
        }
    }
}
