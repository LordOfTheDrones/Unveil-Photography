package unveil.app

import android.content.Context
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.PyApplication
import unveil.HasModel
import unveil.Model
import unveil.Phone
import java.io.File

class UnveilApp : PyApplication(), HasModel {
    override val model by lazy { Model(this) { PythonEngine(this) } }
}

/** What the engine tells how far it is (report_to in unveil_phone.py). */
class Progress(private val told: (Float) -> Unit) {
    @Suppress("unused")                                        // called from Python
    fun at(part: Double) = told(part.toFloat())
}

/** The engine (python/unveil_phone.py), run by the Python inside the app. */
class PythonEngine(context: Context) : Phone {
    private val module = Python.getInstance().getModule("unveil_phone")
    private val phone: PyObject
    override var onProgress: (Float) -> Unit = {}

    init {
        fun unpacked(name: String) = File(context.filesDir, name).also { file ->
            context.assets.open(name).use { from -> file.outputStream().use { from.copyTo(it) } }
        }
        val map = unpacked("hotpixels_D90.npz")
        unpacked("face_detection_yunet_2023mar.onnx")          // Find blemishes looks for it in this folder
        phone = module.callAttr("Phone", context.filesDir.path, map.path)
        phone.callAttr("report_to", Progress { onProgress(it) })
    }

    override fun choices() = module.callAttr("choices").toString()

    override fun call(method: String, vararg args: Any): Any = value(phone.callAttr(method, *args))

    private fun value(v: PyObject?): Any = when (v?.type()?.toString()) {
        null -> Unit
        "<class 'bytes'>" -> v.toJava(ByteArray::class.java)
        "<class 'tuple'>" -> v.asList().map { value(it) }
        else -> v.toString()
    }
}
