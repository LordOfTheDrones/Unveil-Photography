package unveil.app

import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.MediaStore
import android.system.Os
import android.util.Log
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipe
import androidx.compose.ui.test.swipeRight
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import com.chaquo.python.Python
import unveil.MainActivity
import unveil.Tab
import java.io.File
import kotlin.math.abs

/** The app and its engine on a phone or emulator, against what a computer made of the same made-up
 *  RAW file (android/tests/reference.py puts both in this test's assets). */
@RunWith(AndroidJUnit4::class)
class OnPhoneTest {
    @get:Rule
    val screen = createAndroidComposeRule<MainActivity>()
    private val inst = InstrumentationRegistry.getInstrumentation()
    private val app = inst.targetContext
    private val model get() = screen.activity.model
    private val shots = File(app.getExternalFilesDir(null), "shots").apply { mkdirs() }

    private fun asset(name: String) = inst.context.assets.open(name).use { it.readBytes() }

    private fun scene() = File(app.filesDir, "scene.dng").apply { writeBytes(asset("scene.dng")) }

    private fun difference(a: ByteArray, b: ByteArray): Double {
        val x = BitmapFactory.decodeByteArray(a, 0, a.size)
        val y = BitmapFactory.decodeByteArray(b, 0, b.size)
        assertEquals("width", y.width, x.width)
        assertEquals("height", y.height, x.height)
        val p = IntArray(x.width)
        val q = IntArray(x.width)
        var sum = 0L
        for (row in 0 until x.height) {
            x.getPixels(p, 0, x.width, 0, row, x.width, 1)
            y.getPixels(q, 0, x.width, 0, row, x.width, 1)
            for (i in p.indices) for (s in intArrayOf(0, 8, 16)) sum += abs((p[i] shr s and 255) - (q[i] shr s and 255))
        }
        return sum / (3.0 * x.width * x.height)
    }

    @Test
    fun sameColoursAsOnAComputer() {
        for (part in listOf("PIL._imaging", "PIL._imagingft")) Python.getInstance().getModule(part)
        val folder = File(app.cacheDir, "test").apply { deleteRecursively(); mkdirs() }
        val cases = JSONArray(String(asset("cases.json")))
        for (i in 0 until cases.length()) {
            File(app.filesDir, "edits").deleteRecursively()
            val engine = PythonEngine(app)
            val said = mutableListOf<Float>()
            engine.onProgress = { said.add(it) }
            val opened = JSONObject(engine.call("open", scene().path, "scene.dng") as String).getJSONObject("took")
            assertTrue("opening: $said", said.size > 4 && said.first() == 0f && said.last() > 0.85f)
            val calls = cases.getJSONArray(i)
            for (k in 0 until calls.length()) {
                val c = calls.getJSONArray(k)
                val from = System.nanoTime()
                engine.call(c.getString(0), *Array(c.length() - 1) { c.get(it + 1) })
                if ("smart" in c.getString(0) || "object" in c.getString(0))
                    Log.i("UnveilTest", "$c took %.1f s".format((System.nanoTime() - from) / 1e9))
            }
            val out = File(folder, "out.jpg")
            val d = difference(engine.call("preview", false) as ByteArray, asset("preview$i.jpg"))
            said.clear()
            val saved = engine.call("save", out.path)
            assertTrue("saving: $said", said.size > 1 && said.first() == 0f && said == said.sorted())
            val e = difference(out.readBytes(), asset("saved$i.jpg"))
            engine.call("close")
            Log.i("UnveilTest", "case $i: preview off by %.4f, saved by %.4f of 255; open %s, save %s".format(d, e, opened, saved))
            assertTrue("case $i: $d, $e", d < 0.3 && e < 0.3)
        }
        File(app.filesDir, "edits").deleteRecursively()
    }

    /** ONNX Runtime reports to Microsoft unless it is stopped: nothing of that may be in the app or start with it. */
    @Test
    fun nothingIsReported() {
        assertEquals("1", Os.getenv("ORT_DISABLE_TELEMETRY"))
        val info = app.packageManager.getPackageInfo(app.packageName,
            PackageManager.GET_PROVIDERS or PackageManager.GET_PERMISSIONS)
        val names = info.providers.orEmpty().map { it.name }
        assertTrue("$names", names.none { "onnxruntime" in it })
        assertTrue("android.permission.ACCESS_NETWORK_STATE" !in info.requestedPermissions.orEmpty())
        val client = Class.forName("ai.onnxruntime.TelemetryInitializer").getDeclaredField("client").apply { isAccessible = true }
        assertNull("the part that sends the reports", client.get(null))
    }

    private fun settle(name: String? = null) {
        screen.waitUntil("the work is done", 120_000) { Thread.sleep(50); model.idle }
        screen.waitForIdle()
        screen.waitUntil("the work is done", 120_000) { model.idle }
        if (name != null) {
            Thread.sleep(500)
            inst.uiAutomation.takeScreenshot().let { b ->
                File(shots, "$name.png").outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
            }
        }
    }

