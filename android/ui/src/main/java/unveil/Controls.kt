package unveil

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

/** A slider with its name and value. Tap the value to type one or to put it back. */
@Composable
fun SliderRow(model: Model, slider: unveil.Slider) =
    SliderRow(slider, model.value(slider), { model.slide(slider, it) }) { model.slid(slider, it ?: model.value(slider)) }

/** move: while a finger drags it. done: it is let go (null), or this value was typed. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SliderRow(slider: unveil.Slider, value: Float, move: (Float) -> Unit, done: (Float?) -> Unit) {
    var typing by rememberSaveable(slider.key) { mutableStateOf(false) }
    val moved = slider.round(value) != slider.round(slider.default)
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(slider.name, Modifier.weight(1f), color = Skin.soft, style = MaterialTheme.typography.bodyMedium)
            Text(slider.text(value), Modifier.clickable(role = Role.Button) { typing = true }.padding(horizontal = 8.dp, vertical = 6.dp),
                color = if (moved) Skin.gold else Skin.muted, style = MaterialTheme.typography.bodyMedium)
        }
        val touch = remember { MutableInteractionSource() }
        Slider(value.coerceIn(slider.lo, slider.hi), { move(it) }, onValueChangeFinished = { done(null) },
            valueRange = slider.lo..slider.hi, interactionSource = touch,
            modifier = Modifier.fillMaxWidth().heightIn(max = 36.dp).semantics { contentDescription = slider.name },
            thumb = { Box(Modifier.size(22.dp).background(Skin.accent, CircleShape)) },
            track = {
                SliderDefaults.Track(it, Modifier.heightIn(max = 4.dp), thumbTrackGapSize = 0.dp, drawStopIndicator = null,
                    colors = SliderDefaults.colors(activeTrackColor = if (slider.lo < 0) Skin.track else Skin.accent,
                        inactiveTrackColor = Skin.track))
            })
    }
    if (typing) TypeValue(slider, value, { typing = false }) { typing = false; done(it) }
}

@Composable
private fun TypeValue(slider: unveil.Slider, now: Float, close: () -> Unit, use: (Float) -> Unit) {
    var text by rememberSaveable { mutableStateOf(slider.text(now).trimEnd { !it.isDigit() }.removePrefix("+")) }
    val value = text.replace(',', '.').replace('\u2212', '-').toFloatOrNull()
    AlertDialog(close, title = { Text(slider.name) },
        text = {
            OutlinedTextField(text, { text = it }, singleLine = true, isError = value == null,
                supportingText = { Text("From ${slider.text(slider.lo)} to ${slider.text(slider.hi)}") },
                keyboardOptions = KeyboardOptions(keyboardType = if (slider.lo < 0) KeyboardType.Text else KeyboardType.Decimal))
        },
        confirmButton = { TextButton({ value?.let(use) }, enabled = value != null) { Text("Set") } },
        dismissButton = { TextButton({ use(slider.default) }) { Text("Put back") } })
}

@Composable
fun SwitchRow(name: String, on: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled, role = Role.Switch) { change(!on) }.padding(horizontal = 16.dp, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(name, Modifier.weight(1f), color = Skin.soft, style = MaterialTheme.typography.bodyMedium)
        Switch(on, change, enabled = enabled)
    }
}

/** A row that says what is chosen, and opens the list to choose from. */
@Composable
fun ChoiceRow(title: String, now: String, from: List<String>, choose: (Int) -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    Surface({ open = true }, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), shape = RoundedCornerShape(8.dp),
        color = Skin.field) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 11.dp)) {
            Text(title, color = Skin.muted, style = MaterialTheme.typography.bodyMedium)
            Text(now, Modifier.weight(1f).padding(start = 12.dp), textAlign = androidx.compose.ui.text.style.TextAlign.End,
                maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
        }
    }
    if (open) ChooseDialog(title, now, from, { open = false }) { open = false; choose(it) }
}

@Composable
private fun ChooseDialog(title: String, now: String, from: List<String>, close: () -> Unit, choose: (Int) -> Unit) {
    val at = rememberLazyListState(maxOf(0, from.indexOf(now) - 2))
    AlertDialog(close, title = { Text(title) }, text = {
        LazyColumn(state = at) {
            itemsIndexed(from) { i, name ->
                Text(name, Modifier.fillMaxWidth().clickable(role = Role.RadioButton) { choose(i) }.padding(vertical = 13.dp),
                    color = if (name == now) Skin.gold else Skin.text)
            }
        }
    }, confirmButton = { TextButton(close) { Text("Cancel") } })
}

@Composable
fun Chip(name: String, on: Boolean, enabled: Boolean = true, click: () -> Unit) =
    FilterChip(on, click, { Text(name) }, enabled = enabled,
        colors = FilterChipDefaults.filterChipColors(labelColor = Skin.soft, selectedContainerColor = Skin.accent,
            selectedLabelColor = Skin.background))

@Composable
fun Hint(text: String) = Text(text, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp), color = Skin.muted,
    style = MaterialTheme.typography.bodySmall)
