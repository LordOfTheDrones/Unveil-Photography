package unveil

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.min

/** Which part of the crop a finger holds: -1 and 1 are its left and right (top and bottom) edge; 0, 0 is all of it. */
data class Hold(val x: Int, val y: Int)

/** What is held at `at`: a corner or an edge within `reach`, or the inside; null outside. */
fun holdAt(box: Rect, at: Offset, reach: Float): Hold? {
    if (!box.inflate(reach).contains(at)) return null
    // in a small box both edges are near: the nearer one, and the middle stays free to move it
    fun side(v: Float, lo: Float, hi: Float) = min(reach, (hi - lo) / 3 + 1).let { r ->
        if (abs(v - lo) <= r || v < lo) -1 else if (abs(v - hi) <= r || v > hi) 1 else 0
    }
    return Hold(side(at.x, box.left, box.right), side(at.y, box.top, box.bottom))
}

/** The crop after its held part moved by `by`, within a photo of this size; all in the same pixels.
 *  ratio: the shape it keeps (width / height), 0 for any. */
fun dragged(box: Rect, hold: Hold, by: Offset, room: Size, ratio: Float, least: Float): Rect {
    if (hold == Hold(0, 0)) {
        val x = by.x.coerceIn(-box.left, room.width - box.right)
        val y = by.y.coerceIn(-box.top, room.height - box.bottom)
        return box.translate(x, y)
    }
    var (l, t, r, b) = box
    if (hold.x < 0) l = min(l + by.x, r - least).coerceAtLeast(0f)
    if (hold.x > 0) r = maxOf(r + by.x, l + least).coerceAtMost(room.width)
    if (hold.y < 0) t = min(t + by.y, b - least).coerceAtLeast(0f)
    if (hold.y > 0) b = maxOf(b + by.y, t + least).coerceAtMost(room.height)
    if (ratio <= 0f) return Rect(l, t, r, b)
    // keep the shape: a dragged edge leads, at a corner the smaller of the two; what isn't held stays where it is
    var w = r - l
    if (hold.x == 0 || hold.y != 0 && w / (b - t) > ratio) w = (b - t) * ratio
    val middle = box.center
    fun most(side: Int, lo: Float, hi: Float, mid: Float, all: Float) =
        if (side < 0) hi else if (side > 0) all - lo else 2 * min(mid, all - mid)
    w = minOf(w, most(hold.x, box.left, box.right, middle.x, room.width), most(hold.y, box.top, box.bottom, middle.y, room.height) * ratio)
    val h = w / ratio
    fun start(side: Int, lo: Float, hi: Float, mid: Float, size: Float) = if (side < 0) hi - size else if (side > 0) lo else mid - size / 2
    val x = start(hold.x, box.left, box.right, middle.x, w)
    val y = start(hold.y, box.top, box.bottom, middle.y, h)
    return Rect(x, y, x + w, y + h)
}

/** Over the whole photo, which is at `place`: what stays, with handles to drag. */
@Composable
fun CropBox(model: Model, edit: Edit, place: Rect, modifier: Modifier) {
    val crop = model.framing ?: edit.crop
    val box = Rect(place.left + crop[0] * place.width, place.top + crop[1] * place.height,
        place.left + crop[2] * place.width, place.top + crop[3] * place.height)
    val now by rememberUpdatedState(box.translate(-place.left, -place.top))
    val ratio by rememberUpdatedState(edit.ratio)
    Canvas(modifier.semantics { contentDescription = "The crop. Drag its corners, its edges, or the whole of it." }
        .pointerInput(place) {
            var hold: Hold? = null
            var from = Rect.Zero
            var moved = Offset.Zero
            var last: FloatArray? = null
            val finish = { last?.let { model.crop(it) }; last = null; hold = null }
            detectDragGestures(
                onDragStart = { at ->
                    from = now
                    moved = Offset.Zero
                    hold = holdAt(from, at - place.topLeft, 32.dp.toPx())
                },
                onDragEnd = { finish() }, onDragCancel = { finish() }) { change, by ->
                val h = hold ?: return@detectDragGestures
                change.consume()
                moved += by
                val r = dragged(from, h, moved, place.size, ratio, 40.dp.toPx())
                last = floatArrayOf(r.left / place.width, r.top / place.height, r.right / place.width, r.bottom / place.height)
                model.framing = last
            }
        }) {
        val shade = Color(0xA0000000)
        drawRect(shade, place.topLeft, Size(place.width, box.top - place.top))
        drawRect(shade, Offset(place.left, box.bottom), Size(place.width, place.bottom - box.bottom))
        drawRect(shade, Offset(place.left, box.top), Size(box.left - place.left, box.height))
        drawRect(shade, Offset(box.right, box.top), Size(place.right - box.right, box.height))
        for (k in 1..2) {
            val x = box.left + box.width * k / 3
            val y = box.top + box.height * k / 3
            drawLine(Color(0x80FFFFFF), Offset(x, box.top), Offset(x, box.bottom))
            drawLine(Color(0x80FFFFFF), Offset(box.left, y), Offset(box.right, y))
        }
        drawRect(Color.White, box.topLeft, box.size, style = Stroke(1.5.dp.toPx()))
        val arm = min(18.dp.toPx(), min(box.width, box.height) / 3)
        for ((c, x, y) in listOf(Triple(box.topLeft, 1, 1), Triple(box.topRight, -1, 1), Triple(box.bottomLeft, 1, -1), Triple(box.bottomRight, -1, -1))) {
            drawLine(Color.White, c, c + Offset(x * arm, 0f), 4.dp.toPx())
            drawLine(Color.White, c, c + Offset(0f, y * arm), 4.dp.toPx())
        }
    }
}

/** The crop tab. */
@Composable
fun Crop(model: Model, choices: Choices, edit: Edit) {
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        choices.aspects.forEach { Chip(it, edit.aspect == it) { model.aspect(it) } }
    }
    Hint("${edit.width} x ${edit.height} pixels, from ${edit.wholeWidth} x ${edit.wholeHeight}")
    val (straighten, tilts) = choices.section("Frame").sliders.let { it.first() to it.drop(1) }
    SliderRow(model, straighten)
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ model.level("level") }) { Text("Auto straighten") }
        OutlinedButton({ model.level("upright") }) { Text("Auto upright") }
        OutlinedButton({ model.level("none") }) { Text("Reset crop") }
    }
    tilts.forEach { SliderRow(model, it) }
}
