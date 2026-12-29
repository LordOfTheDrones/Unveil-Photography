package unveil

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp

/** The colours of the PC program's own skin (unveil/skins.py). */
object Skin {
    val background = Color(0xFF17181A)
    val panel = Color(0xFF25262A)
    val field = Color(0xFF323339)
    val text = Color(0xFFE8E8EA)
    val soft = Color(0xFFC3C5CA)
    val muted = Color(0xFFB4B6BC)
    val off = Color(0xFF6D6F77)
    val track = Color(0xFF4A4C52)
    val accent = Color(0xFFD4AC35)
    val gold = Color(0xFFE0BB45)
}

private val colours = darkColorScheme(
    primary = Skin.accent, onPrimary = Skin.background, primaryContainer = Skin.accent, onPrimaryContainer = Skin.background,
    secondary = Skin.gold, onSecondary = Skin.background, secondaryContainer = Skin.accent, onSecondaryContainer = Skin.background,
    tertiary = Skin.gold, background = Skin.background, onBackground = Skin.text, surface = Skin.background, onSurface = Skin.text,
    surfaceVariant = Skin.field, onSurfaceVariant = Skin.muted, outline = Skin.off, outlineVariant = Skin.track,
    surfaceContainerLowest = Skin.background, surfaceContainerLow = Skin.panel, surfaceContainer = Skin.panel,
    surfaceContainerHigh = Skin.panel, surfaceContainerHighest = Skin.field, inverseSurface = Skin.field,
    inverseOnSurface = Skin.text, inversePrimary = Skin.gold,
)

@Composable
fun UnveilTheme(content: @Composable () -> Unit) = MaterialTheme(colorScheme = colours, content = content)

/** Line drawings, 24 x 24. */
object Icons {
    val back = icon("M15 5 L8 12 L15 19")
    val undo = icon("M8 5 L4 9 L8 13 M4 9 H14 A5 5 0 0 1 14 19 H9")
    val redo = icon("M16 5 L20 9 L16 13 M20 9 H10 A5 5 0 0 0 10 19 H15")
    val more = icon("M12 5.5 V5.6 M12 12 V12.1 M12 18.5 V18.6", 2.8f)
    val reset = icon("M5 12 A7 7 0 1 0 7.5 6.6 M5 4 V8 H9")
    val picker = icon("M4 20 L5 16 L13 8 L16 11 L8 19 Z M12 7 L17 12 M14.5 9.5 L17 7 A1.8 1.8 0 0 1 19.5 4.5")

    private fun icon(path: String, wide: Float = 2f) = ImageVector.Builder(defaultWidth = 24.dp, defaultHeight = 24.dp,
        viewportWidth = 24f, viewportHeight = 24f).addPath(PathParser().parsePathString(path).toNodes(),
        stroke = SolidColor(Color.White), strokeLineWidth = wide, strokeLineCap = StrokeCap.Round,
        strokeLineJoin = StrokeJoin.Round).build()
}
