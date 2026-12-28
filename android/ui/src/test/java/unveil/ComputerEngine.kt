package unveil

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Base64

/** The real engine, in Python on this computer (android/tests/engine.py). */
class ComputerEngine(folder: File) : Phone {
    private val android = System.getProperty("unveil.android")!!
    private val process = ProcessBuilder(System.getenv("UNVEIL_PYTHON"), "$android/tests/engine.py", folder.path)
        .redirectError(ProcessBuilder.Redirect.INHERIT).start()
    private val to = process.outputStream.bufferedWriter()
    private val from = process.inputStream.bufferedReader()

    /** Wait for this before every call, as if the work took long (for the test of the messages). */
    @Volatile
    var hold: java.util.concurrent.CountDownLatch? = null
        set(latch) {
            if (latch != null) waiting.createNewFile() else waiting.delete()
            field = latch
        }
    private val waiting = File(folder, "hold")               // a download waits while this is there

    override var onProgress: (Float) -> Unit = {}
    private val stop = File(folder, "stop")
    override var stopping
        get() = stop.exists()
        set(on) { if (on) stop.createNewFile() else stop.delete() }

    /** The next job stops here (0 to 1) until `hold` is let go; and all that was said of how far it was. */
    @Volatile
    var stopAt = 2f
    val said = java.util.Collections.synchronizedList(mutableListOf<Float>())

    override fun choices() = call("choices") as String

    override fun call(method: String, vararg args: Any): Any {
        if (stopAt > 1) hold?.await()
        to.write(JSONObject().put("method", method).put("args", JSONArray(args.toList())).toString() + "\n")
        to.flush()
        var a = answer()
        while (a.has("progress")) {
            val at = a.getDouble("progress").toFloat()
            said.add(at)
            onProgress(at)
            if (at >= stopAt) hold?.await()
            a = answer()
        }
        if (a.has("error")) throw RuntimeException(a.getString("error"))
        return if (a.isNull("answer")) Unit else value(a.get("answer"))
    }

    private fun answer() = JSONObject(from.readLine() ?: error("the engine stopped"))

    private fun value(v: Any): Any = when (v) {
        is JSONObject -> Base64.getDecoder().decode(v.getString("jpeg"))
        is JSONArray -> List(v.length()) { value(v.get(it)) }
        else -> v
    }

    fun close() = process.destroy()
}
