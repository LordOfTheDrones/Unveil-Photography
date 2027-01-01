package unveil

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

/** Everything on the screen: the start screen, or the open photo with its tools. */
@Composable
fun App(model: Model) = UnveilTheme {
    val context = LocalContext.current
    val notes = remember { SnackbarHostState() }
    val note = model.note
    LaunchedEffect(note) {
        if (note == null) return@LaunchedEffect
        val done = notes.showSnackbar(note.text, if (note.share != null) "Share" else null, duration = SnackbarDuration.Long)
        if (done == SnackbarResult.ActionPerformed && note.share != null) context.startActivity(Intent.createChooser(
            Intent(Intent.ACTION_SEND).setType(note.type).putExtra(Intent.EXTRA_STREAM, note.share)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null))
        if (model.note === note) model.note = null
    }
    Surface(Modifier.fillMaxSize(), color = Skin.background) {
        Box(Modifier.safeDrawingPadding()) {
            if (model.edit == null) Start(model) else Editor(model)
            model.busy?.let { Busy(it, model.progress, model.edit != null, model::stopDownload.takeIf { model.stoppable }) }
            SnackbarHost(notes, Modifier.align(Alignment.BottomCenter))
            model.letter?.let { EditFileLetter(it) { model.letter = null } }
            model.other?.let { (from, name) -> OtherPhoto(model, from, name) { model.other = null } }
        }
    }
}

/** What came of an edit file, when there is something to know about it. */
@Composable
private fun EditFileLetter(text: String, close: () -> Unit) =
    AlertDialog(close, title = { Text("Edit file") }, text = { Text(text, Modifier.verticalScroll(rememberScrollState())) },
        confirmButton = { TextButton(close) { Text("OK") } })

@Composable
private fun OtherPhoto(model: Model, from: android.net.Uri, name: String, close: () -> Unit) =
    AlertDialog(close, title = { Text("An edit of another photo") },
        text = { Text("This edit was made for $name, and it waits for that photo. The open photo isn't the same file. Use it here as well? " +
            "Masks, spots and the crop only fit if it is the same picture.") },
        confirmButton = { TextButton({ close(); model.takeAnyway(from) }) { Text("Use it here") } },
        dismissButton = { TextButton(close) { Text("No") } })

/** Covers the screen while there is something to wait for. */
@Composable
private fun Busy(words: String, progress: Float?, overPhoto: Boolean, stop: (() -> Unit)?) {
    Box(Modifier.fillMaxSize().background(Skin.background.copy(alpha = if (overPhoto) 0.55f else 0.85f)).noTouch(), Alignment.Center) {
        Waiting(words) {
            val bar = Modifier.padding(top = 12.dp).width(200.dp)
            if (progress == null) LinearProgressIndicator(bar, trackColor = Skin.track)
            else {
                val now by animateFloatAsState(progress, tween(350), label = "progress")
                LinearProgressIndicator({ now }, bar, trackColor = Skin.track, drawStopIndicator = {})
            }
            if (stop != null) TextButton(stop, Modifier.align(Alignment.End)) { Text("Cancel") }
        }
    }
}

/** Over the photo while it catches up with a change, when that takes long enough to notice. Everything still works. */
@Composable
private fun BoxScope.Updating(model: Model) {
    var shown by remember { mutableStateOf(false) }
    val now = model.updating && model.busy == null
    LaunchedEffect(now) {
        delay(if (now) 300 else 150)             // no flicker: not for quick changes, and not off between two steps of one
        shown = now
    }
    if (shown && model.busy == null) Box(Modifier.align(Alignment.TopCenter).padding(top = 12.dp)) { Waiting("Updating the photo") }
}

@Composable
private fun Waiting(words: String, bar: @Composable ColumnScope.() -> Unit = {}) {
    Surface(Modifier.semantics { liveRegion = LiveRegionMode.Polite }, shape = MaterialTheme.shapes.extraLarge, color = Skin.field,
        shadowElevation = 6.dp) {
        Column(Modifier.padding(horizontal = 18.dp, vertical = 12.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.5.dp)
                Text("$words...", style = MaterialTheme.typography.bodyMedium)
            }
            bar()
        }
    }
}

