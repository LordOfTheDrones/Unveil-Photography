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

    private val photoView get() = screen.onNode(hasContentDescription("The photo", substring = true))

    /** Where a part of the photo (0 to 1) is in the view, while it isn't zoomed. */
    private fun androidx.compose.ui.test.TouchInjectionScope.on(x: Float, y: Float): Offset {
        val e = model.edit!!
        val fit = minOf(width.toFloat() / e.width, height.toFloat() / e.height)
        return Offset((width - e.width * fit) / 2 + x * e.width * fit, (height - e.height * fit) / 2 + y * e.height * fit)
    }

    private fun assertAt(x: Float, y: Float, at: Offset) {
        val e = model.edit!!
        assertEquals("across", x, at.x / e.width, 0.02f)
        assertEquals("down", y, at.y / e.height, 0.02f)
    }

    @Test
    fun retouch() {
        open()
        screen.runOnUiThread { model.show(Tab.RETOUCH) }
        settle()
        screen.onNodeWithText("Remove circle").assertIsNotEnabled()
        photoView.performTouchInput { down(on(0.4f, 0.5f)); up() }
        shot("40 heal")
        val healed = model.edit!!.spots.single()
        assertEquals("heal", healed.kind)
        assertAt(0.4f, 0.5f, healed.at)
        assertNotNull(healed.source)
        assertEquals(0, model.spot)

        // the circle, then the place it copies from, are dragged; its size follows the slider
        photoView.performTouchInput { swipe(on(0.4f, 0.5f), on(0.6f, 0.4f)) }
        settle()
        assertAt(0.6f, 0.4f, model.edit!!.spots.single().at)
        val from = model.edit!!.spots[0].source!!
        val e = model.edit!!
        photoView.performTouchInput { swipe(on(from.x / e.width, from.y / e.height), on(0.3f, 0.3f)) }
        settle()
        assertAt(0.3f, 0.3f, model.edit!!.spots.single().source!!)
        assertAt(0.6f, 0.4f, model.edit!!.spots.single().at)
        screen.onNode(hasContentDescription(model.choices!!.tools.getValue("spot").name)).performTouchInput { swipe(center, Offset(width * 0.8f, centerY)) }
        settle()
        assertTrue(model.edit!!.spots[0].r > healed.r)
        assertEquals(model.tool("spot") / 100 * model.edit!!.wholeWidth, model.edit!!.spots[0].r, 2f)

        // two fingers zoom and add nothing
        photoView.performTouchInput {
            down(0, center - Offset(60f, 0f)); down(1, center + Offset(60f, 0f))
            repeat(10) { updatePointerBy(0, Offset(-20f, 0f)); updatePointerBy(1, Offset(20f, 0f)); move() }
            up(0); up(1)
        }
        settle()
        screen.mainClock.advanceTimeBy(400)
        settle()
        assertEquals(1, model.edit!!.spots.size)
        assertNotNull(model.area)
        shot("41 zoomed")
        screen.runOnUiThread { model.open(photo) }              // (not zoomed again)
        settle()
        screen.runOnUiThread { model.show(Tab.RETOUCH) }
        settle()

        tap("Fill area")
        photoView.performTouchInput {
            down(on(0.2f, 0.7f)); moveTo(on(0.25f, 0.72f)); moveTo(on(0.3f, 0.7f))
        }
        screen.mainClock.advanceTimeBy(100)
        draw("42 painting")
        photoView.performTouchInput { up() }
        settle()
        assertEquals("fill", model.edit!!.spots.last().kind)
        assertEquals(1, model.spot)
        shot("43 filled")
        screen.onNodeWithText("Fill another way").performScrollTo().performClick()
        settle()
        assertEquals(2, model.edit!!.spots.size)
        screen.onNodeWithText("Remove circle").performScrollTo().performClick()
        settle()
        assertEquals(1, model.edit!!.spots.size)
        screen.onNodeWithContentDescription("Undo").performClick()
        settle()
        screen.onNodeWithText("Find blemishes on faces").performScrollTo().performClick()
        settle()
        assertNotNull("it says that there is no face", model.note)
        shot("44 no face")
        screen.onNodeWithText("Remove all 2").performScrollTo().performClick()
        settle()
        assertTrue(model.edit!!.spots.isEmpty())
    }

    @Test
    fun masks() {
        open()
        screen.runOnUiThread { model.show(Tab.MASKS) }
        shot("50 no masks")
        tap("+ New mask")
        screen.waitForIdle()
        tap("Gradient")
        settle()
        assertEquals(0, model.mask)
        assertTrue(model.showMask)
        shot("51 gradient")
        val before = model.edit!!.masks[0].shapes.single()
        assertEquals(before.at, model.shape)
        val e = model.edit!!
        photoView.performTouchInput { swipe(on(before.a.x / e.width, before.a.y / e.height), on(0.3f, 0.2f)) }
        settle()
        assertAt(0.3f, 0.2f, model.edit!!.masks[0].shapes[0].a)
        assertEquals(before.b.x, model.edit!!.masks[0].shapes[0].b.x, 2f)
        assertNull(model.shaping)

        // the first change hides the red, and is one step to undo
        val bright = model.choices!!.maskSliders.first { it.key == "exposure" }
        screen.onNode(hasContentDescription(bright.name)).performScrollTo().performTouchInput { swipe(center, Offset(width * 0.7f, centerY)) }
        settle()
        val v = model.edit!!.masks[0].values["exposure"]!!
        assertTrue("$v", v > 0.3f)
        assertFalse(model.showMask)
        assertTrue(model.moving.isEmpty())
        shot("52 brighter")
        screen.onNodeWithContentDescription("Undo").performClick()
        settle()
        assertEquals(0f, model.edit!!.masks[0].values["exposure"])
        screen.onNodeWithContentDescription("Redo").performClick()
        settle()

        // painted
        tap("+ New mask")
        screen.waitForIdle()
        tap("Brush")
        settle()
        assertEquals(1, model.mask)
        assertEquals(Finger.PAINT, model.finger)
        photoView.performTouchInput { swipe(on(0.3f, 0.7f), on(0.7f, 0.6f)) }
        settle()
        assertEquals(1, model.edit!!.masks[1].strokes)
        shot("53 painted")
        tap("Erase")
        photoView.performTouchInput { down(on(0.5f, 0.65f)); up() }
        settle()
        assertEquals(2, model.edit!!.masks[1].strokes)
        tap("+ Add")
        screen.waitForIdle()
        tap("Ellipse")
        settle()
        assertEquals(Finger.MOVE, model.finger)
        val round = model.edit!!.masks[1].shapes.single()
        photoView.performTouchInput {
            val at = round.handles.getValue(Shape.Handle.RX)
            swipe(on(at.x / e.width, at.y / e.height), on(round.a.x / e.width + 0.3f, round.a.y / e.height + 0.1f))
        }
        settle()
        assertTrue(model.edit!!.masks[1].shapes[0].angle in 5f..30f)
        shot("54 ellipse")
        screen.onNodeWithText("Everywhere else instead").performScrollTo()
        shot("55 the mask's own")
        screen.onNodeWithText("Remove shape").performScrollTo().performClick()
        settle()
        assertTrue(model.edit!!.masks[1].shapes.isEmpty())

        // leaving the tab leaves the red; undoing a mask leaves another chosen
        screen.runOnUiThread { model.show(Tab.LIGHT) }
        shot("56 light")
        screen.runOnUiThread { model.show(Tab.MASKS) }
        settle()
        repeat(4) { screen.onNodeWithContentDescription("Undo").performClick(); settle() }
        assertTrue("${model.mask}", model.mask < model.edit!!.masks.size)
        shot("57 undone")
        repeat(5) { if (model.edit!!.undo) { screen.onNodeWithContentDescription("Undo").performClick(); settle() } }
        assertEquals(-1, model.mask)
        shot("58 all undone")
    }

    @Test
    fun shapesByHand() {
        val g = Shape(0, true, Offset(10f, 10f), Offset(10f, 90f))
        assertEquals(Offset(15f, 55f), g.dragged(Shape.Handle.MIDDLE, Offset(5f, 5f)).handles[Shape.Handle.MIDDLE])
        assertEquals(g.a, g.dragged(Shape.Handle.B, Offset(3f, 0f)).a)
        val o = Shape(0, false, Offset(100f, 100f), rx = 50f, ry = 20f, feather = 0.4f)
        val turned = o.dragged(Shape.Handle.RX, Offset(-50f, 60f))
        assertEquals(90f, turned.angle, 0.01f)
        assertEquals(60f, turned.rx, 0.01f)
        assertEquals(35f, o.dragged(Shape.Handle.RY, Offset(0f, 15f)).ry, 0.01f)
        assertEquals(0.2f, o.dragged(Shape.Handle.FEATHER, Offset(10f, 0f)).feather, 0.01f)
        for (s in listOf(g, turned)) assertEquals(s, Shape.of(org.json.JSONObject(s.json()).put("at", 0)))
    }

    @Test
    fun smartMasks() {
        val engine = (screen.activity.application as TestApp).engine
        fun choose(menu: String, what: String) {
            screen.onNodeWithText(menu).performScrollTo().performClick()
            screen.waitForIdle()
            screen.onAllNodes(hasText(what)).onLast().performClick()
            settle()
        }
        open()
        screen.runOnUiThread { model.show(Tab.MASKS) }
        settle()
        // the sky comes with the app
        choose("+ New mask", "Sky")
        assertEquals("Sky 1", model.edit!!.masks.single().name)
        assertEquals("sky", model.edit!!.masks[0].smart.single().kind)
        assertFalse(model.edit!!.masks[0].smart[0].missing)
        assertTrue(model.showMask)
        assertEquals(Finger.PAINT, model.finger)
        shot("60 sky")

        // the subject has to be downloaded: not without asking, and it can be cancelled
        choose("+ New mask", "Subject")
        assertNotNull(model.ask)
        shot("61 ask")
        tap("Not now")
        settle()
        assertEquals(1, model.edit!!.masks.size)
        choose("+ New mask", "Subject")
        engine.stopping = false
        waits("Downloading...", "62 downloading", 0f) {
            tap("Download")
            screen.waitForIdle()
            screen.onNodeWithText("Cancel").performClick()
        }
        assertEquals(1, model.edit!!.masks.size)
        assertEquals(0L, model.downloaded)
        choose("+ New mask", "Background")
        tap("Download")
        settle()
        assertEquals("background", model.edit!!.masks[1].smart.single().kind)
        assertTrue(model.downloaded > 0)
        shot("63 background")

        // an object: a box, then a tap to add a part and one to leave a part out
        choose("+ New mask", "Object")
        tap("Download")
        settle()
        assertTrue(model.newObject)
        shot("64 pick")
        photoView.performTouchInput { swipe(on(0.2f, 0.5f), on(0.4f, 0.8f)) }
        settle()
        assertEquals("Object 3", model.edit!!.masks[2].name)
        assertFalse(model.newObject)
        assertEquals(Finger.OBJECT, model.finger)
        photoView.performTouchInput { down(on(0.5f, 0.6f)); up() }
        settle()
        assertEquals(1, model.edit!!.masks[2].smart.single().points.size)
        assertAt(0.5f, 0.6f, model.edit!!.masks[2].smart[0].points[0].first)
        tap("Leave out")
        photoView.performTouchInput { down(on(0.25f, 0.55f)); up() }
        settle()
        assertEquals(listOf(true, false), model.edit!!.masks[2].smart.single().points.map { it.second })
        shot("65 object")
        screen.onNodeWithContentDescription("Undo").performClick()
        settle()
        assertEquals(1, model.edit!!.masks[2].smart.single().points.size)

        // more in the same mask, and taken out again
        choose("+ Add", "Sky")
        assertEquals(listOf("object", "sky"), model.edit!!.masks[2].smart.map { it.kind })
        screen.onNodeWithText("Remove object").performScrollTo().performClick()
        settle()
        assertEquals(listOf("sky"), model.edit!!.masks[2].smart.map { it.kind })

        // the masks stay when the photo is opened again; the models can be removed
        screen.onNodeWithContentDescription("Back to the start").performClick()
        settle()
        tap("About")
        shot("66 about")
        tap("Remove them")
        settle()
        assertEquals(0L, model.downloaded)
        open()
        assertEquals(3, model.edit!!.masks.size)
        assertTrue(model.edit!!.masks.all { m -> m.smart.none { it.missing } })
    }

    /** While `what` is held up these words are on the screen, and gone after it. */
    private fun waits(words: String, picture: String, at: Float = 2f, what: () -> Unit) {
        val engine = (screen.activity.application as TestApp).engine
        val hold = java.util.concurrent.CountDownLatch(1)
        engine.hold = hold
        engine.stopAt = at
        engine.said.clear()
        try {
            what()
            screen.waitUntil(words, 10_000) { screen.onAllNodes(hasText(words)).fetchSemanticsNodes().isNotEmpty() }
            if (at > 0 && at <= 1) {
                screen.waitUntil("the bar is at $at", 30_000) { (model.progress ?: 0f) >= at * 0.9f }
                screen.mainClock.advanceTimeBy(500)
                assertTrue("${model.progress}", model.progress!! < 0.97f)
            }
            draw(picture)
        } finally {
            engine.hold = null
            engine.stopAt = 2f
            hold.countDown()
        }
        settle()
        if (at > 0 && at <= 1) engine.said.let { assertTrue("$it", it.size > 3 && it.first() == 0f && it == it.sorted() && it.last() > 0.75f) }
        screen.waitUntil("$words is gone", 10_000) { screen.onAllNodes(hasText(words)).fetchSemanticsNodes().isEmpty() }
    }

    @Test
    fun messagesWhileItWorks() {
        settle()
        waits("Opening...", "30 opening", 0.5f) { screen.runOnUiThread { model.open(photo) } }
        waits("Updating the photo...", "31 updating") { tap(model.choices!!.looks[1].name) }
        waits("Updating the photo...", "32 crop") { screen.runOnUiThread { model.show(Tab.CROP) } }
        screen.runOnUiThread { model.show(Tab.DETAIL) }
        settle()
        waits("Cleaning...", "33 cleaning", 0.7f) { tap("High quality") }
        waits("Updating the photo...", "34 undo") { screen.onNodeWithContentDescription("Undo").performClick() }
        waits("Saving...", "35 saving", 0.4f) {
            tap("Save")
            screen.onAllNodes(hasText("Save")).onLast().performClick()
        }
    }

    /** What the PC would send for the open photo (the engine writes the same kind of file). */
    private fun editFile(change: (org.json.JSONObject) -> Unit): File {
        val out = File(screen.activity.cacheDir, "from the pc.unveil")
        val engine = (screen.activity.application as TestApp).engine
        engine.call("write_edits", out.path, false)
        val all = java.util.zip.ZipFile(out).use { z -> z.entries().toList().associate { it.name to z.getInputStream(it).readBytes() } }.toMutableMap()
        val j = org.json.JSONObject(String(all.getValue("edits.json")))
        change(j.getJSONArray("edits").getJSONObject(0))
        all["edits.json"] = j.toString().toByteArray()
        java.util.zip.ZipOutputStream(out.outputStream()).use { z -> all.forEach { (n, d) -> z.putNextEntry(java.util.zip.ZipEntry(n)); z.write(d) } }
        return out
    }

    @Test
    fun editFiles() {
        open()
        screen.runOnUiThread { model.slid(model.choices!!.section("Light").sliders[1], 10f); model.show(Tab.MASKS); model.addMask("gradient") }
        settle()
        val file = editFile {
            it.getJSONObject("edit").put("engine", "Darktable")
            it.getJSONObject("edit").getJSONObject("params").put("contrast", 33).put("local", org.json.JSONArray())
                .put("teq", org.json.JSONArray(listOf(1, 0, 0, 0, 0, 0, 0)))
        }
        screen.runOnUiThread { model.openFile(Uri.fromFile(file)) }
        settle()
        assertEquals(33f, model.edit!!.values["contrast"])
        assertTrue(model.edit!!.masks.isEmpty() && model.mask == -1)
        assertTrue(model.letter!!, "Darktable" in model.letter!! && "tone equalizer" in model.letter!!)
        shot("40 edit file")
        tap("OK")
        screen.onNodeWithContentDescription("Undo").performClick()
        settle()
        assertEquals(10f, model.edit!!.values["contrast"])
        assertEquals(1, model.edit!!.masks.size)
        screen.onNodeWithContentDescription("More").performClick()
        shot("41 menu")
        tap("Save edit file for the PC")
        settle()
        assertTrue(model.note!!.text, "Download/Unveil" in model.note!!.text && model.note!!.share != null)
        shot("42 saved")

        // made for another photo: asked first
        val other = editFile {
            it.getJSONObject("photo").put("id", "c".repeat(32)).put("name", "4E2A0001.CR3")
            it.getJSONObject("edit").getJSONObject("params").put("contrast", -20)
        }
        screen.runOnUiThread { model.openFile(Uri.fromFile(other)) }
        settle()
        assertEquals(10f, model.edit!!.values["contrast"])
        shot("43 another photo")
        tap("Use it here")
        settle()
        assertEquals(-20f, model.edit!!.values["contrast"])

        // from the start screen: the photo it belongs to opens with it
        val mine = editFile { it.getJSONObject("edit").getJSONObject("params").put("contrast", 44) }
        screen.runOnUiThread { model.close() }
        settle()
        shot("44 start")
        screen.runOnUiThread { model.openFile(Uri.fromFile(mine)) }
        settle()
        assertEquals(44f, model.edit!!.values["contrast"])
        assertTrue("the edit it had is one step back", model.edit!!.undo)
        screen.runOnUiThread { model.close() }
        settle()
        tap("Save all edits")
        settle()
        assertTrue(model.note!!.text, "Saved Edits" in model.note!!.text)
        // a photo through the same door
        screen.runOnUiThread { model.openFile(photo) }
        settle()
        assertNotNull(model.edit)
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