    @Test
    fun openEditSave() {
        settle("start")
        screen.runOnUiThread { model.open(Uri.fromFile(scene())) }
        settle("opened")
        assertNull(model.note)
        val look = model.choices!!.looks[1].name
        screen.onNodeWithText(look).performClick()
        settle("look")
        assertEquals(look, model.edit!!.look)

        screen.runOnUiThread { model.show(Tab.LIGHT) }
        screen.onNode(hasContentDescription("Contrast")).performTouchInput { swipeRight(centerX, right * 0.7f) }
        settle()
        assertTrue(model.edit!!.values["contrast"]!! > 10)
        screen.onNodeWithText("0.00 EV").performClick()
        screen.onNode(SemanticsMatcher("a text field") { it.config.contains(SemanticsActions.SetText) }).performTextReplacement("0,75")
        settle("typing")
        screen.onNodeWithText("Set").performClick()
        settle("light")
        assertEquals(0.75f, model.edit!!.values["exposure"])

        screen.runOnUiThread { model.show(Tab.CROP) }
        settle()
        screen.onNode(hasContentDescription("The crop", substring = true)).performTouchInput {
            swipe(Offset(width - 45f, center.y), Offset(width * 0.75f, center.y))
        }
        settle("crop")
        val wide = model.edit!!.width
        assertTrue("$wide", wide in 3000..5400)
        screen.runOnUiThread { model.show(Tab.CURVES) }
        settle()
        screen.onNode(hasContentDescription("Curve")).performTouchInput { swipe(center, Offset(center.x, height * 0.4f)) }
        settle("curves")
        assertEquals(3, model.edit!!.curves["rgb"]!!.size)
        screen.runOnUiThread { model.show(Tab.EFFECTS) }
        settle("effects")

        val photo = screen.onNode(hasContentDescription("The photo", substring = true))
        screen.runOnUiThread { model.show(Tab.RETOUCH) }
        settle()
        photo.performTouchInput { down(center); up() }
        settle()
        assertEquals("heal", model.edit!!.spots.single().kind)
        screen.onNodeWithText("Fill area").performClick()
        photo.performTouchInput { swipe(center + Offset(-200f, 60f), center + Offset(-60f, 60f)) }
        settle("retouch")
        assertEquals("fill", model.edit!!.spots.last().kind)
        screen.onNodeWithText("Find blemishes on faces").performScrollTo().performClick()
        settle()
        assertEquals("No face found", model.note!!.text)
        screen.runOnUiThread { model.show(Tab.MASKS); model.addMask("gradient") }
        settle()
        photo.performTouchInput { swipe(center, center + Offset(120f, 60f)) }      // the middle of the gradient
        settle("masks")
        assertEquals(1, model.edit!!.masks.single().shapes.size)
        screen.runOnUiThread { model.slidMask(model.choices!!.maskSliders[0], 0.8f) }
        settle("mask")
        assertTrue(!model.showMask)
        screen.runOnUiThread { model.note = null; model.smart("sky", true) }
        settle("sky")
        assertEquals(listOf("sky"), model.edit!!.masks.last().smart.map { it.kind })
        screen.runOnUiThread { model.note = null }

        screen.onNodeWithText("Save").performClick()
        settle("save")
        screen.onAllNodesWithText("Save").onLast().performClick()
        screen.waitUntil("Saving...", 5_000) { screen.onAllNodesWithText("Saving...").fetchSemanticsNodes().isNotEmpty() }
        screen.waitUntil("it is saved", 120_000) { model.note != null }
        settle("saved")
        val at = model.note!!.share
        assertNotNull(model.note!!.text, at)
        app.contentResolver.query(at!!, arrayOf(MediaStore.Images.Media.DISPLAY_NAME, MediaStore.Images.Media.WIDTH), null, null, null)!!.use {
            assertTrue(it.moveToFirst())
            assertTrue(it.getString(0), it.getString(0).startsWith("scene_Unveil"))
            assertEquals(wide, it.getInt(1))
        }
        Log.i("UnveilTest", model.results.joinToString("; "))

        // the edit as a file where a PC finds it, and from there back onto the photo
        val masks = model.edit!!.masks.size
        screen.runOnUiThread { model.note = null; model.saveEdits(false) }
        settle("edit file")
        val file = model.note!!.share
        assertNotNull(model.note!!.text, file)
        app.contentResolver.query(file!!, arrayOf(MediaStore.MediaColumns.DISPLAY_NAME, MediaStore.MediaColumns.RELATIVE_PATH), null, null, null)!!.use {
            assertTrue(it.moveToFirst())
            assertEquals("scene.unveil", it.getString(0))
            assertEquals("Download/Unveil/", it.getString(1))
        }
        screen.runOnUiThread { model.reset() }
        settle()
        assertEquals(0, model.edit!!.masks.size)
        screen.runOnUiThread { model.openFile(file) }
        settle("edit file back")
        assertEquals(masks, model.edit!!.masks.size)
        assertEquals(wide, model.edit!!.width)
        assertEquals(0.75f, model.edit!!.values["exposure"])
        screen.runOnUiThread { model.close() }
        settle("recent")
        assertEquals(1, model.recent.size)
    }
}
