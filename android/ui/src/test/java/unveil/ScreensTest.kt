package unveil

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import android.net.Uri
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.doubleClick
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipe
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

class TestApp : Application(), HasModel {
    val engine by lazy { ComputerEngine(filesDir) }
    override val model by lazy { Model(this) { engine } }
}

/** The screens with the real engine behind them, used as a person would. Every step leaves a picture in
 *  ui/build/shots. The photo: UNVEIL_TEST_PHOTO, or the made-up one of tests/reference.py. */
@RunWith(RobolectricTestRunner::class)
@Config(application = TestApp::class, sdk = [35], qualifiers = "w448dp-h997dp-xxhdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ScreensTest {
    @get:Rule
    val screen = createAndroidComposeRule<MainActivity>()
    private val model get() = screen.activity.model
    private val android = System.getProperty("unveil.android")!!
    private val photo = Uri.fromFile(File(System.getenv("UNVEIL_TEST_PHOTO") ?: "$android/app/src/androidTest/assets/scene.dng"))
    private val shots = File(android, "ui/build/shots").apply { mkdirs() }

    private fun settle() {
        screen.waitUntil("the work is done", 60_000) { Thread.sleep(20); model.idle }
        screen.waitForIdle()
        screen.waitUntil("the work is done", 60_000) { model.idle }
        screen.waitForIdle()
    }

    private fun shot(name: String) {
        settle()
        draw(name)
    }

    private fun draw(name: String) {
        val windows = screen.onAllNodes(isRoot()).fetchSemanticsNodes().map { (it.root as ViewRootForTest).view.rootView }.distinct()
        val picture = Bitmap.createBitmap(windows[0].width, windows[0].height, Bitmap.Config.ARGB_8888)
        screen.runOnUiThread {
            windows.forEach { w ->                      // a dialog is a window of its own, in the middle
                val canvas = Canvas(picture)
                if (w !== windows[0]) canvas.drawColor(0x99000000.toInt())
                canvas.translate((picture.width - w.width) / 2f, (picture.height - w.height) / 2f)
                w.draw(canvas)
            }
        }
        File(shots, "$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun tap(text: String) = screen.onNodeWithText(text).performClick()

    private fun open() {
        settle()
        screen.runOnUiThread { model.open(photo) }
        settle()
    }

    @Test
    fun everyTab() {
        shot("1 start")
        screen.onNodeWithText("Open photo").assertIsEnabled()
        open()
        assertNull(model.note)
        assertEquals("every look has its picture", model.choices!!.looks.size, model.lookPictures.size)
        screen.onNodeWithContentDescription("Undo").assertIsNotEnabled()
        shot("2 looks")

        val look = model.choices!!.looks[1].name
        tap(look)
        settle()
        assertEquals(look, model.edit!!.look)
        screen.onNodeWithText("Look strength").assertIsDisplayed()
        shot("3 look chosen")

        for (t in Tab.entries.drop(1)) {
            screen.runOnUiThread { model.show(t) }
            shot("4 ${t.label}")
        }

        // a slider: quick pictures while it moves, one step to undo when it is let go
        screen.runOnUiThread { model.show(Tab.LIGHT) }
        screen.onNode(hasContentDescription("Exposure")).performTouchInput { swipe(center, Offset(width * 0.7f, centerY)) }
        settle()
        val v = model.edit!!.values["exposure"]!!
        assertTrue("exposure $v", v in 0.8f..1.6f)
        assertTrue(model.moving.isEmpty())
        shot("5 exposure")
        screen.onNodeWithContentDescription("Undo").performClick()
        settle()
        assertEquals(0f, model.edit!!.values["exposure"])
        screen.onNodeWithContentDescription("Redo").performClick()
        settle()
        assertEquals(v, model.edit!!.values["exposure"])

        // a typed value (typing itself: OnPhoneTest, as a text field in a dialog never comes to rest here)
        screen.runOnUiThread { model.slid(model.choices!!.section("Light").sliders[0], -0.5f) }
        settle()
        assertEquals(-0.5f, model.edit!!.values["exposure"])

        // zoomed in: the part on the screen comes at full detail
        screen.onNode(hasContentDescription("The photo", substring = true)).performTouchInput { doubleClick(center) }
        settle()
        screen.mainClock.advanceTimeBy(400)
        settle()
        assertNotNull(model.area)
        shot("7 zoomed")

        // pick neutral
        screen.runOnUiThread { model.show(Tab.BALANCE) }
        tap("Pick neutral")
        screen.onNode(hasContentDescription("The photo", substring = true)).performTouchInput { down(center); up() }
        screen.mainClock.advanceTimeBy(400)
        settle()
        assertFalse(model.picking)
        assertTrue(model.edit!!.undo)
        shot("8 picked")

        tap("Save")
        shot("9 save")
        tap("Cancel")

        // back to the start: the photo is in the list, and opens with its edit
        screen.onNodeWithContentDescription("Back to the start").performClick()
        settle()
        assertNull(model.edit)
        assertEquals(1, model.recent.size)
        shot("10 recent")
        tap(model.recent[0].name)
        settle()
        assertEquals(look, model.edit!!.look)
        assertEquals(-0.5f, model.edit!!.values["exposure"])
        screen.onNodeWithContentDescription("More").performClick()
        tap("Reset photo")
        settle()
        assertFalse(model.edit!!.changed)
    }

    @Test
    fun cleaningAndFilter() {
        open()
        screen.runOnUiThread { model.show(Tab.DETAIL) }
        tap("Off")
        settle()
        assertEquals("Off", model.edit!!.cleaning)
        screen.onNodeWithText("Hot", substring = true, ignoreCase = true).assertExists()
        screen.runOnUiThread { model.show(Tab.LOOKS) }
        tap("Lens filter")
        shot("11 filters")
        screen.onNode(hasText("Super Color 590nm")).performScrollTo().performClick()
        settle()
        assertEquals("590", model.edit!!.filter)
        assertEquals("LifePixel Super Color 590nm", model.edit!!.whiteBalance)
        shot("12 filter")
    }

    @Test
    fun crop() {
        open()
        val whole = model.edit!!.width to model.edit!!.height
        screen.runOnUiThread { model.show(Tab.CROP) }
        settle()
        assertTrue(model.edit!!.framing)
        shot("20 crop")
        val box = screen.onNode(hasContentDescription("The crop", substring = true))
        box.performTouchInput { swipe(Offset(width - 45f, center.y), Offset(width * 0.7f, center.y)) }
        settle()
        val e = model.edit!!
        assertTrue("${e.width}", e.width in whole.first / 2 until whole.first * 9 / 10)
        assertEquals("the shape stays", whole.first.toFloat() / whole.second, e.width.toFloat() / e.height, 0.01f)
        assertNull(model.framing)
        screen.onNodeWithText("1:1").performScrollTo().performClick()
        settle()
        assertTrue(kotlin.math.abs(model.edit!!.width - model.edit!!.height) <= 1)
        screen.onNode(hasContentDescription("Straighten")).performTouchInput { swipe(center, Offset(width * 0.6f, centerY)) }
        settle()
        assertTrue(model.edit!!.values["angle"]!! in 5f..12f)
        shot("21 turned")
        screen.runOnUiThread { model.show(Tab.EFFECTS) }
        settle()
        assertFalse(model.edit!!.framing)
        assertEquals("the picture has the shape of the crop", 1f, model.picture!!.width.toFloat() / model.picture!!.height, 0.01f)
        assertEquals(1f, model.original!!.width.toFloat() / model.original!!.height, 0.01f)
        shot("22 cropped")
        screen.runOnUiThread { model.show(Tab.CROP) }
        settle()
        screen.onNodeWithText("Reset crop").performScrollTo().performClick()
        settle()
        assertEquals(whole, model.edit!!.width to model.edit!!.height)
        screen.onNodeWithContentDescription("Back to the start").performClick()
        settle()
        assertEquals(Tab.LOOKS, model.tab)
    }

    @Test
    fun cropByHand() {
        val room = androidx.compose.ui.geometry.Size(300f, 200f)
        val box = androidx.compose.ui.geometry.Rect(50f, 50f, 200f, 150f)
        fun check(x: Int, y: Int, by: Offset, ratio: Float) = dragged(box, Hold(x, y), by, room, ratio, 20f).also {
            assertTrue("$it", it.left >= -0.01f && it.top >= -0.01f && it.right <= 300.01f && it.bottom <= 200.01f && it.width >= 19.9f)
            if (ratio > 0) assertEquals(ratio, it.width / it.height, 0.01f)
        }
        assertEquals(Offset(150f, 100f), check(0, 0, Offset(900f, 900f), 0f).topLeft)
        assertEquals(Offset(200f, 150f), check(-1, -1, Offset(-30f, -900f), 1.5f).bottomRight)
        for (x in -1..1) for (y in -1..1) for (dx in listOf(-500f, -20f, 15f, 500f)) for (dy in listOf(-500f, 10f, 500f))
            for (ratio in listOf(0f, 1.5f)) check(x, y, Offset(dx, dy), ratio)
        assertEquals(Hold(1, 0), holdAt(box, Offset(205f, 100f), 20f))
        assertEquals(Hold(0, 0), holdAt(box, Offset(120f, 100f), 20f))
        assertNull(holdAt(box, Offset(5f, 5f), 20f))
    }

    @Test
    fun curves() {
        // as curve_table in engine/ir_grade.py draws it
        val line = listOf(Point(0f, 10f), Point(60f, 40f), Point(150f, 200f), Point(255f, 240f))
        for ((x, y) in listOf(0f to 10.000f, 20f to 14.434f, 60f to 40.000f, 100f to 109.708f, 149f to 199.326f, 200f to 227.326f, 254f to 239.995f))
            assertEquals(y, curveAt(line, x), 0.05f)
        open()
        screen.runOnUiThread { model.show(Tab.CURVES) }
        settle()
        val curve = screen.onNode(hasContentDescription("Curve"))
        curve.performTouchInput { swipe(center, Offset(center.x, height * 0.3f)) }
        settle()
        assertEquals(3, model.edit!!.curves["rgb"]!!.size)
        assertTrue(model.edit!!.curves["rgb"]!![1].y > 160)
        assertNull(model.bending)
        tap("Blue")
        curve.performTouchInput { swipe(Offset(width * 0.3f, height * 0.7f), Offset(width * 0.35f, height * 0.85f)) }
        shot("23 curves")
        tap("Remove point")
        settle()
        assertEquals(2, model.edit!!.curves["b"]!!.size)
        screen.onNodeWithContentDescription("Undo").performClick()
        settle()
        assertEquals(3, model.edit!!.curves["b"]!!.size)
    }

    /** While `what` is held up these words are on the screen, and gone after it. */
    private fun waits(words: String, picture: String, what: () -> Unit) {
        val engine = (screen.activity.application as TestApp).engine
        val hold = java.util.concurrent.CountDownLatch(1)
        engine.hold = hold
        try {
            what()
            screen.waitUntil(words, 10_000) { screen.onAllNodes(hasText(words)).fetchSemanticsNodes().isNotEmpty() }
            draw(picture)
        } finally {
            engine.hold = null
            hold.countDown()
        }
        settle()
        screen.waitUntil("$words is gone", 10_000) { screen.onAllNodes(hasText(words)).fetchSemanticsNodes().isEmpty() }
    }

    @Test
    fun messagesWhileItWorks() {
        settle()
        waits("Opening...", "30 opening") { screen.runOnUiThread { model.open(photo) } }
        waits("Updating the photo...", "31 updating") { tap(model.choices!!.looks[1].name) }
        waits("Updating the photo...", "32 crop") { screen.runOnUiThread { model.show(Tab.CROP) } }
        screen.runOnUiThread { model.show(Tab.DETAIL) }
        settle()
        waits("Cleaning...", "33 cleaning") { tap("High quality") }
        waits("Updating the photo...", "34 undo") { screen.onNodeWithContentDescription("Undo").performClick() }
        waits("Saving...", "35 saving") {
            tap("Save")
            screen.onAllNodes(hasText("Save")).onLast().performClick()
        }
    }

    @Test
    fun aFileThatIsNoPhoto() {
        settle()
        val bad = File(screen.activity.cacheDir, "letter.nef").apply { writeText("hello") }
        screen.runOnUiThread { model.open(Uri.fromFile(bad)) }
        settle()
        assertNull(model.edit)
        assertTrue(model.note!!.text, "didn't work" in model.note!!.text)
        shot("13 no photo")
        screen.runOnUiThread { model.open(Uri.fromFile(File("/nowhere.nef"))) }
        settle()
        assertTrue(model.note!!.text, "moved or deleted" in model.note!!.text)
        screen.runOnUiThread { model.open(photo) }
        settle()
        assertNotNull(model.edit)
    }

    @Test
    fun onItsSide() {
        open()
        RuntimeEnvironment.setQualifiers("w997dp-h448dp-land-xxhdpi")
        screen.activityRule.scenario.recreate()
        settle()
        assertNotNull("the photo stays open when the phone is turned", model.edit)
        shot("14 on its side")
    }
}
