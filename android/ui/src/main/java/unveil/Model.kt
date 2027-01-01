package unveil

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileNotFoundException

enum class Tab(val label: String) {
    LOOKS("Looks"), CROP("Crop"), BALANCE("Balance"), SWAP("Swap"), LIGHT("Light"), CURVES("Curves"), COLOUR("Colour"),
    EFFECTS("Effects"), DETAIL("Detail"), RETOUCH("Retouch"), MASKS("Masks")
}

/** What one finger does on the photo in the masks tab. */
enum class Finger(val label: String) { MOVE("Move shapes"), PAINT("Paint"), ERASE("Erase"), OBJECT("Pick object") }

/** A question before the models for a kind of smart mask are downloaded. */
class Ask(val kind: String, val bytes: Long)

/** Part of the photo at more detail than the whole one on the screen; the place in 0 to 1. */
class Area(val left: Float, val top: Float, val right: Float, val bottom: Float, val picture: Bitmap)

/** A short message at the bottom, with a photo that can be shared if there is one. */
class Note(val text: String, val share: Uri? = null, val type: String = "image/jpeg")

class SaveOptions(val longEdge: Int, val quality: Int, val place: Boolean)

/** The app's state and everything it can do. One for the whole app: it outlives the window when the
 *  phone is turned. Screens read it and call it on the main thread; the engine works in the background. */
class Model(private val context: Context, private val makeEngine: () -> Phone) {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Worker { now -> ui { updating = now } }
    private val photos = Photos(context)
    private val prefs = context.getSharedPreferences("unveil", Context.MODE_PRIVATE)
    private lateinit var engine: Phone                       // only used on the worker's thread

    var choices by mutableStateOf<Choices?>(null); private set
    var edit by mutableStateOf<Edit?>(null); private set     // null: no photo is open
    private val jobs = mutableStateListOf<String>()
    val busy get() = jobs.lastOrNull()                       // a job to wait for, in words
    var progress by mutableStateOf<Float?>(null); private set // how far that job is, 0 to 1; null when it can't be known
    var updating by mutableStateOf(false); private set       // the photo on the screen is behind the settings
    var picture by mutableStateOf<Bitmap?>(null); private set
    var original by mutableStateOf<Bitmap?>(null); private set
    var area by mutableStateOf<Area?>(null); private set
    var note by mutableStateOf<Note?>(null)
    var picking by mutableStateOf(false)                     // the next tap on the photo is made neutral
    var tab by mutableStateOf(Tab.LOOKS); private set
    var range by mutableStateOf("Yellows")
    var zone by mutableStateOf("Shadows")                    // of the colour grading
    var channel by mutableStateOf("rgb")                     // of the curves
    var bending by mutableStateOf<Pair<String, List<Point>>?>(null); private set     // a curve under a finger: its channel, its points
    var framing by mutableStateOf<FloatArray?>(null)         // the crop under a finger, or while the photo turns
    var spotKind by mutableStateOf("heal"); private set      // of the next spots; "fill" paints over an area
    var spot by mutableStateOf(-1)                           // the chosen spot
    var mask by mutableStateOf(-1); private set              // the chosen mask
    var shape by mutableStateOf(-1)                          // the chosen shape of it (Shape.at)
    var finger by mutableStateOf(Finger.MOVE)
    var showMask by mutableStateOf(false); private set
    var newObject by mutableStateOf(false); private set      // the object being picked gets a mask of its own
    var leaveOut by mutableStateOf(false)                    // the next tap is not part of the object
    var ask by mutableStateOf<Ask?>(null)
    var letter by mutableStateOf<String?>(null)              // about an edit file, longer than a note
    var other by mutableStateOf<Pair<Uri, String>?>(null)    // an edit file for another photo than the open one, and its name
    var stoppable by mutableStateOf(false); private set      // the job that is going on can be cancelled
    var downloaded by mutableStateOf(0L); private set        // bytes of the models that were downloaded
    var shaping by mutableStateOf<Shape?>(null); private set // a shape under a finger
    private val tools = mutableStateMapOf<String, Float>()   // sizes and so on, for all photos
    val moving = mutableStateMapOf<String, Float>()          // sliders under a finger, ahead of the engine
    val lookPictures = mutableStateMapOf<String, Bitmap>()
    val recent = mutableStateListOf<Recent>()
    val results = mutableStateListOf<String>()               // what opening and saving took

