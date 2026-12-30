package unveil.app

import ai.onnxruntime.OnnxJavaType
import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.system.Os
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.PyApplication
import unveil.HasModel
import unveil.Model
import unveil.Phone
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

class UnveilApp : PyApplication(), HasModel {
    override val model by lazy { Model(this) { PythonEngine(this) } }

    /** Runs before anything else in the app. ONNX Runtime reports to Microsoft how it is used, unless this
     *  is set when it loads. (Its part that starts with the app is taken out in the manifest.) */
    override fun attachBaseContext(base: Context) {
        Os.setenv("ORT_DISABLE_TELEMETRY", "1", true)
        super.attachBaseContext(base)
    }
}

/** What the engine tells how far it is (report_to in unveil_phone.py). */
@Suppress("unused")                                            // called from Python
class Progress(private val told: (Float) -> Unit, private val stopping: () -> Boolean) {
    fun at(part: Double) = told(part.toFloat())
    fun stop() = stopping()
}

/** Runs the AI models of the smart masks, for run_models_with in unveil_phone.py. */
@Suppress("unused")
class Models {
    fun load(path: String) = Loaded(OrtEnvironment.getEnvironment().apply { setTelemetry(false) }.createSession(path,
        OrtSession.SessionOptions().apply { setIntraOpNumThreads(4) }))
}

/** One model. Feed it each input, run it, then fetch the answers. Arrays go as bytes, with their type as NumPy
 *  calls it and their shape as text. */
@Suppress("unused")
class Loaded(private val session: OrtSession) {
    private class Answer(val type: String, val shape: String, val data: ByteArray)

    private val inputs = HashMap<String, OnnxTensor>()
    private var answers = listOf<Answer>()

    fun feed(name: String, type: String, shape: String, data: ByteArray) {
        val bytes = ByteBuffer.allocateDirect(data.size).order(ByteOrder.nativeOrder()).put(data)
        bytes.rewind()
        inputs[name] = OnnxTensor.createTensor(OrtEnvironment.getEnvironment(), bytes, shape.split(",").map { it.toLong() }.toLongArray(),
            TYPES.getValue(type))
    }

    fun run(): Int {
        try {
            session.run(inputs).use { all ->
                answers = all.map { (_, value) ->
                    val tensor = value as OnnxTensor
                    val data = tensor.byteBuffer
                    Answer(TYPES.entries.first { it.value == tensor.info.type }.key, tensor.info.shape.joinToString(","),
                        ByteArray(data.remaining()).also { data.get(it) })
                }
            }
        } finally {
            inputs.values.forEach { it.close() }
            inputs.clear()
        }
        return answers.size
    }

    fun type(i: Int) = answers[i].type
    fun shape(i: Int) = answers[i].shape
    fun data(i: Int) = answers[i].data

    /** Python lets go of it when the engine unloads it. */
    protected fun finalize() = session.close()

    private companion object {
        val TYPES = mapOf("float32" to OnnxJavaType.FLOAT, "float16" to OnnxJavaType.FLOAT16, "int64" to OnnxJavaType.INT64,
            "int32" to OnnxJavaType.INT32, "uint8" to OnnxJavaType.UINT8, "bool" to OnnxJavaType.BOOL)
    }
}

/** The engine (python/unveil_phone.py), run by the Python inside the app. */
class PythonEngine(context: Context) : Phone {
    private val module = Python.getInstance().getModule("unveil_phone")
    private val phone: PyObject
    override var onProgress: (Float) -> Unit = {}
    @Volatile override var stopping = false

    init {
        // the files the engine reads itself come out of the app once after each update
        val folder = File(context.noBackupFilesDir, "shipped").apply { mkdirs() }
        val updated = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
        for (name in listOf("hotpixels_D90.npz", "face_detection_yunet_2023mar.onnx", "sky_yolo26s_ade20k_fp16.onnx",
            "sky_night_yolo26s_fp16.onnx", "sam2.1_tiny_no_memory.npy")) {
            val file = File(folder, name)
            if (file.lastModified() > updated) continue
            val part = File(folder, "part")
            context.assets.open(name).use { from -> part.outputStream().use { from.copyTo(it) } }
            part.renameTo(file)
            File(context.filesDir, name).delete()              // where 1.30 had it
        }
        val map = File(folder, "hotpixels_D90.npz")
        module.callAttr("models_in", folder.path)
        module.callAttr("run_models_with", Models())
        phone = module.callAttr("Phone", context.filesDir.path, map.path)
        phone.callAttr("report_to", Progress({ onProgress(it) }, { stopping }))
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
