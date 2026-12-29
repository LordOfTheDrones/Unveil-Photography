package unveil

import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.unit.dp

/** What one finger does on the photo. Places are in pixels of the finished photo; `near` is how far a
 *  finger may be beside something, in the same pixels. */
abstract class PhotoTool(protected val model: Model) {
    /** A finger starts to move here: true when the tool takes it, false to move the photo. */
    abstract fun start(at: Offset, near: Float): Boolean
    abstract fun move(at: Offset)
    abstract fun end()
    abstract fun cancel()
    abstract fun tap(at: Offset, near: Float)

    /** Draw it over the photo. place: from the photo to the view; scale: the view's pixels for one of the photo's. */
    abstract fun DrawScope.draw(place: (Offset) -> Offset, scale: Float)

    /** The line being painted. */
    protected var line by mutableStateOf<List<Offset>>(emptyList())

    protected fun DrawScope.drawLine(place: (Offset) -> Offset, wide: Float, colour: Color) {
        if (line.isEmpty()) return
        val path = Path().apply {
            line.map(place).forEachIndexed { i, p -> if (i == 0) moveTo(p.x, p.y) else lineTo(p.x, p.y) }
            if (line.size == 1) place(line[0]).let { lineTo(it.x + 0.1f, it.y) }
        }
        drawPath(path, colour, style = Stroke(wide, cap = StrokeCap.Round, join = StrokeJoin.Round))
    }

    protected fun DrawScope.ring(at: Offset, r: Float, colour: Color, dashed: Boolean = false) {
        val dash = if (dashed) PathEffect.dashPathEffect(floatArrayOf(5.dp.toPx(), 4.dp.toPx())) else null
        drawCircle(Color.Black.copy(alpha = 0.6f), r, at, style = Stroke(3.5.dp.toPx(), pathEffect = dash))
        drawCircle(colour, r, at, style = Stroke(1.5.dp.toPx(), pathEffect = dash))
    }
}

/** Tap a spot to remove it, drag its circle or the dashed one it copies from; or paint over an area. */
class RetouchTool(model: Model) : PhotoTool(model) {
    private class Held(val spot: Int, val source: Boolean, val grip: Offset)

    private var held by mutableStateOf<Held?>(null)
    private var now by mutableStateOf(Offset.Zero)
    private val filling get() = model.spotKind == "fill"
    private val spots get() = model.edit?.spots.orEmpty()

    private fun hit(at: Offset, near: Float): Held? {
        val chosen = spots.getOrNull(model.spot)
        if (chosen?.source != null && (at - chosen.source).getDistance() <= maxOf(chosen.r, near) &&
            (at - chosen.source).getDistance() < (at - chosen.at).getDistance()) return Held(model.spot, true, chosen.source - at)
        val i = spots.indices.filter { spots[it].kind != "fill" && (at - spots[it].at).getDistance() <= maxOf(spots[it].r, near) }
            .minByOrNull { (at - spots[it].at).getDistance() } ?: return null
        return Held(i, false, spots[i].at - at)
    }

    override fun start(at: Offset, near: Float): Boolean {
        if (filling) line = listOf(at)
        else {
            held = hit(at, near) ?: return false
            now = at + held!!.grip
            if (!held!!.source) model.chooseSpot(held!!.spot)
        }
        return true
    }

    override fun move(at: Offset) {
        if (filling) line = line + at else held?.let { now = at + it.grip }
    }

    override fun end() {
        if (filling) model.fill(line) else held?.let { model.moveSpot(it.spot, it.source, now) }
        cancel()
    }

    override fun cancel() {
        line = emptyList()
        held = null
    }

    override fun tap(at: Offset, near: Float) {
        if (filling) {
            // an area that is there already is chosen, to take it back or fill it another way
            val i = spots.indexOfLast { it.kind == "fill" && (at - it.at).getDistance() <= maxOf(it.r, near) }
            if (i >= 0 && i != model.spot) model.chooseSpot(i) else model.fill(listOf(at))
        } else hit(at, near / 2)?.let { model.chooseSpot(it.spot) } ?: model.addSpot(at)
    }