    var uri: Uri? = null; private set                        // of the open photo
    private var opening = 0                                  // goes up with each photo: late answers are dropped
    private var visible: FloatArray? = null
    private var pixels = 0
    @Volatile private var seen = ""                          // the view (Edit.view) the pictures show
    private var maskSeen = -1                                // the mask that is red on the pictures
    private var showsItself = false                          // it was turned on for a new mask, until that changes something
    private var looksOf: List<Any?>? = null

    /** Nothing is running or waiting (for tests). */
    val idle get() = worker.idle && busy == null

    init {
        recent.addAll(photos.recent())
        job("Starting") {
            engine = makeEngine()
            engine.onProgress = { reached(engineFrom + (engineTo - engineFrom) * it) }
            val c = Choices(engine.choices())
            val size = (engine.call("smart_size") as String).toLong()
            ui { choices = c; downloaded = size }
        }
    }

    fun recentPicture(photo: Recent) = photos.picture(photo.id)

    // ---- how work is done
    private fun ui(change: () -> Unit) = main.post(change)

    /** Work that must be done, with words while it runs. */
    private fun job(words: String?, failed: (Throwable) -> Unit = {}, work: () -> Unit) {
        if (words != null) jobs.add(words)
        worker.run {
            engineFrom = 0f
            engineTo = 0.97f
            ui { progress = null }
            try {
                work()
            } catch (e: Throwable) {
                Log.e(TAG, words ?: "work", e)
                ui { note = Note("${words ?: "That"} didn't work: ${plain(e)}"); failed(e) }
            }
            if (words != null) ui { jobs.remove(words) }
        }
    }

    // the engine's part of the job, which it counts from 0 to 1 itself (only used on the worker's thread)
    private var engineFrom = 0f
    private var engineTo = 1f

    private fun reached(part: Float) {
        ui { progress = maxOf(progress ?: 0f, part) }
    }

    /** A picture that may be skipped when a newer one is asked for. */
    private fun show(kind: Worker.Kind, make: () -> (() -> Unit)) {
        val mine = opening
        worker.show(kind) {
            try {
                val put = make()
                ui { if (mine == opening) put() }
            } catch (e: Throwable) {
                Log.e(TAG, "$kind", e)
            }
        }
    }

    private fun plain(e: Throwable): String {
        val text = (e.message ?: e.toString()).lineSequence().first().substringAfter("Error: ")
        return if (e is FileNotFoundException || e is SecurityException || "No such file" in text) "it was moved or deleted" else text.take(120)
    }

    private fun bitmap(jpeg: Any): Bitmap = (jpeg as ByteArray).let { BitmapFactory.decodeByteArray(it, 0, it.size) }

    // ---- opening and closing
    fun open(from: Uri) {
        close()
        val mine = opening
        val kept = photos.keepAccess(from)
        job("Opening", failed = { if (mine == opening) close() }) {
            val name = photos.nameOf(from)
            val copy = photos.copy(from, name) { reached(it * 0.1f) }
            engineFrom = 0.1f
            val e = Edit(engine.call("open", copy.path, name) as String)
            val first = bitmap(engine.call("preview", false))
            val before = bitmap(engine.call("original"))
            seen = e.view
            val size = "$name, ${e.width} x ${e.height}"
            ui {
                if (mine != opening) return@ui
                uri = from
                original = before
                picture = first
                results.clear()
                results.addAll(listOf(size, "Open (cleaning: ${if (e.raw) e.cleaning else "none"}): ${e.took}"))
                take(e, pictures = false)
                if (e.edited && e.changed) note = Note("Your last edit of this photo is back")
                remember(kept)
            }
        }
    }

    /** Open a file that can be a photo or have edits in it. */
    fun openFile(from: Uri) {
        val mine = opening
        job("Opening") {
            if (photos.holdsEdits(from)) takeEdits(from, false, mine) else ui { open(from) }
        }
    }

    /** Give the open photo the edit of a file that was made for another photo. */
    fun takeAnyway(from: Uri) {
        val mine = opening
        job("Opening") { takeEdits(from, true, mine) }
    }

