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
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileNotFoundException

enum class Tab(val label: String) {
    LOOKS("Looks"), CROP("Crop"), BALANCE("Balance"), SWAP("Swap"), LIGHT("Light"), CURVES("Curves"), COLOUR("Colour"),
    EFFECTS("Effects"), DETAIL("Detail")
}

/** Part of the photo at more detail than the whole one on the screen; the place in 0 to 1. */
class Area(val left: Float, val top: Float, val right: Float, val bottom: Float, val picture: Bitmap)

/** A short message at the bottom, with a photo that can be shared if there is one. */
class Note(val text: String, val share: Uri? = null)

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
    val moving = mutableStateMapOf<String, Float>()          // sliders under a finger, ahead of the engine
    val lookPictures = mutableStateMapOf<String, Bitmap>()
    val recent = mutableStateListOf<Recent>()
    val results = mutableStateListOf<String>()               // what opening and saving took

    var uri: Uri? = null; private set                        // of the open photo
    private var opening = 0                                  // goes up with each photo: late answers are dropped
    private var visible: FloatArray? = null
    private var pixels = 0
    @Volatile private var seen = ""                          // the view (Edit.view) the pictures show
    private var looksOf: List<Any?>? = null

    /** Nothing is running or waiting (for tests). */
    val idle get() = worker.idle && busy == null

    init {
        recent.addAll(photos.recent())
        job("Starting") {
            engine = makeEngine()
            val c = Choices(engine.choices())
            ui { choices = c }
        }
    }

    fun recentPicture(photo: Recent) = photos.picture(photo.id)

    // ---- how work is done
    private fun ui(change: () -> Unit) = main.post(change)

    /** Work that must be done, with words while it runs. */
    private fun job(words: String?, failed: (Throwable) -> Unit = {}, work: () -> Unit) {
        if (words != null) jobs.add(words)
        worker.run {
            try {
                work()
            } catch (e: Throwable) {
                Log.e(TAG, words ?: "work", e)
                ui { note = Note("${words ?: "That"} didn't work: ${plain(e)}"); failed(e) }
            }
            if (words != null) ui { jobs.remove(words) }
        }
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
            val copy = photos.copy(from, name)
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
        if (pictures) {
            area = null
            showWhole()
            remember()
        }
        showLooks()
    }

    private fun change(words: String?, method: String, vararg args: Any, then: () -> Unit = {}) {
        val mine = opening
        job(words) {
            val e = Edit(engine.call(method, *args) as String)
            // another frame or another photo underneath: its pictures come with it, or it would be shown out of shape
            val new = if (e.view != seen) bitmap(engine.call("preview", false)) to bitmap(engine.call("original")) else null
            seen = e.view
            ui {
                if (mine != opening) return@ui
                e.took?.let { results.add("Read again (cleaning: ${e.cleaning}): $it") }
                if (e.said.isNotEmpty()) note = Note(e.said)
                then()
                new?.let { picture = it.first; original = it.second }
                take(e, pictures = new == null)
                if (new != null) {
                    area = null
                    showArea()
                    remember()
                }
            }
        }
    }

    /** A slider moves: a quick picture. */
    fun slide(slider: Slider, value: Float) {
        val v = slider.round(value)
        if (moving[slider.key] == v) return
        moving[slider.key] = v
        area = null
        show(Worker.Kind.QUICK) {
            val e = Edit(engine.call("slide", slider.key, v.toDouble(), false) as String)
            val quick = bitmap(engine.call("preview", true));
            { picture = quick; if (e.framing) framing = e.crop }
        }
    }

    /** The slider is let go: now it is a step that can be undone. */
    fun slid(slider: Slider, value: Float = moving[slider.key] ?: 0f) {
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

    companion object {
        private const val TAG = "Unveil"
    }
}
