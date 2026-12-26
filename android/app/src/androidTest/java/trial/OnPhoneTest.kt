package trial

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.util.Log
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.chaquo.python.Python
import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import kotlin.math.abs

/** The app and its engine on a phone or emulator, against what a computer made of the same made-up
 *  RAW file (android/tests/reference.py puts both in this test's assets). */
@RunWith(AndroidJUnit4::class)
class OnPhoneTest {
    private val inst = InstrumentationRegistry.getInstrumentation()
    private val app = inst.targetContext
    private val shots = File(app.getExternalFilesDir(null), "shots").apply { mkdirs() }

    private fun asset(name: String) = inst.context.assets.open(name).use { it.readBytes() }

    private fun scene() = File(app.cacheDir, "scene.dng").apply { writeBytes(asset("scene.dng")) }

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
        val engine = Engine(app)
        for (part in listOf("PIL._imaging", "PIL._imagingft")) Python.getInstance().getModule(part)
        val cases = JSONArray(String(asset("cases.json")))
        for (i in 0 until cases.length()) {
            val c = cases.getJSONObject(i)
            val opened = engine.open(scene(), c.getBoolean("clean"), c.getString("balance"))
            val (jpeg, _) = engine.preview(c.getString("look"), c.getDouble("exposure"), c.getBoolean("swap"))
            val out = File(app.cacheDir, "out.jpg")
            val saved = engine.save(out, c.getString("look"), c.getDouble("exposure"), c.getBoolean("swap"))
            val d = difference(jpeg, asset("preview$i.jpg"))
            val e = difference(out.readBytes(), asset("saved$i.jpg"))
            Log.i("UnveilTest", "case $i: preview off by %.4f, saved by %.4f of 255; open %s, save %s".format(d, e, opened.all, saved.all))
            assertTrue("case $i: $d, $e", d < 0.3 && e < 0.3)
        }
    }

    @Test
    fun openLookSaveInTheApp() {
        ActivityScenario.launch(MainActivity::class.java).use { s ->
            settle(s, "start")
            s.onActivity { it.open(Uri.fromFile(scene())) }
            settle(s, "opened")
            s.onActivity { it.use("Aerochrome by white balance, crimson - 550nm / 590nm (Kolari, Rob Shea)") }
            settle(s, "look")
            s.onActivity { it.save() }
            settle(s, "saved")
            s.onActivity { it.open(Uri.fromFile(File(app.cacheDir, "nothing.nef"))) }
            settle(s, "problem", works = false)
        }
    }

    private fun settle(s: ActivityScenario<MainActivity>, name: String, works: Boolean = true) {
        val until = System.currentTimeMillis() + 180_000
        var left = 1
        while (left > 0) {
            assertTrue("$name takes too long", System.currentTimeMillis() < until)
            Thread.sleep(300)
            s.onActivity { left = it.jobs }
        }
        Thread.sleep(700)
        s.onActivity { assertEquals(name, works, it.problem == null) }
        inst.uiAutomation.takeScreenshot().let { b ->
            File(shots, "$name.png").outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
    }
}