    /** Take the edits of a file (on the worker's thread). */
    private fun takeEdits(from: Uri, anyway: Boolean, mine: Int) {
        val copy = photos.copyEdits(from)
        try {
            val answer = engine.call("take_edits", copy.path, anyway) as String
            val got = Taken(JSONObject(answer).getJSONObject("file"))
            if (got.mine) arrive(Edit(answer), mine) {
                edit = it                                    // its masks and spots are others than those that were chosen
                spot = -1
                mask = -1
                maskSeen = -1
                showMask = false
                if (tab == Tab.MASKS && it.masks.isNotEmpty()) chooseMask(0)
            }
            ui {
                val again = if (edit == null && got.count == 1) recent.find { it.id == got.photos[0] } else null
                if (!got.mine && got.count == 1 && edit != null && mine == opening) other = from to got.name
                else if (got.matters) letter = got.text
                else if (again == null) note = Note(got.happened)
                if (again != null) open(Uri.parse(again.uri))
            }
        } finally {
            copy.delete()
        }
    }

    private fun remember(kept: Boolean = recent.any { it.id == edit?.id }) {
        val e = edit ?: return
        val from = uri ?: return
        if (!kept) return
        show(Worker.Kind.RECENT) {
            photos.remember(Recent(e.id, e.name, from.toString()), engine.call("thumbnail") as ByteArray)
            val all = photos.recent();
            { recent.clear(); recent.addAll(all) }
        }
    }

    fun close() {
        opening++
        worker.drop(*Worker.Kind.entries.toTypedArray())
        edit = null
        uri = null
        picture = null
        original = null
        area = null
        visible = null
        looksOf = null
        picking = false
        lookPictures.clear()
        moving.clear()
        bending = null
        framing = null
        spot = -1
        mask = -1
        maskSeen = -1
        shaping = null
        showMask = false
        newObject = false
        ask = null
        if (tab == Tab.CROP) tab = Tab.LOOKS
        worker.run { if (::engine.isInitialized) engine.call("close") }
    }

    fun forget(photo: Recent) {
        photos.forget(photo)
        recent.remove(photo)
    }

    // ---- changing
    /** The engine's new state; then the pictures that changed with it. */
    private fun take(e: Edit, pictures: Boolean = true) {
        edit = e
        spot = if (e.at != null && tab == Tab.RETOUCH) e.at else if (spot < e.spots.size) spot else -1
        if (mask >= e.masks.size) chooseMask(e.masks.size - 1)
        if (pictures) {
            if (!detailed) area = null
            showWhole()
            remember()
        }
        showLooks()
    }

    private fun change(words: String?, method: String, vararg args: Any, then: (Edit) -> Unit = {}) {
        val mine = opening
        job(words) { arrive(Edit(engine.call(method, *args) as String), mine, then) }
    }

    /** The open photo has changed (on the worker's thread). mine: `opening` when that was asked for. */
    private fun arrive(e: Edit, mine: Int, then: (Edit) -> Unit = {}) {
        // another frame or another photo underneath: its pictures come with it, or it would be shown out of shape
        val new = if (e.view != seen) bitmap(engine.call("preview", false)) to bitmap(engine.call("original")) else null
        seen = e.view
        ui {
            if (mine != opening) return@ui
            e.took?.let { results.add("Read again (cleaning: ${e.cleaning}): $it") }
            if (e.said.isNotEmpty()) note = Note(e.said)
            val same = edit?.let { it.framing == e.framing && it.width == e.width && it.height == e.height } == true
            then(e)
            new?.let { picture = it.first; original = it.second }
            take(e, pictures = new == null)
            if (new != null) {
                if (!same || !detailed) area = null
                showArea()
                remember()
            }
        }
    }

    /** In these tabs people work zoomed in: the old detail stays until the new comes. */
    private val detailed get() = tab == Tab.RETOUCH || tab == Tab.MASKS

    /** A quick picture after a change that isn't complete yet. */
    private fun quick(method: String, vararg args: Any) {
        area = null
        show(Worker.Kind.QUICK) {
            val e = Edit(engine.call(method, *args, false) as String)
            val small = bitmap(engine.call("preview", true));
            { picture = small; if (e.framing) framing = e.crop }
        }
    }

    /** A slider moves: a quick picture. */
    fun slide(slider: Slider, value: Float) {
        val v = slider.round(value)
        if (moving[slider.key] == v) return
        moving[slider.key] = v
        quick("slide", slider.key, v.toDouble())
    }

    /** The slider is let go: now it is a step that can be undone. */
    fun slid(slider: Slider, value: Float) {
        worker.drop(Worker.Kind.QUICK)
        val v = slider.round(value)
        moving[slider.key] = v
        change(null, "slide", slider.key, v.toDouble(), true) {
            if (moving[slider.key] == v) moving.remove(slider.key)
            framing = null
        }
    }

