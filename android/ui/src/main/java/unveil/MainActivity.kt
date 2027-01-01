package unveil

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput

/** The application: holds the one Model, which outlives the window. */
interface HasModel {
    val model: Model
}

class MainActivity : ComponentActivity() {
    val model get() = (application as HasModel).model

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val dark = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        enableEdgeToEdge(dark, dark)
        setContent { App(model) }
        if (state == null) take(intent)
        else if (model.uri == null && model.busy == "Starting")      // Android closed the app meanwhile: open its photo again
            state.getString("photo")?.let { model.open(Uri.parse(it)) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        take(intent)
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        model.uri?.let { out.putString("photo", it.toString()) }
    }

    /** A photo or an edit file from another app: "Open with" or "Share". */
    private fun take(intent: Intent?) {
        val uri = when (intent?.action) {
            Intent.ACTION_VIEW, Intent.ACTION_EDIT -> intent.data
            Intent.ACTION_SEND -> @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_STREAM)
            else -> null
        }
        uri?.let(model::openFile)
    }
}

/** Nothing under this can be touched. */
fun Modifier.noTouch() = pointerInput(Unit) {
    awaitPointerEventScope { while (true) awaitPointerEvent().changes.forEach { it.consume() } }
}
