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
        screen.runOnUiThread { model.show(Tab.CLEAN) }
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