    /** A point of a curve moves; done: it is let go. */
    fun bend(channel: String, points: List<Point>, done: Boolean) {
        val json = points.joinToString(",", "[", "]") { "[${it.x},${it.y}]" }
        val now = channel to points
        bending = now
        area = null
        if (done) {
            worker.drop(Worker.Kind.QUICK)
            change(null, "curve", channel, json, true) { if (bending == now) bending = null }
        } else show(Worker.Kind.QUICK) {
            engine.call("curve", channel, json, false)
            val quick = bitmap(engine.call("preview", true));
            { picture = quick }
        }
    }

    // ---- retouching
    /** A slider of the app's own, such as the size of the brush. */
    fun tool(key: String): Float = tools.getOrPut(key) { prefs.getFloat("tool.$key", choices!!.tools.getValue(key).default) }

    fun setTool(key: String, value: Float) {
        tools[key] = choices!!.tools.getValue(key).round(value)
        prefs.edit().putFloat("tool.$key", tools[key]!!).apply()
    }

    fun useSpot(kind: String) {
        spotKind = kind
        spot = -1
    }

    /** Choose a spot; the size slider follows it. */
    fun chooseSpot(i: Int) {
        spot = i
        val e = edit ?: return
        e.spots.getOrNull(i)?.takeIf { it.kind != "fill" }?.let { tools["spot"] = choices!!.tools.getValue("spot").round(it.r / e.wholeWidth * 100) }
    }

    fun addSpot(at: Offset) = change(null, "add_spot", spotKind, at.x.toDouble(), at.y.toDouble(), tool("spot").toDouble())
    fun moveSpot(i: Int, source: Boolean, to: Offset) = change(null, "move_spot", i, source, to.x.toDouble(), to.y.toDouble())
    fun sizeSpot(i: Int) = change(null, "size_spot", i, tool("spot").toDouble())
    fun removeSpot(i: Int) = change(null, "remove_spot", i)
    fun fill(line: List<Offset>) = change("Filling the area", "fill", json(line), tool("fill").toDouble())
    fun fillAgain(i: Int) = change("Filling the area", "fill_again", i)
    fun findBlemishes() = change("Looking for faces", "find_blemishes")

    private fun json(line: List<Offset>) = line.joinToString(",", "[", "]") { "[${it.x},${it.y}]" }

    // ---- masks
    fun chooseMask(i: Int) {
        mask = i
        shape = -1
        newObject = false
        val m = edit?.masks?.getOrNull(i)
        finger = if (m == null || m.shapes.isNotEmpty()) Finger.MOVE else if (m.smart.any { it.kind == "object" }) Finger.OBJECT
            else if (m.strokes > 0 || m.smart.isNotEmpty()) Finger.PAINT else Finger.MOVE
        redMask()
    }

    fun showMask(on: Boolean) {
        showMask = on
        showsItself = false
        redMask()
    }

    /** Let the engine show the mask that should be red, or none. */
    private fun redMask() {
        val want = if (tab == Tab.MASKS && showMask && !newObject) mask else -1
        if (want == maskSeen) return
        maskSeen = want
        if (edit != null) change(null, "show_mask", want)
    }

    fun addMask(kind: String) = change(null, "add_mask", kind) { placed(it, if (kind == "brush") Finger.PAINT else Finger.MOVE) }

    /** A new mask is there: it is chosen, and shown in red. */
    private fun placed(it: Edit, then: Finger) {
        edit = it                                            // (choosing it looks at its shapes)
        mask = it.at ?: -1
        maskSeen = mask                                      // the engine shows a new one: it changes nothing yet
        showMask = true
        showsItself = true
        shape = it.masks.getOrNull(mask)?.shapes?.lastOrNull()?.at ?: -1
        finger = then
        newObject = false
    }

    // ---- smart masks
    /** Find the sky, the subject, the background or an object: in a new mask, or in the chosen one as well.
     *  Asks first when that needs a download. */
    fun smart(kind: String, new: Boolean) {
        val mine = opening
        smartFor = kind to new
        job("Getting ready") {
            val bytes = (engine.call("smart_bytes", kind) as String).toLong()
            ui { if (mine == opening) { if (bytes > 0) ask = Ask(kind, bytes) else find() } }
        }
    }

    private var smartFor = "" to true

