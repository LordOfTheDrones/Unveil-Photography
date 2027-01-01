package unveil

import androidx.compose.ui.geometry.Offset
import org.json.JSONArray
import org.json.JSONObject

/** Unveil's engine: python/unveil_phone.py (choices, and the class Phone). Slow, and one call at a time. */
interface Phone {
    fun choices(): String

    /** Call a method of the engine's Phone: gives a String, a ByteArray, or a list of those. */
    fun call(method: String, vararg args: Any): Any

    /** Opening, reading again and saving say here how far they are (0 to 1), on the thread that called. */
    var onProgress: (Float) -> Unit

    /** Set from any thread to stop a download that is going on. */
    var stopping: Boolean
}

class Slider(j: JSONObject) {
    val name: String = j.getString("name")
    val key: String = j.getString("key")
    val lo = j.getDouble("lo").toFloat()
    val hi = j.getDouble("hi").toFloat()
    val step = j.getDouble("step").toFloat()
    val default = j.getDouble("default").toFloat()
    private val digits = j.getInt("digits")
    private val unit: String = j.getString("unit")
    private val signed = j.getBoolean("signed")

    fun text(v: Float): String =
        String.format(java.util.Locale.UK, "%${if (signed && round(v) != 0f) "+" else ""}.${digits}f", round(v)) + unit

    fun round(v: Float): Float = (Math.round(v / step) * step).coerceIn(lo, hi)
}

class Group(j: JSONObject) {
    val name: String = j.getString("name")
    val sliders = j.getJSONArray("sliders").objects { Slider(it) }
}

class Look(j: JSONObject) {
    val name: String = j.getString("name")
    val about: String = j.getString("about")
    val filters = j.getJSONArray("filters").strings()
}

/** What there is to choose from. */
class Choices(json: String) {
    private val j = JSONObject(json)
    val sections = j.getJSONArray("sections").objects { Group(it) }
    val ranges = j.getJSONArray("ranges").objects { Group(it) }
    val zones = j.getJSONArray("zones").objects { Group(it) }
    val aspects = j.getJSONArray("aspects").strings()
    val curves = j.getJSONArray("curves").objects { it.getString("tag") to it.getString("name") }
    val spotKinds = j.getJSONArray("spot_kinds").objects { it.getString("tag") to it.getString("name") }
    val tools = j.getJSONArray("tools").objects { Slider(it) }.associateBy { it.key }
    val smart = j.getJSONArray("smart").objects { it.getString("tag") to it.getString("name") }
    val maskSliders = j.getJSONArray("mask_sliders").objects { Slider(it) }
    val maskOwn = j.getJSONArray("mask_own").objects { Slider(it) }
    val maskRange = j.getJSONArray("mask_range").objects { Slider(it) }
    val channels = j.getJSONArray("channels").objects { it.getString("tag") to it.getString("name") }
    val amount = Slider(j.getJSONObject("amount"))
    val swapAmount = Slider(j.getJSONObject("swap_amount"))
    val switches = j.getJSONArray("switches").objects { it.getString("key") to it.getString("name") }
    val swaps = j.getJSONArray("swaps").strings()
    val cleaning = j.getJSONArray("cleaning").strings()
    val whiteBalances = j.getJSONArray("white_balances").strings()
    val filters = j.getJSONArray("filters").objects { it.getString("tag") to it.getString("name") }
    val looks = j.getJSONArray("looks").objects { Look(it) }
    val version: String = j.getString("version")

    /** The looks made for this filter first, each time after the original. */
    fun looksFor(filter: String): List<Look> {
        val tag = if (filter == "none") "vis" else filter
        return if (tag.isEmpty()) looks else looks.sortedBy { if (it === looks[0]) 0 else if (tag in it.filters) 1 else 2 }
    }

    fun section(name: String) = sections.first { it.name == name }
}

/** A removed spot, in pixels of the finished photo; the place it copies from, if it has one. */
class Spot(j: JSONObject) {
    val kind: String = j.getString("kind")
    val at = Offset(j.getDouble("x").toFloat(), j.getDouble("y").toFloat())
    val r = j.getDouble("r").toFloat()
    val source = if (j.has("sx")) Offset(j.getDouble("sx").toFloat(), j.getDouble("sy").toFloat()) else null
}

/** Something a model found for a mask: "sky", "subject", "background" or "object". */
class Smart(j: JSONObject) {
    val kind: String = j.getString("kind")
    val at = j.getInt("at")                                  // which of the mask's shapes it is
    val missing = j.getBoolean("missing")

    /** Where an object was tapped, and whether that is part of it. */
    val points = j.getJSONArray("points").let { p ->
        List(p.length()) { i -> p.getJSONArray(i).let { Offset(it.getDouble(0).toFloat(), it.getDouble(1).toFloat()) to (it.getInt(2) == 1) } }
    }
}

