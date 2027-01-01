package unveil

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

/** What the chosen tab shows. */
@Composable
fun Panel(model: Model, modifier: Modifier) {
    val choices = model.choices ?: return
    val edit = model.edit ?: return
    when (model.tab) {
        Tab.LOOKS -> LooksPanel(model, choices, edit, modifier)
        else -> androidx.compose.runtime.key(model.tab) {
            Column(modifier.verticalScroll(rememberScrollState()).padding(top = 8.dp, bottom = 16.dp)) {
                when (model.tab) {
                    Tab.CROP -> Crop(model, choices, edit)
                    Tab.BALANCE -> Balance(model, choices, edit)
                    Tab.SWAP -> Swap(model, choices, edit)
                    Tab.LIGHT -> Light(model, choices, edit)
                    Tab.CURVES -> Curves(model, choices, edit)
                    Tab.COLOUR -> Colour(model, choices, edit)
                    Tab.EFFECTS -> Effects(model, choices)
                    Tab.DETAIL -> Detail(model, choices, edit)
                    Tab.RETOUCH -> Retouch(model, choices, edit)
                    else -> Masks(model, choices, edit)
                }
            }
        }
    }
}

@Composable
private fun LooksPanel(model: Model, choices: Choices, edit: Edit, modifier: Modifier) {
    val looks = choices.looksFor(edit.filter)
    val at = rememberLazyListState()
    LaunchedEffect(edit.id, edit.filter) { at.scrollToItem(maxOf(0, looks.indexOfFirst { it.name == edit.look } - 1)) }
    Column(modifier.verticalScroll(rememberScrollState()).padding(top = 8.dp, bottom = 12.dp)) {
        ChoiceRow("Lens filter", choices.filters.first { it.first == edit.filter }.second, choices.filters.map { it.second }) {
            model.useFilter(choices.filters[it].first)
        }
        LazyRow(state = at, contentPadding = PaddingValues(horizontal = 12.dp), modifier = Modifier.padding(vertical = 6.dp)) {
            items(looks, key = { it.name }) { look -> LookCard(model, look, look.name == edit.look) }
        }
        val about = looks.firstOrNull { it.name == edit.look }?.about.orEmpty()
        if (edit.look != looks[0].name) SliderRow(model, choices.amount)
        if (about.isNotEmpty()) Hint(about)
    }
}

@Composable
private fun LookCard(model: Model, look: Look, chosen: Boolean) {
    val shape = RoundedCornerShape(8.dp)
    Column(Modifier.width(112.dp).padding(4.dp).clip(shape).clickable(role = Role.RadioButton) { model.useLook(look.name) }) {
        Box(Modifier.fillMaxWidth().height(76.dp).clip(shape).background(Skin.field)
            .border(if (chosen) 2.5.dp else 0.dp, if (chosen) Skin.accent else Skin.field, shape)) {
            model.lookPictures[look.name]?.let {
                Image(it.asImageBitmap(), null, Modifier.fillMaxSize().padding(if (chosen) 2.dp else 0.dp).clip(shape),
                    contentScale = ContentScale.Crop)
            }
        }
        Text(look.name, Modifier.padding(horizontal = 2.dp, vertical = 4.dp), color = if (chosen) Skin.gold else Skin.soft, maxLines = 3,
            minLines = 3, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelSmall)
    }
}

@Composable
private fun Balance(model: Model, choices: Choices, edit: Edit) {
    if (edit.raw) ChoiceRow("RAW starts from", edit.whiteBalance, choices.whiteBalances) { model.useWhiteBalance(choices.whiteBalances[it]) }
    OutlinedButton({ model.picking = !model.picking }, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp)) {
        androidx.compose.material3.Icon(Icons.picker, null, Modifier.padding(end = 8.dp))
        Text(if (model.picking) "Now tap the photo, or here to stop" else "Pick neutral")
    }
    Hint("Tap something that should be grey. For infrared, sunlit foliage works well.")
    choices.section("White balance").sliders.forEach { SliderRow(model, it) }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Swap(model: Model, choices: Choices, edit: Edit) {
    val mono = edit.switches["mono"] == true
    FlowRow(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        choices.swaps.forEach { name ->
            Chip(name.replace("<>", "\u2194").replace(">", "\u203A"), !mono && edit.swap == name) { model.swap(name) }
        }
    }
    if (edit.swap.isEmpty() && !mono) Hint("The look has a mix of its own.")
    else if (edit.swap == choices.swaps.last() && edit.look != choices.looks[0].name) Hint("The look may swap channels itself. This comes on top.")
    SliderRow(model, choices.swapAmount)
    val (key, name) = choices.switches.first { it.first == "mono" }
    SwitchRow(name, mono) { model.switch(key, it) }
}

@Composable
private fun Light(model: Model, choices: Choices, edit: Edit) {
    choices.section("Light").sliders.forEach { SliderRow(model, it) }
    choices.switches.filter { it.first != "mono" }.forEach { (key, name) ->
        SwitchRow(name, edit.switches[key] == true) { model.switch(key, it) }
    }
}