    fun download() {
        val kind = ask?.kind ?: return
        val mine = opening
        ask = null
        engine.stopping = false
        stoppable = true
        job("Downloading", failed = { stoppable = false }) {
            val ready = engine.call("smart_download", kind) as String != ""
            val size = (engine.call("smart_size") as String).toLong()
            ui {
                stoppable = false
                downloaded = size
                if (ready && mine == opening) find()
            }
        }
    }

    fun stopDownload() {
        engine.stopping = true
        stoppable = false
    }

    fun removeDownloads() = job("Removing") {
        engine.call("smart_remove")
        ui { downloaded = 0 }
    }

    private fun find() {
        val (kind, new) = smartFor
        if (kind == "object") {
            newObject = new
            leaveOut = false
            finger = Finger.OBJECT
            redMask()                                        // another mask would be in the way
            return
        }
        val name = choices!!.smart.first { it.first == kind }.second.lowercase()
        change("Finding the $name", "add_smart", if (new) -1 else mask, kind) { e -> found(e, new, Finger.PAINT) }
    }

    private fun found(e: Edit, new: Boolean, then: Finger) {
        if (e.at == null) return                             // nothing was found
        if (new) placed(e, then) else finger = then
    }

    /** A box around an object, from corner to corner. */
    fun boxObject(a: Offset, b: Offset) = pick("box", a, b)
    fun tapObject(at: Offset) = pick(if (leaveOut) "leave" else "add", at, at)

    private fun pick(how: String, a: Offset, b: Offset) {
        val new = newObject
        change("Finding the object", "pick_object", if (new) -1 else mask, how, a.x.toDouble(), a.y.toDouble(), b.x.toDouble(), b.y.toDouble()) {
            found(it, new, Finger.OBJECT)
        }
    }

    fun addShape(kind: String) = change(null, "add_shape", mask, kind) {
        finger = Finger.MOVE
        shape = it.masks.getOrNull(mask)?.shapes?.lastOrNull()?.at ?: -1
    }

    fun removeMask() = change(null, "remove_mask", mask) { mask = -1; maskSeen = -1; shape = -1 }
    fun removeShape(at: Int = shape) = change(null, "remove_shape", mask, at) { shape = -1 }
    fun switchMask(key: String, on: Boolean) = change(null, "switch_mask", mask, key, on)
    fun maskChannel(tag: String) = change(null, "mask_channel", mask, tag)

    fun paint(line: List<Offset>) = change(null, "paint", mask, json(line), finger == Finger.ERASE, tool("brush").toDouble(),
        tool("soft").toDouble(), tool("flow").toDouble())

    /** A shape is dragged; done: it is let go. */
    fun drag(to: Shape, done: Boolean) {
        shaping = to
        if (done) {
            worker.drop(Worker.Kind.QUICK)
            change(null, "set_shape", mask, to.at, to.json(), true) { if (shaping == to) shaping = null }
        } else quick("set_shape", mask, to.at, to.json())
    }

    fun maskValue(slider: Slider) = moving["mask.${slider.key}"] ?: edit?.masks?.getOrNull(mask)?.values?.get(slider.key) ?: slider.default

    fun slideMask(slider: Slider, value: Float) {
        val v = slider.round(value)
        if (moving["mask.${slider.key}"] == v) return
        moving["mask.${slider.key}"] = v
        seen(slider)
        quick("set_mask", mask, slider.key, v.toDouble())
    }

    fun slidMask(slider: Slider, value: Float) {
        worker.drop(Worker.Kind.QUICK)
        val v = slider.round(value)
        moving["mask.${slider.key}"] = v
        seen(slider)
        change(null, "set_mask", mask, slider.key, v.toDouble(), true) {
            if (moving["mask.${slider.key}"] == v) moving.remove("mask.${slider.key}")
        }
    }

    /** The mask changes something now: that can be seen better without the red. */
    private fun seen(slider: Slider) {
        if (showsItself && slider in choices!!.maskSliders) showMask(false)
    }

    fun crop(to: FloatArray) {
        framing = to
        change(null, "crop", *Array(4) { to[it].toDouble() }) { if (framing === to) framing = null }
    }

    fun aspect(name: String) = change(null, "aspect", name)
    fun level(how: String) = change(null, "level", how)