/** Part of a photo with changes of its own. */
class Mask(j: JSONObject) {
    val name: String = j.getString("name")
    val on = j.getBoolean("on")
    val invert = j.getBoolean("invert")
    val channel: String = j.getString("channel")
    val strokes = j.getInt("strokes")
    val smart = j.getJSONArray("smart").objects { Smart(it) }
    val shapes = j.getJSONArray("shapes").objects { Shape.of(it) }
    val values: Map<String, Float> = j.getJSONObject("values").let { v -> v.keys().asSequence().associateWith { v.getDouble(it).toFloat() } }
}

/** The open photo and where its controls stand. */
class Edit(json: String) {
    private val j = JSONObject(json)
    val id: String = j.getString("id")
    val name: String = j.getString("name")
    val raw = j.getBoolean("raw")
    val width = j.getInt("width")
    val height = j.getInt("height")
    val look: String = j.getString("look")
    val filter: String = j.getString("filter")
    val whiteBalance: String = j.getString("white_balance")
    val cleaning: String = j.getString("cleaning")
    val swap: String = j.getString("swap")
    val changed = j.getBoolean("changed")
    val undo = j.getBoolean("undo")
    val redo = j.getBoolean("redo")
    val edited = j.optBoolean("edited")
    val values: Map<String, Float> = j.getJSONObject("values").let { v -> v.keys().asSequence().associateWith { v.getDouble(it).toFloat() } }
    val switches: Map<String, Boolean> = j.getJSONObject("switches").let { v -> v.keys().asSequence().associateWith { v.getBoolean(it) } }

    /** The crop on the whole (turned) photo: left, top, right, bottom, 0 to 1. While framing, that is what is shown. */
    val crop = j.getJSONArray("crop").let { c -> FloatArray(4) { c.getDouble(it).toFloat() } }
    val framing = j.getBoolean("framing")
    val aspect: String = j.getString("aspect")
    val ratio = j.getDouble("ratio").toFloat()               // width / height the crop keeps; 0: any
    val wholeWidth = j.getJSONArray("whole").getInt(0)
    val wholeHeight = j.getJSONArray("whole").getInt(1)
    val view: String = j.getString("view")                   // another one: every picture of the photo has changed
    val curves: Map<String, List<Point>> = j.getJSONObject("curves").let { c ->
        c.keys().asSequence().associateWith { k -> c.getJSONArray(k).let { p ->
            List(p.length()) { i -> p.getJSONArray(i).let { Point(it.getDouble(0).toFloat(), it.getDouble(1).toFloat()) } } } }
    }

    val spots = j.getJSONArray("spots").objects { Spot(it) }
    val masks = j.getJSONArray("masks").objects { Mask(it) }

    /** The spot or mask the change was about: -1 for none any more, null when it was about something else. */
    val at: Int? = if (j.has("at")) j.getInt("at") else null

    /** What the engine has to say about the change, if anything. */
    val said: String = j.optString("said")

    /** What reading the photo took, when it was read for this answer. */
    val took: String? = j.optJSONObject("took")?.let { took(it) }

    /** The small pictures of the looks are made anew when one of these changes. */
    val underLooks = listOf(id, view, values["temp"], values["tint"], values["exposure"], look.takeIf { "NDVI" in it })
}

/** What an edit file held, and what came of it (take_edits in unveil_phone.py). */
class Taken(j: JSONObject) {
    val count = j.getInt("count")
    val photos = j.getJSONArray("photos").strings()
    val name: String = j.getString("name")
    val mine = j.getBoolean("mine")                          // the open photo got its edit
    private val replaced = j.getInt("replaced")
    private val cant: String = j.getString("cant")
    private val fixed: String = j.getString("fixed")
    private val bad = j.getInt("bad")

    /** There is more to say than what happened. */
    val matters = cant.isNotEmpty() || fixed.isNotEmpty() || bad > 0

    val happened: String = if (mine) "The photo has the edit from the file. Undo brings back the one before." + when (count) {
        1 -> ""
        2 -> " One more edit waits for its photo."
        else -> " ${count - 1} more edits wait for their photos."
    } else if (count == 1) "The edit of $name is in the app: open the photo to see it." +
        (if (replaced > 0) " Undo there brings back the edit it had." else "")
    else "The edits of $count photos are in the app: open a photo to see its edit." +
        (if (replaced > 0) " $replaced of them had another edit here: Undo brings it back." else "")

    val text = listOfNotNull(happened,
        "The phone can't do this yet, so it looks different here: $cant. It is kept, and goes back to the PC with the edit."
            .takeIf { cant.isNotEmpty() },
        "This shows, but can only be changed on the PC: $fixed.".takeIf { fixed.isNotEmpty() },
        "$bad of the edits in the file ${if (bad == 1) "is" else "are"} damaged and left out.".takeIf { bad > 0 }).joinToString("\n\n")
}

fun took(j: JSONObject): String =
    String.format(java.util.Locale.UK, "%.1f s, %,d MB memory", j.getDouble("seconds"), j.getInt("memory"))

fun JSONArray.strings() = List(length()) { getString(it) }
fun <T> JSONArray.objects(make: (JSONObject) -> T) = List(length()) { make(getJSONObject(it)) }