@Composable
private fun Colour(model: Model, choices: Choices, edit: Edit) {
    choices.section("Colour").sliders.forEach { SliderRow(model, it) }
    Title("Foliage only")
    choices.section("Foliage").sliders.forEach { SliderRow(model, it) }
    Title("One colour range")
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        choices.ranges.forEach { r ->
            val used = r.sliders.any { model.value(it) != 0f }
            Chip(if (used) "${r.name} \u2022" else r.name, model.range == r.name) { model.range = r.name }
        }
    }
    choices.ranges.first { it.name == model.range }.sliders.forEach { SliderRow(model, it) }
    Title("Colour grading")
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        choices.zones.forEach { z ->
            val used = z.sliders.drop(1).any { model.value(it) != 0f }        // a hue without strength does nothing
            Chip(if (used) "${z.name} \u2022" else z.name, model.zone == z.name) { model.zone = z.name }
        }
    }
    (choices.zones.first { it.name == model.zone }.sliders + choices.section("Grading").sliders).forEach { SliderRow(model, it) }
}

@Composable
private fun Title(text: String) =
    Text(text, Modifier.padding(start = 16.dp, top = 14.dp, bottom = 4.dp), style = MaterialTheme.typography.titleSmall)

@Composable
private fun Effects(model: Model, choices: Choices) {
    listOf("Glow", "Grain", "Vignette", "Toning").forEach { name ->
        Title(name)
        if (name == "Grain") Hint("Zoom in to judge grain: on the whole photo it looks finer than it is.")
        choices.section(name).sliders.forEach { SliderRow(model, it) }
    }
}

@Composable
private fun Detail(model: Model, choices: Choices, edit: Edit) {
    if (edit.raw) Title("Cleaning")
    Clean(model, choices, edit)
    Title("Detail")
    choices.section("Detail").sliders.forEach { SliderRow(model, it) }
    Title("Noise and edges")
    choices.section("Noise").sliders.forEach { SliderRow(model, it) }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Retouch(model: Model, choices: Choices, edit: Edit) {
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        (choices.spotKinds + ("fill" to "Fill area")).forEach { (tag, name) -> Chip(name, model.spotKind == tag) { model.useSpot(tag) } }
    }
    Hint(when (model.spotKind) {
        "heal" -> "Tap each spot. It is healed with texture from the dashed circle; drag either circle to move it."
        "clone" -> "Tap each spot. It is covered with an exact copy of the dashed circle; drag either circle to move it."
        "dust" -> "Tap a shadow of dust on the sensor. Only the darkening goes, the detail under it stays."
        "eye" -> "Tap a red or glowing pupil."
        else -> "Paint over what should go."
    } + " Two fingers zoom.")
    val spot = edit.spots.getOrNull(model.spot)
    if (model.spotKind == "fill") ToolSlider(model, choices, "fill")
    else ToolSlider(model, choices, "spot") { if (spot != null && spot.kind != "fill") model.sizeSpot(model.spot) }
    FlowRow(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ model.removeSpot(model.spot) }, enabled = spot != null) { Text("Remove circle") }
        if (spot?.kind == "fill") OutlinedButton({ model.fillAgain(model.spot) }) { Text("Fill another way") }
        OutlinedButton({ model.findBlemishes() }) { Text("Find blemishes on faces") }
        if (edit.spots.size > 1) OutlinedButton({ model.removeSpot(-1) }) { Text("Remove all ${edit.spots.size}") }
    }
}

/** A slider of the app's own (Choices.tools). */
@Composable
private fun ToolSlider(model: Model, choices: Choices, key: String, done: () -> Unit = {}) =
    SliderRow(choices.tools.getValue(key), model.tool(key), { model.setTool(key, it) }) { typed -> typed?.let { model.setTool(key, it) }; done() }