    override fun DrawScope.draw(place: (Offset) -> Offset, scale: Float) {
        val whole = model.edit?.wholeWidth ?: return
        spots.forEachIndexed { i, s ->
            val h = held?.takeIf { it.spot == i }
            val at = place(if (h != null && !h.source) now else s.at)
            val r = maxOf(s.r * scale, 5.dp.toPx())
            val chosen = i == model.spot
            ring(at, r, if (chosen) Skin.gold else Color.White, s.kind == "fill")
            if (chosen && s.source != null) {
                val from = place(if (h != null && h.source) now else s.source)
                drawLine(Color.White.copy(alpha = 0.7f), from, at, 1.dp.toPx())
                ring(from, r, Color.White, dashed = true)
            }
        }
        drawLine(place, 2 * model.tool("fill") / 100 * whole * scale, Skin.accent.copy(alpha = 0.55f))
    }
}

/** Paint a mask, drag the handles of its shapes, or pick an object. */
class MaskTool(model: Model) : PhotoTool(model) {
    private var from: Shape? = null
    private var handle = Shape.Handle.MIDDLE
    private var began = Offset.Zero
    private val painting get() = model.finger == Finger.PAINT || model.finger == Finger.ERASE
    private val picking get() = model.finger == Finger.OBJECT && (model.newObject || model.mask >= 0)
    private var box by mutableStateOf<Pair<Offset, Offset>?>(null)
    private val shapes get() = model.edit?.masks?.getOrNull(model.mask)?.shapes.orEmpty()
        .map { s -> model.shaping?.takeIf { it.at == s.at } ?: s }

    private fun hit(at: Offset, near: Float) = shapes.flatMap { s -> s.handles.map { Triple(s, it.key, (it.value - at).getDistance()) } }
        .filter { it.third <= near }.minByOrNull { it.third }

    override fun start(at: Offset, near: Float): Boolean {
        if (picking) {
            box = at to at
            return true
        }
        if (model.mask < 0) return false
        if (painting) {
            line = listOf(at)
            return true
        }
        val (shape, what) = hit(at, near) ?: return false
        from = shape
        handle = what
        began = at
        model.shape = shape.at
        return true
    }

    override fun move(at: Offset) {
        if (box != null) box = box!!.first to at else if (painting) line = line + at else from?.let { model.drag(it.dragged(handle, at - began), false) }
    }

    override fun end() {
        val b = box
        if (b != null) model.boxObject(b.first, b.second) else if (painting) model.paint(line) else model.shaping?.let { model.drag(it, true) }
        line = emptyList()
        box = null
        from = null
    }

    override fun cancel() {
        line = emptyList()
        box = null
        from?.let { model.drag(it, true) }          // a second finger came down: back to where it was
        from = null
    }

    override fun tap(at: Offset, near: Float) {
        if (picking) return model.tapObject(at).let { }
        if (model.mask < 0) return
        if (painting) model.paint(listOf(at)) else hit(at, near)?.let { model.shape = it.first.at }
    }

