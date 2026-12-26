package trial

import android.app.Activity
import android.app.ActivityManager
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.Log
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.Button
import android.widget.CompoundButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.Switch
import android.widget.TextView
import java.io.File
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/** One screen: open a photo, choose a look, save a JPEG, and see what each step took. */
class MainActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private val wanted = AtomicInteger()                 // only the newest preview asked for is made
    private lateinit var engine: Engine

    private lateinit var picture: ImageView
    private lateinit var busy: ProgressBar
    private lateinit var status: TextView
    private lateinit var openButton: Button
    private lateinit var saveButton: Button
    private lateinit var lookButton: Button
    private lateinit var balanceButton: Button
    private lateinit var exposureText: TextView
    private lateinit var results: TextView

    @Volatile
    private var photo: File? = null
    private var plain: Bitmap? = null                    // without a look, shown while the picture is held
    private var shown: Bitmap? = null
    private var ready = false                            // a photo is open in the engine
    private var clean = true
    private var swap = false
    private var exposure = 0.0
    private var look = ""
    private var balance = ""
    private val notes = linkedMapOf<String, String>()    // the results, a line each

    @Volatile
    var jobs = 0                                         // still running (the tests wait for 0)
        private set

    var problem: String? = null                          // the last thing that went wrong with this photo
        private set

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        setContentView(layout())
        val m = ActivityManager.MemoryInfo().also { getSystemService(ActivityManager::class.java).getMemoryInfo(it) }
        notes["Phone"] = "${Build.MODEL}, Android ${Build.VERSION.RELEASE}, ${m.totalMem / 1_000_000_000} GB memory"
        enable()
        job("Starting") {
            val t0 = System.nanoTime()
            engine = Engine(this)
            val seconds = (System.nanoTime() - t0) / 1e9
            runOnUiThread {
                look = engine.looks.first()
                balance = engine.whiteBalances.first()
                notes["Start"] = "%.1f s".format(Locale.UK, seconds)
                names()
            }
        }
    }

    override fun onDestroy() {
        worker.shutdown()
        super.onDestroy()
    }

    // ---- the screen
    private fun layout(): View {
        val gap = (12 * resources.displayMetrics.density).toInt()
        fun row(vararg views: View) = LinearLayout(this).apply {
            views.forEach { addView(it, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)) }
        }
        fun button(text: String, click: () -> Unit) = Button(this).apply {
            this.text = text
            isAllCaps = false
            setOnClickListener { click() }
        }
        fun switch(text: String, on: Boolean, change: (Boolean) -> Unit) = Switch(this).apply {
            this.text = text
            isChecked = on
            setPadding(gap, gap, gap, gap)
            setOnCheckedChangeListener { _: CompoundButton, v: Boolean -> change(v) }
        }
        picture = ImageView(this).apply {
            contentDescription = "The photo. Hold it to see it without the look."
            setOnTouchListener { v, e ->
                when (e.action) {
                    MotionEvent.ACTION_DOWN -> plain?.let { setImageBitmap(it) }
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                        shown?.let { setImageBitmap(it) }
                        v.performClick()
                    }
                }
                true
            }
        }
        busy = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { isIndeterminate = true }
        status = TextView(this).apply { gravity = Gravity.CENTER; setPadding(gap, gap / 2, gap, gap / 2) }
        openButton = button("Open photo") {
            startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"), OPEN)
        }
        saveButton = button("Save JPEG") { save() }
        lookButton = button("Look") { choose("Look", engine.looks, look) { look = it; preview() } }
        balanceButton = button("White balance") {
            choose("RAW white balance", engine.whiteBalances, balance) { balance = it; load() }
        }
        exposureText = TextView(this).apply { setPadding(gap, 0, gap, 0) }
        val slider = SeekBar(this).apply {
            max = 60                                     // -3 to +3 stops, in steps of 0.1
            progress = 30
            contentDescription = "Exposure"
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(bar: SeekBar, at: Int, byUser: Boolean) {
                    exposure = (at - 30) / 10.0
                    names()
                    preview()
                }
                override fun onStartTrackingTouch(bar: SeekBar) {}
                override fun onStopTrackingTouch(bar: SeekBar) {}
            })
        }
        results = TextView(this).apply { textSize = 12f; setPadding(gap, gap, gap, gap); setTextIsSelectable(true) }
        val controls = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(row(openButton, saveButton))
            addView(row(lookButton, balanceButton))
            addView(exposureText)
            addView(slider)
            addView(switch("Swap red and blue", swap) { swap = it; preview() })
            addView(switch("Clean: hot pixels and noise", clean) { clean = it; load() })
            addView(results)
            addView(button("Copy results") {
                getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Unveil test", results.text))
                status.text = "Results copied"
            })
            addView(button("Licences") {
                val text = listOf("LICENCES.txt", "LICENCE.txt").joinToString("\n\n") { f ->
                    assets.open(f).bufferedReader().use { it.readText() }
                }
                AlertDialog.Builder(this@MainActivity).setTitle("Licences").setMessage(text).setPositiveButton("Close", null).show()
            })
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(picture, LinearLayout.LayoutParams(-1, 0, 1f))
            addView(busy)
            addView(status)
            addView(ScrollView(this@MainActivity).apply { addView(controls) }, LinearLayout.LayoutParams(-1, 0, 1f))
            setOnApplyWindowInsetsListener { v, insets ->
                val bars = if (Build.VERSION.SDK_INT >= 30)
                    insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()) else insets.systemWindowInsets
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        }
    }

    private fun names() {
        lookButton.text = "Look: $look"
        balanceButton.text = "RAW white balance: $balance"
        exposureText.text = "Exposure %+.1f".format(Locale.UK, exposure)
        results.text = notes.entries.joinToString("\n") { "${it.key}: ${it.value}" }
    }

    private fun enable() {
        val idle = jobs == 0 && look.isNotEmpty()
        busy.visibility = if (jobs > 0) View.VISIBLE else View.INVISIBLE
        openButton.isEnabled = idle
        balanceButton.isEnabled = idle
        lookButton.isEnabled = look.isNotEmpty()
        saveButton.isEnabled = idle && ready
        if (jobs > 0) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    private fun choose(title: String, from: List<String>, now: String, chosen: (String) -> Unit) {
        AlertDialog.Builder(this).setTitle(title)
            .setSingleChoiceItems(from.toTypedArray(), from.indexOf(now)) { d, i ->
                d.dismiss()
                chosen(from[i])
                names()
            }.setNegativeButton("Cancel", null).show()
    }

    // ---- the work, one job after another in the background
    private fun job(what: String, work: () -> Unit) {
        jobs++
        status.text = "$what..."
        enable()
        worker.execute {
            val wrong = try {
                work()
                null
            } catch (e: Throwable) {
                Log.e(TAG, what, e)
                e.message ?: e.toString()
            }
            runOnUiThread {
                jobs--
                if (wrong != null) {
                    problem = wrong
                    status.text = "$what didn't work: ${wrong.lineSequence().first()}"
                    notes["Problem"] = "$what: $wrong"
                    names()
                } else if (jobs == 0 && problem == null) status.text = if (ready) "Hold the photo to see it without the look" else "Open a RAW photo or a JPEG"
                enable()
            }
        }
    }

    private fun took(t: Took) = "%.2f s, %,d MB memory".format(Locale.UK, t.seconds, t.memory)

    @Deprecated("The simple way, for one screen")
    override fun onActivityResult(request: Int, result: Int, data: Intent?) {
        super.onActivityResult(request, result, data)
        if (request == OPEN && result == RESULT_OK) data?.data?.let { open(it) }
    }

    /** Copy the photo into the app (the engine reads files), then load it. */
    fun open(uri: Uri) {
        ready = false
        photo = null
        problem = null
        job("Copying the photo") {
            val folder = File(cacheDir, "photo").apply { deleteRecursively(); mkdirs() }
            val copy = File(folder, nameOf(uri).replace(Regex("[^A-Za-z0-9._-]"), "_"))
            contentResolver.openInputStream(uri)!!.use { from -> copy.outputStream().use { from.copyTo(it) } }
            photo = copy
        }
        notes.keys.retainAll(setOf("Phone", "Start"))
        load()
    }

    private fun nameOf(uri: Uri): String {
        if (uri.scheme == "content") contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst() && !it.isNull(0)) return it.getString(0)
        }
        return uri.lastPathSegment ?: "photo"
    }

    private fun load() {
        if (photo == null && jobs == 0) return
        ready = false
        val (withClean, wb) = clean to balance
        job(if (withClean) "Opening and cleaning" else "Opening") {
            val file = photo ?: return@job                   // it couldn't be copied
            val t = engine.open(file, withClean, wb)
            val first = decode(engine.preview(engine.looks.first(), 0.0, false).first)
            runOnUiThread {
                ready = true
                plain = first
                shown = first
                picture.setImageBitmap(first)
                notes["Photo"] = "${file.name}, ${t.all.getInt("width")} x ${t.all.getInt("height")}"
                notes[if (withClean) "Open and clean" else "Open, no cleaning"] = took(t)
                names()
                preview()
            }
        }
    }

    private fun preview() {
        if (!ready) return
        val me = wanted.incrementAndGet()
        val (l, e, s) = Triple(look, exposure, swap)
        job("Applying the look") {
            if (me != wanted.get()) return@job               // a newer one is waiting
            val (jpeg, t) = engine.preview(l, e, s)
            val made = decode(jpeg)
            runOnUiThread {
                shown = made
                picture.setImageBitmap(made)
                notes["Preview"] = took(t)
                names()
            }
        }
    }

    private fun decode(jpeg: ByteArray) = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)

    fun save() {
        val from = photo ?: return
        val (l, e, s) = Triple(look, exposure, swap)
        job("Saving") {
            val out = File(cacheDir, "saved.jpg")
            try {
                val t = engine.save(out, l, e, s)
                val name = "${from.nameWithoutExtension}_Unveil.jpg"
                val values = ContentValues().apply {
                    put(MediaStore.Images.Media.DISPLAY_NAME, name)
                    put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
                    put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/Unveil")
                    put(MediaStore.Images.Media.IS_PENDING, 1)      // other apps see it once it is complete
                }
                val to = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: error("no room for it")
                try {
                    contentResolver.openOutputStream(to)!!.use { o -> out.inputStream().use { it.copyTo(o) } }
                } catch (x: Throwable) {
                    contentResolver.delete(to, null, null)
                    throw x
                }
                contentResolver.update(to, ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }, null, null)
                runOnUiThread {
                    notes["Save"] = took(t)
                    notes["Saved as"] = "Pictures/Unveil/$name"
                    names()
                }
            } finally {
                out.delete()
            }
        }
    }

    /** For the tests: choose a look as the list does. */
    fun use(newLook: String) {
        look = newLook
        names()
        preview()
    }

    companion object {
        private const val OPEN = 1
        private const val TAG = "Unveil"
    }
}