// ================================================================ start
@Composable
private fun Start(model: Model) {
    var about by rememberSaveable { mutableStateOf(false) }
    var forget by remember { mutableStateOf<Recent?>(null) }
    // every kind of file: Android doesn't know all RAW files as pictures
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { it?.let(model::openFile) }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, top = 8.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Image(androidx.compose.ui.res.painterResource(R.drawable.icon), null, Modifier.size(32.dp))
            Text("Unveil", Modifier.weight(1f).padding(start = 12.dp), style = MaterialTheme.typography.titleLarge)
            TextButton({ about = true }) { Text("About") }
        }
        Button({ pick.launch(arrayOf("*/*")) }, Modifier.fillMaxWidth().padding(16.dp).height(52.dp), enabled = model.choices != null) {
            Text("Open photo")
        }
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
            OutlinedButton({ pick.launch(arrayOf("*/*")) }, Modifier.weight(1f), enabled = model.choices != null) { Text("Open edit file") }
            OutlinedButton({ model.saveEdits(true) }, Modifier.weight(1f), enabled = model.choices != null && model.recent.isNotEmpty()) {
                Text("Save all edits")
            }
        }
        if (model.recent.isEmpty()) Column(Modifier.fillMaxSize().padding(32.dp), Arrangement.Center, Alignment.CenterHorizontally) {
            Text("Infrared photos, developed on your phone", textAlign = TextAlign.Center, style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(8.dp))
            Text("Open a RAW photo or a JPEG. Your photos are never changed: edits are kept in the app, and Save makes a new JPEG.",
                textAlign = TextAlign.Center, color = Skin.muted)
        } else {
            Text("Recent", Modifier.padding(start = 16.dp, top = 12.dp), style = MaterialTheme.typography.titleSmall)
            RecentPhotos(model, { model.open(android.net.Uri.parse(it.uri)) }) { forget = it }
        }
    }
    if (about) About(model) { about = false }
    forget?.let { photo ->
        AlertDialog({ forget = null }, title = { Text(photo.name) },
            text = { Text("Take this photo off the list? The photo stays, and so does its edit.") },
            confirmButton = { TextButton({ model.forget(photo); forget = null }) { Text("Take off") } },
            dismissButton = { TextButton({ forget = null }) { Text("Cancel") } })
    }
}

@Composable
private fun About(model: Model, close: () -> Unit) {
    val assets = LocalContext.current.assets
    val licences = remember {
        listOf("LICENCES.txt", "LICENCE.txt", "sky_yolo26s_LICENSE.txt", "sam2.1_LICENSE.txt").joinToString("\n\n") { f ->
            runCatching { assets.open(f).bufferedReader().use { it.readText() } }.getOrDefault("")
        }
    }
    AlertDialog(close, title = { Text("Unveil ${model.choices?.version ?: ""}") }, confirmButton = { TextButton(close) { Text("Close") } },
        text = {
            // a long text: as a list of paragraphs only the ones in sight are laid out
            androidx.compose.foundation.lazy.LazyColumn {
                if (model.downloaded > 0) item {
                    Text("Models for smart masks take ${megabytes(model.downloaded)}.")
                    TextButton({ model.removeDownloads(); close() }) { Text("Remove them") }
                }
                items(licences.split("\n\n").size) { i ->
                    Text(licences.split("\n\n")[i], Modifier.padding(bottom = 8.dp), style = MaterialTheme.typography.bodySmall)
                }
            }
        })
}

// ================================================================ the open photo
@Composable
private fun Editor(model: Model) {
    var saving by rememberSaveable { mutableStateOf(false) }
    BackHandler { model.close() }
    Column(Modifier.fillMaxSize()) {
        TopBar(model) { saving = true }
        BoxWithConstraints(Modifier.fillMaxSize()) {
            val side = minOf(maxWidth * 0.45f, 400.dp)
            if (maxWidth > maxHeight) Row {
                Box(Modifier.weight(1f).fillMaxHeight()) { PhotoView(model, Modifier.fillMaxSize()); Updating(model) }
                Column(Modifier.width(side).fillMaxHeight().background(Skin.panel)) {
                    Tabs(model)
                    Panel(model, Modifier.fillMaxSize())
                }
            } else {
                val room = minOf(maxHeight * 0.42f, 340.dp)
                Column {
                    Box(Modifier.weight(1f).fillMaxWidth()) { PhotoView(model, Modifier.fillMaxSize()); Updating(model) }
                    Column(Modifier.fillMaxWidth().background(Skin.panel)) {
                        Tabs(model)
                        Panel(model, Modifier.fillMaxWidth().height(room))
                    }
                }
            }
        }
    }
    model.ask?.let { AskDownload(it, model) }
    if (saving) SaveDialog(model) { saving = false }
}

@Composable
private fun Tabs(model: Model) {
    PrimaryScrollableTabRow(model.tab.ordinal, edgePadding = 4.dp, containerColor = Skin.panel, minTabWidth = 72.dp,
        divider = {}) {
        Tab.entries.forEach { t ->
            androidx.compose.material3.Tab(t == model.tab, { model.show(t) }, Modifier.height(44.dp), selectedContentColor = Skin.gold,
                unselectedContentColor = Skin.muted) {
                Text(t.label, Modifier.padding(horizontal = 14.dp), maxLines = 1, style = MaterialTheme.typography.labelLarge)
            }
        }
    }
}

