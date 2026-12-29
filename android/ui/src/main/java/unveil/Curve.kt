package unveil

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlin.math.abs

/** A point of a curve: x from dark to bright in the photo, y what becomes of it; 0 to 255. */
data class Point(val x: Float, val y: Float)

/** The curve through the points at x: curve_table in engine/ir_grade.py, only to draw it here. */
fun curveAt(points: List<Point>, x: Float): Float {
    val n = points.size
    if (x <= points[0].x) return points[0].y
    if (x >= points[n - 1].x) return points[n - 1].y
    val h = FloatArray(n - 1) { points[it + 1].x - points[it].x }
    val d = FloatArray(n - 1) { (points[it + 1].y - points[it].y) / h[it] }
    fun end(h0: Float, h1: Float, d0: Float, d1: Float): Float {
        val s = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        return if (s * d0 <= 0) 0f else if (d0 * d1 <= 0 && abs(s) > 3 * abs(d0)) 3 * d0 else s
    }
    val m = FloatArray(n) { i ->
        when {
            n == 2 -> d[0]
            i == 0 -> end(h[0], h[1], d[0], d[1])
            i == n - 1 -> end(h[n - 2], h[n - 3], d[n - 2], d[n - 3])
            d[i - 1] * d[i] <= 0 -> 0f
            else -> {
                val a = 2 * h[i] + h[i - 1]
                val b = h[i] + 2 * h[i - 1]
                (a + b) / (a / d[i - 1] + b / d[i])
            }
        }
    }
    val k = points.indexOfLast { it.x <= x }.coerceIn(0, n - 2)
    val s = (x - points[k].x) / h[k]
    val y = points[k].y * (1 + 2 * s) * (1 - s) * (1 - s) + h[k] * m[k] * s * (1 - s) * (1 - s) +
        points[k + 1].y * s * s * (3 - 2 * s) + h[k] * m[k + 1] * s * s * (s - 1)
    return y.coerceIn(0f, 255f)
}

private val STRAIGHT = listOf(Point(0f, 0f), Point(255f, 255f))
private val INK = mapOf("rgb" to Skin.text, "r" to Color(0xFFEF6A63), "g" to Color(0xFF62C46A), "b" to Color(0xFF6D9CF2))
private const val MOST = 16

/** The curves tab. Touch the curve to add a point, or a point to move it. */
@Composable
fun Curves(model: Model, choices: Choices, edit: Edit) {
    val channel = model.channel
    fun of(c: String) = model.bending?.takeIf { it.first == c }?.second ?: edit.curves[c] ?: STRAIGHT
    var chosen by remember(channel, edit.id) { mutableStateOf<Int?>(null) }
    val points = of(channel)
    val now by rememberUpdatedState(points)
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        choices.curves.forEach { (c, name) ->
            Chip(if (of(c) != STRAIGHT) "$name \u2022" else name, c == channel) { model.channel = c }
        }
    }
    Canvas(Modifier.fillMaxWidth().height(210.dp).padding(horizontal = 16.dp, vertical = 6.dp)
        .semantics { contentDescription = "Curve" }
        .pointerInput(channel, edit.id) {
            val edge = 12.dp.toPx()
            fun from(at: Offset) = Point(((at.x - edge) / (size.width - 2 * edge) * 255).coerceIn(0f, 255f),
                ((size.height - edge - at.y) / (size.height - 2 * edge) * 255).coerceIn(0f, 255f))
            fun distance(p: Point, at: Offset) = (Offset(edge + p.x / 255 * (size.width - 2 * edge),
                size.height - edge - p.y / 255 * (size.height - 2 * edge)) - at).getDistance()
            awaitEachGesture {
                val down = awaitFirstDown()
                down.consume()
                var line = now
                val near = line.indices.minBy { distance(line[it], down.position) }
                val i: Int
                val before = line
                if (distance(line[near], down.position) <= 26.dp.toPx()) i = near
                else {
                    val p = from(down.position)
                    if (line.size >= MOST || line.any { abs(it.x - p.x) < 2 }) return@awaitEachGesture
                    i = line.indexOfFirst { it.x > p.x }.let { if (it < 0) line.size else it }
                    line = line.toMutableList().apply { add(i, p) }
                    model.bend(channel, line, false)
                }
                chosen = i
                // a point moves with the finger, not to it: it stays in sight
                val off = down.position - Offset(edge + line[i].x / 255 * (size.width - 2 * edge),
                    size.height - edge - line[i].y / 255 * (size.height - 2 * edge))
                drag(down.id) {
                    it.consume()
                    val p = from(it.position - off)
                    val lo = if (i > 0) line[i - 1].x + 2 else 0f
                    val hi = if (i < line.size - 1) line[i + 1].x - 2 else 255f
                    line = line.toMutableList().apply { set(i, Point(p.x.coerceIn(minOf(lo, hi), hi), p.y)) }
                    model.bend(channel, line, false)
                }
                if (line != before) model.bend(channel, line, true)
            }
        }) {
        val edge = 12.dp.toPx()
        val room = Size(size.width - 2 * edge, size.height - 2 * edge)
        fun at(x: Float, y: Float) = Offset(edge + x / 255 * room.width, edge + room.height - y / 255 * room.height)
        drawRect(Skin.background, Offset(edge, edge), room)
        for (f in listOf(64f, 128f, 192f)) {
            drawLine(Skin.field, at(f, 0f), at(f, 255f))
            drawLine(Skin.field, at(0f, f), at(255f, f))
        }
        drawLine(Skin.track, at(0f, 0f), at(255f, 255f), pathEffect = PathEffect.dashPathEffect(floatArrayOf(12f, 12f)))
        for (c in INK.keys.filter { it != channel && of(it) != STRAIGHT } + channel) {
            val line = of(c)
            val path = Path()
            for (x in 0..255 step 3) at(x.toFloat(), curveAt(line, x.toFloat())).let { if (x == 0) path.moveTo(it.x, it.y) else path.lineTo(it.x, it.y) }
            drawPath(path, INK[c]!!.copy(alpha = if (c == channel) 1f else 0.45f), style = Stroke((if (c == channel) 2.5 else 1.5).dp.toPx()))
        }
        points.forEachIndexed { i, p ->
            drawCircle(Skin.background, 9.dp.toPx(), at(p.x, p.y))
            drawCircle(if (i == chosen) Skin.gold else INK[channel]!!, 7.dp.toPx(), at(p.x, p.y))
        }
    }
    Row(Modifier.padding(horizontal = 8.dp)) {
        val i = chosen
        TextButton({ chosen = null; model.bend(channel, points.filterIndexed { k, _ -> k != i }, true) },
            enabled = i != null && i in 1 until points.size - 1) { Text("Remove point") }
        TextButton({ chosen = null; model.bend(channel, STRAIGHT, true) }, enabled = points != STRAIGHT) { Text("Straighten curve") }
    }
    Hint("Touch the curve to add a point, then drag it. Up is brighter; dark is on the left.")
}