    fun value(slider: Slider) = moving[slider.key] ?: edit?.values?.get(slider.key) ?: slider.default
    fun switch(key: String, on: Boolean) = change(null, "switch", key, on)
    fun swap(name: String) = change(null, "swap", name)
    fun useLook(name: String) = change(if ("NDVI" in name) "Reading the photo again" else null, "use_look", name)
    fun useFilter(tag: String) = change("Reading the photo again".takeIf { edit?.raw == true }, "use_filter", tag)
    fun useWhiteBalance(name: String) = change("Reading the photo again", "use_white_balance", name)
    fun clean(how: String) = change(if (how == "Off") "Reading the photo again" else "Cleaning", "clean", how)
    fun undo() = change(null, "step", -1)
    fun redo() = change(null, "step", 1)
    fun reset() = change(null, "reset")

    fun pick(x: Float, y: Float) {
        picking = false
        change(null, "pick_neutral", x.toDouble(), y.toDouble())
    }

    // ---- showing
    private fun showWhole() = show(Worker.Kind.FULL) {
        val whole = bitmap(engine.call("preview", false));
        { picture = whole; showArea() }
    }

    /** The part of the photo on the screen (left, top, right, bottom, 0 to 1), and how many pixels wide it is there. */
    fun look(at: FloatArray?, wide: Int) {
        visible = at
        pixels = wide
        if (at == null) area = null else showArea()
    }

    private fun showArea() {
        val v = visible ?: return
        val (wide, mine) = pixels to v
        show(Worker.Kind.AREA) {
            val both = engine.call("area", v[0].toDouble(), v[1].toDouble(), v[2].toDouble(), v[3].toDouble(), wide) as List<*>
            val at = JSONArray(both[0] as String)
            fun n(i: Int) = at.getDouble(i).toFloat()
            val new = Area(n(0), n(1), n(2), n(3), bitmap(both[1]!!));
            { if (visible === mine && moving.isEmpty()) area = new }
        }
    }

    fun show(new: Tab) {
        val was = tab
        tab = new
        picking = false
        if (edit != null && (new == Tab.CROP) != (was == Tab.CROP)) change(null, "frame", new == Tab.CROP)
        else showLooks()
        if (new == Tab.MASKS && mask < 0 && edit?.masks?.isNotEmpty() == true) chooseMask(0) else redMask()
    }

    /** Small pictures of the photo in every look, one after another whenever there is nothing better to do. */
    private fun showLooks() {
        val e = edit ?: return
        if (tab != Tab.LOOKS || looksOf == e.underLooks) return
        looksOf = e.underLooks
        nextLook(choices!!.looksFor(e.filter).map { it.name })
    }

    private fun nextLook(names: List<String>) {
        val name = names.firstOrNull() ?: return
        show(Worker.Kind.LOOK) {
            val small = bitmap(engine.call("look_picture", name));
            { lookPictures[name] = small; nextLook(names.drop(1)) }
        }
    }

    // ---- saving
    var saveOptions: SaveOptions
        get() = SaveOptions(prefs.getInt("long_edge", 0), prefs.getInt("quality", 95), prefs.getBoolean("place", true))
        set(o) = prefs.edit().putInt("long_edge", o.longEdge).putInt("quality", o.quality).putBoolean("place", o.place).apply()

    fun save(options: SaveOptions) {
        val e = edit ?: return
        saveOptions = options
        job("Saving") {
            val out = File(context.cacheDir, "saved.jpg")
            try {
                val took = JSONObject(engine.call("save", out.path, options.longEdge, options.quality, options.place) as String)
                val at = photos.publish(out, "${e.name.substringBeforeLast('.')}_Unveil.jpg")
                ui {
                    results.add("Save (${took.getInt("width")} x ${took.getInt("height")}): ${took(took)}")
                    note = Note("Saved in Pictures/Unveil", at)
                }
            } finally {
                out.delete()
            }
        }
    }

    /** The edit of the open photo, or those of all photos, as a file for the PC. */
    fun saveEdits(everything: Boolean) {
        val day = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.UK).format(java.util.Date())
        val name = if (everything) "Edits $day" else edit?.name?.substringBeforeLast('.') ?: return
        job("Saving the edit file") {
            val out = File(context.cacheDir, "saved.unveil")
            try {
                val n = JSONObject(engine.call("write_edits", out.path, everything) as String).getInt("count")
                if (n == 0) ui { note = Note("No photo has an edit yet") }
                else {
                    val at = photos.publishEdits(out, "$name.unveil")
                    ui { note = Note("Saved $name.unveil in Download/Unveil. Open it in Unveil on the PC.", at, Photos.EDITS) }
                }
            } finally {
                out.delete()
            }
        }
    }

    companion object {
        private const val TAG = "Unveil"
    }
}