@Composable
private fun TopBar(model: Model, save: () -> Unit) {
    val edit = model.edit ?: return
    var menu by remember { mutableStateOf(false) }
    var details by rememberSaveable { mutableStateOf(false) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { it?.let(model::openFile) }
    Row(Modifier.fillMaxWidth().height(56.dp).padding(end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Action(Icons.back, "Back to the start") { model.close() }
        Text(edit.name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
        Action(Icons.undo, "Undo", edit.undo) { model.undo() }
        Action(Icons.redo, "Redo", edit.redo) { model.redo() }
        Box {
            Action(Icons.more, "More") { menu = true }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text("Reset photo") }, { menu = false; model.reset() }, enabled = edit.changed)
                DropdownMenuItem({ Text("Save edit file for the PC") }, { menu = false; model.saveEdits(false) })
                DropdownMenuItem({ Text("Open edit file") }, { menu = false; pick.launch(arrayOf("*/*")) })
                DropdownMenuItem({ Text("Time and memory") }, { menu = false; details = true })
            }
        }
        Button(save) { Text("Save") }
    }
    if (details) Results(model) { details = false }
}

@Composable
private fun Action(icon: ImageVector, name: String, enabled: Boolean = true, click: () -> Unit) =
    IconButton(click, enabled = enabled) {
        Icon(icon, name, tint = if (enabled) Skin.text else Skin.off)
    }

@Composable
private fun Results(model: Model, close: () -> Unit) {
    val context = LocalContext.current
    val text = (listOf("${Build.MODEL}, Android ${Build.VERSION.RELEASE}, Unveil ${model.choices?.version}") + model.results).joinToString("\n")
    AlertDialog(close, title = { Text("Time and memory") },
        text = { Text(text, Modifier.verticalScroll(rememberScrollState()), style = MaterialTheme.typography.bodySmall) },
        confirmButton = {
            TextButton({
                context.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Unveil", text))
                close()
            }) { Text("Copy") }
        },
        dismissButton = { TextButton(close) { Text("Close") } })
}

@Composable
private fun SaveDialog(model: Model, close: () -> Unit) {
    val edit = model.edit ?: return
    val before = remember { model.saveOptions }
    var edge by rememberSaveable { mutableStateOf(before.longEdge) }
    var quality by rememberSaveable { mutableStateOf(before.quality) }
    var place by rememberSaveable { mutableStateOf(before.place) }
    val whole = maxOf(edit.width, edit.height)
    AlertDialog(close, title = { Text("Save as JPEG") },
        text = {
            Column {
                Text("Size", color = Skin.muted, style = MaterialTheme.typography.labelLarge)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(0 to "Full", 4096 to "4096", 2048 to "2048").forEach { (e, name) ->
                        Chip(name, edge == e, e == 0 || e < whole || edge == e) { edge = e }
                    }
                }
                val s = if (edge in 1 until whole) edge.toFloat() / whole else 1f
                Text("${Math.round(edit.width * s)} x ${Math.round(edit.height * s)} pixels", color = Skin.muted,
                    style = MaterialTheme.typography.bodySmall)
                Spacer(Modifier.height(14.dp))
                Text("Quality", color = Skin.muted, style = MaterialTheme.typography.labelLarge)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(95 to "High", 85 to "Smaller file").forEach { (q, name) -> Chip(name, quality == q) { quality = q } }
                }
                Spacer(Modifier.height(8.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Keep where it was taken", Modifier.weight(1f))
                    androidx.compose.material3.Switch(place, { place = it })
                }
            }
        },
        confirmButton = { TextButton({ close(); model.save(SaveOptions(edge, quality, place)) }) { Text("Save") } },
        dismissButton = { TextButton(close) { Text("Cancel") } })
}

fun megabytes(bytes: Long) = "${(bytes + 999_999) / 1_000_000} MB"

/** Before the models for smart masks are downloaded: nobody needs them for the rest. */
@Composable
private fun AskDownload(ask: Ask, model: Model) {
    val what = if (ask.kind == "object") "Picking an object" else "Finding the subject or background"
    AlertDialog({ model.ask = null }, title = { Text("Download ${megabytes(ask.bytes)}?") },
        text = { Text("$what needs an AI model that isn't in the app yet. It runs on this phone, and your photos stay here. " +
            "Everything else in Unveil works without it, and About removes it again.") },
        confirmButton = { TextButton({ model.download() }) { Text("Download") } },
        dismissButton = { TextButton({ model.ask = null }) { Text("Not now") } })
}