private val NEW_MASKS = listOf("brush" to "Brush", "gradient" to "Gradient", "ellipse" to "Ellipse", "range" to "Brightness or colour")

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Masks(model: Model, choices: Choices, edit: Edit) {
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        AddMenu("New mask", choices.smart + NEW_MASKS) { if (choices.smart.any { s -> s.first == it }) model.smart(it, true) else model.addMask(it) }
        edit.masks.forEachIndexed { i, m -> Chip(if (m.on) m.name else "${m.name} (off)", i == model.mask && !model.newObject) { model.chooseMask(i) } }
    }
    val mask = edit.masks.getOrNull(model.mask)
    if (model.finger == Finger.OBJECT) {
        if (model.newObject) {
            Hint("Drag a box around the object, or tap it. Two fingers zoom.")
            OutlinedButton({ model.chooseMask(model.mask) }, Modifier.padding(horizontal = 16.dp)) { Text("Cancel") }
            return
        }
        Hint("Tap a part that is missing, or choose Leave out and tap what isn't part of it. A new box starts over.")
        Row(Modifier.padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
            Chip("Part of it", !model.leaveOut) { model.leaveOut = false }
            Chip("Leave out", model.leaveOut) { model.leaveOut = true }
        }
    }
    if (mask == null) {
        Hint("A mask changes only part of the photo: the sky, the subject, an object, what you paint, a gradient, an ellipse, or a range of brightness or colour.")
        return
    }
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
        Finger.entries.forEach { f ->
            val fits = when (f) {
                Finger.MOVE -> mask.shapes.isNotEmpty()
                Finger.OBJECT -> mask.smart.any { it.kind == "object" }
                else -> true
            }
            if (fits) Chip(f.label, model.finger == f) { model.finger = f }
        }
        AddMenu("Add", choices.smart + NEW_MASKS.subList(1, 3)) { if (choices.smart.any { s -> s.first == it }) model.smart(it, false) else model.addShape(it) }
    }
    if (mask.smart.any { it.missing }) Hint("Part of this mask is lost: remove it, and find it again.")
    if (model.finger == Finger.PAINT || model.finger == Finger.ERASE) listOf("brush", "soft", "flow").forEach { ToolSlider(model, choices, it) }
    SwitchRow("Show the mask in red", model.showMask) { model.showMask(it) }
    choices.maskSliders.forEach { MaskSlider(model, it) }
    Title("The mask")
    choices.maskOwn.forEach { MaskSlider(model, it) }
    ChoiceRow("Only where", choices.channels.first { it.first == mask.channel }.second, choices.channels.map { it.second }) {
        model.maskChannel(choices.channels[it].first)
    }
    if (mask.channel != "none") choices.maskRange.forEach { MaskSlider(model, it) }
    SwitchRow("Everywhere else instead", mask.invert) { model.switchMask("invert", it) }
    SwitchRow("Use this mask", mask.on) { model.switchMask("on", it) }
    FlowRow(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ model.removeMask() }) { Text("Remove mask") }
        if (mask.shapes.any { it.at == model.shape }) OutlinedButton({ model.removeShape() }) { Text("Remove shape") }
        if (mask.smart.size + mask.shapes.size + mask.strokes > 1) mask.smart.forEach { s ->
            OutlinedButton({ model.removeShape(s.at) }) { Text("Remove ${(choices.smart.find { it.first == s.kind }?.second ?: "found part").lowercase()}") }
        }
    }
}

@Composable
private fun MaskSlider(model: Model, slider: Slider) =
    SliderRow(slider, model.maskValue(slider), { model.slideMask(slider, it) }) { model.slidMask(slider, it ?: model.maskValue(slider)) }

@Composable
private fun AddMenu(name: String, what: List<Pair<String, String>>, add: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        AssistChip({ open = true }, { Text("+ $name") })
        DropdownMenu(open, { open = false }) {
            what.forEach { (tag, label) -> DropdownMenuItem({ Text(label) }, { open = false; add(tag) }) }
        }
    }
}

@Composable
private fun Clean(model: Model, choices: Choices, edit: Edit) {
    if (edit.raw) {
        Row(Modifier.padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
            choices.cleaning.forEach { Chip(it, edit.cleaning == it) { if (edit.cleaning != it) model.clean(it) } }
        }
        Hint(when (edit.cleaning) {
            "Off" -> "The photo as the sensor recorded it, with its hot pixels and noise."
            "Standard" -> "Repairs hot pixels and takes away most of the noise."
            else -> "Repairs hot pixels, and keeps more fine detail while it takes away noise. Takes longer."
        })
        Hint("Zoom in to see the difference.")
    } else Hint("Cleaning works on RAW photos. This one was developed before.")
}

/** The photos that were open before. */
@Composable
fun RecentPhotos(model: Model, open: (Recent) -> Unit, menu: (Recent) -> Unit) {
    LazyVerticalGrid(GridCells.Adaptive(110.dp), contentPadding = PaddingValues(12.dp), modifier = Modifier.fillMaxSize()) {
        items(model.recent, key = { it.id }) { RecentCard(model, it, open, menu) }
    }
}

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
private fun RecentCard(model: Model, photo: Recent, open: (Recent) -> Unit, menu: (Recent) -> Unit) {
    val shape = RoundedCornerShape(8.dp)
    val file = model.recentPicture(photo)
    val picture = androidx.compose.runtime.remember(photo, file.lastModified()) { android.graphics.BitmapFactory.decodeFile(file.path) }
    Column(Modifier.padding(4.dp).clip(shape).heldOrTapped({ open(photo) }, { menu(photo) })) {
        Box(Modifier.fillMaxWidth().aspectRatio(1f).clip(shape).background(Skin.field)) {
            if (picture != null) Image(picture.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        }
        Text(photo.name, Modifier.padding(4.dp), maxLines = 1, overflow = TextOverflow.Ellipsis, color = Skin.soft,
            style = MaterialTheme.typography.labelMedium)
    }
}

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
private fun Modifier.heldOrTapped(click: () -> Unit, hold: () -> Unit) =
    this.then(Modifier.combinedClickable(onLongClickLabel = "Take off this list", onLongClick = hold, onClick = click))
