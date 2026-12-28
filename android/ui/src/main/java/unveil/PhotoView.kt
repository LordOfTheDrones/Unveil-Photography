package unveil

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.toSize
import kotlinx.coroutines.delay
import kotlin.math.min
import kotlin.math.roundToInt

/** The photo: pinch or double-tap to zoom, drag to move, hold to see it as it was. */
@Composable
fun PhotoView(model: Model, modifier: Modifier = Modifier) {
    val edit = model.edit ?: return
    val shape = if (edit.framing) IntSize(edit.wholeWidth, edit.wholeHeight) else IntSize(edit.width, edit.height)
    val key = listOf(edit.id, edit.framing, shape)                          // another frame starts unzoomed
    var room by remember { mutableStateOf(Size.Zero) }
    var zoom by remember(key) { mutableFloatStateOf(1f) }               // 1: the whole photo fits
    var middle by remember(key) { mutableStateOf(Offset(0.5f, 0.5f)) }  // the place on the photo in the middle
    var holding by remember { mutableStateOf(false) }
    val photo = shape.toSize()
    val picking by rememberUpdatedState(model.picking)

    val fit by rememberUpdatedState(if (room == Size.Zero) 0f else min(room.width / photo.width, room.height / photo.height))

    /** Where the whole photo is, in pixels of the view. */
    fun place(): Rect {
        val size = photo * (fit * zoom)
        fun edge(room: Float, size: Float, middle: Float) =
            if (size <= room) (room - size) / 2 else (room / 2 - middle * size).coerceIn(room - size, 0f)
        return Rect(Offset(edge(room.width, size.width, middle.x), edge(room.height, size.height, middle.y)), size)
    }

    /** Zoom, keeping the place under `at` where it is, moved by `by`. */
    fun change(at: Offset, by: Offset, times: Float) {
        val p = place()
        if (p.width <= 0f) return
        val on = Offset((at.x - p.left) / p.width, (at.y - p.top) / p.height)
        zoom = (zoom * times).coerceIn(1f, maxOf(4f, 3f / fit))
        val size = photo * (fit * zoom)
        val left = at.x + by.x - on.x * size.width
        val top = at.y + by.y - on.y * size.height
        middle = Offset(((room.width / 2 - left) / size.width).coerceIn(0f, 1f), ((room.height / 2 - top) / size.height).coerceIn(0f, 1f))
    }

    // once the fingers rest: the part on the screen at full detail
    LaunchedEffect(key, zoom, middle, room) {
        val p = place()
        if (edit.framing || p.width <= Worth.PREVIEW * 1.05f && p.height <= Worth.PREVIEW * 1.05f || room == Size.Zero) {
            model.look(null, 0)
        } else {
            delay(150)
            model.look(floatArrayOf((-p.left / p.width).coerceIn(0f, 1f), (-p.top / p.height).coerceIn(0f, 1f),
                ((room.width - p.left) / p.width).coerceIn(0f, 1f), ((room.height - p.top) / p.height).coerceIn(0f, 1f)),
                min(room.width, p.width).roundToInt())
        }
    }

    if (edit.framing) {
        Box(modifier.onSizeChanged { room = it.toSize() }) {
            // room for the handles around the photo
            val edge = with(LocalDensity.current) { 14.dp.toPx() }
            val fits = min((room.width - 2 * edge) / photo.width, (room.height - 2 * edge) / photo.height)
            if (fits > 0) {
                val size = photo * fits
                val at = Rect(Offset((room.width - size.width) / 2, (room.height - size.height) / 2), size)
                Canvas(Modifier.fillMaxSize()) { model.picture?.let { put(it, at) } }
                CropBox(model, edit, at, Modifier.fillMaxSize())
            }
        }
        return
    }
    val tool = remember(model.tab, edit.id) {
        when (model.tab) {
            Tab.RETOUCH -> RetouchTool(model)
            Tab.MASKS -> MaskTool(model)
            else -> null
        }
    }
    Canvas(modifier.clipToBounds().onSizeChanged { room = it.toSize() }
        .semantics { contentDescription = when (model.tab) {
            Tab.RETOUCH -> "The photo. Tap a spot to remove it, pinch to zoom."
            Tab.MASKS -> "The photo. Paint or drag the mask with one finger, pinch to zoom."
            else -> "The photo. Hold to see it as it was, pinch to zoom."
        } }
        .pointerInput(key, tool) {
            if (tool == null) detectTransformGestures { at, by, times, _ -> change(at - by, by, times) }
            else detectTool(tool, { at -> place().let { p -> Offset((at.x - p.left) / (fit * zoom), (at.y - p.top) / (fit * zoom)) } },
                { fit * zoom }, ::change)
        }
        .pointerInput(key, tool) {
            if (tool == null) detectTapGestures(
                onPress = { tryAwaitRelease(); holding = false },
                onLongPress = { if (!picking) holding = true },
                onDoubleTap = { at ->
                    if (zoom > 1.01f) { zoom = 1f; middle = Offset(0.5f, 0.5f) }
                    else change(at, Offset.Zero, maxOf(2f, min(1f / fit, 6f)))
                },
                onTap = { at ->
                    val p = place()
                    if (picking && p.contains(at)) model.pick((at.x - p.left) / p.width, (at.y - p.top) / p.height)
                })
        }) {
        val p = place()
        val whole = (if (holding) model.original else model.picture) ?: return@Canvas
        put(whole, p)
        val part = model.area
        if (part != null && !holding) put(part.picture, Rect(p.left + part.left * p.width, p.top + part.top * p.height,
            p.left + part.right * p.width, p.top + part.bottom * p.height))
        tool?.run { draw({ at -> Offset(p.left + at.x * fit * zoom, p.top + at.y * fit * zoom) }, fit * zoom) }
    }
}

private object Worth {
    /** The long edge of the whole photo's picture (PREVIEW in unveil_phone.py): larger than this needs more detail. */
    const val PREVIEW = 1800f
}

private fun DrawScope.put(picture: android.graphics.Bitmap, at: Rect) {
    val left = at.left.roundToInt()
    val top = at.top.roundToInt()
    drawImage(picture.asImageBitmap(), dstOffset = IntOffset(left, top),
        dstSize = IntSize(at.right.roundToInt() - left, at.bottom.roundToInt() - top), filterQuality = FilterQuality.Medium)
}