    override fun DrawScope.draw(place: (Offset) -> Offset, scale: Float) {
        val whole = model.edit?.wholeWidth ?: return
        if (model.finger == Finger.MOVE) for (s in shapes) {
            val colour = if (s.at == model.shape) Skin.gold else Color.White
            if (s.gradient) {
                val (a, b) = place(s.a) to place(s.b)
                val along = b - a
                val across = Offset(-along.y, along.x) * ((size.width + size.height) / maxOf(along.getDistance(), 1f))
                for ((p, dash) in listOf(a to null, b to floatArrayOf(8.dp.toPx(), 6.dp.toPx()))) {
                    val effect = dash?.let { PathEffect.dashPathEffect(it) }
                    drawLine(Color.Black.copy(alpha = 0.6f), p - across, p + across, 3.5.dp.toPx(), pathEffect = effect)
                    drawLine(colour, p - across, p + across, 1.5.dp.toPx(), pathEffect = effect)
                }
                drawLine(colour, a, b, 1.dp.toPx())
            } else rotate(s.angle, place(s.a)) {
                for ((k, dash) in listOf(1f to null, 1 - s.feather to floatArrayOf(8.dp.toPx(), 6.dp.toPx()))) {
                    val r = Size(s.rx * scale * k, s.ry * scale * k)
                    val effect = dash?.let { PathEffect.dashPathEffect(it) }
                    val corner = place(s.a) - Offset(r.width, r.height)
                    drawOval(Color.Black.copy(alpha = 0.6f), corner, r * 2f, style = Stroke(3.5.dp.toPx(), pathEffect = effect))
                    drawOval(colour, corner, r * 2f, style = Stroke(1.5.dp.toPx(), pathEffect = effect))
                }
            }
            for ((h, p) in s.handles) {
                val r = (if (h == Shape.Handle.FEATHER) 6 else 9).dp.toPx()
                drawCircle(Color.Black.copy(alpha = 0.6f), r + 1.dp.toPx(), place(p))
                drawCircle(if (h == Shape.Handle.MIDDLE) Skin.accent else Color.White, r, place(p))
            }
        }
        box?.let { (a, b) ->
            val (p, q) = place(a) to place(b)
            val corner = Offset(minOf(p.x, q.x), minOf(p.y, q.y))
            val size = Size(kotlin.math.abs(q.x - p.x), kotlin.math.abs(q.y - p.y))
            drawRect(Color.Black.copy(alpha = 0.6f), corner, size, style = Stroke(3.5.dp.toPx()))
            drawRect(Skin.gold, corner, size, style = Stroke(1.5.dp.toPx()))
        }
        if (picking && !model.newObject) model.edit?.masks?.getOrNull(model.mask)?.smart?.lastOrNull { it.kind == "object" }?.points
            ?.forEach { (at, on) ->
                drawCircle(Color.Black.copy(alpha = 0.6f), 7.dp.toPx(), place(at))
                drawCircle(if (on) Skin.gold else Color.White, 5.5.dp.toPx(), place(at))
                if (!on) drawCircle(Color.Black, 2.5.dp.toPx(), place(at))
            }
        drawLine(place, 2 * model.tool("brush") / 100 * whole * scale,
            (if (model.finger == Finger.ERASE) Color.Black else Color(0xFFFF3030)).copy(alpha = 0.45f))
    }
}

/** One finger works with the tool, or moves the photo where the tool has nothing to do; two fingers zoom and move.
 *  on: from the view to the photo. change: as detectTransformGestures. */
suspend fun PointerInputScope.detectTool(tool: PhotoTool, on: (Offset) -> Offset, scale: () -> Float,
    change: (at: Offset, by: Offset, times: Float) -> Unit) = awaitEachGesture {
    val down = awaitFirstDown()
    down.consume()
    val near = 24.dp.toPx()
    var started = false
    var working = false
    var zooming = false
    try {
        while (true) {
            val event = awaitPointerEvent()
            val fingers = event.changes.filter { it.pressed }
            if (fingers.isEmpty()) break
            if (fingers.size > 1) {
                if (working) tool.cancel()
                working = false
                zooming = true
                val by = event.calculatePan()
                change(event.calculateCentroid(useCurrent = false), by, event.calculateZoom())
            } else if (!zooming) {
                val now = fingers[0]
                if (!started && (now.position - down.position).getDistance() > viewConfiguration.touchSlop) {
                    started = true
                    working = tool.start(on(down.position), near / scale())
                }
                if (working) tool.move(on(now.position))
                else if (started) change(now.previousPosition, now.position - now.previousPosition, 1f)
            }
            event.changes.forEach { it.consume() }
        }
        if (working) tool.end() else if (!started && !zooming) tool.tap(on(down.position), near / scale())
        working = false
    } finally {
        if (working) tool.cancel()
    }
}
