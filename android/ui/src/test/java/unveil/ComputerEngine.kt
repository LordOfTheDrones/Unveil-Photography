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

    override fun choices() = call("choices") as String

    override fun call(method: String, vararg args: Any): Any {
        hold?.await()
        to.write(JSONObject().put("method", method).put("args", JSONArray(args.toList())).toString() + "\n")
        to.flush()
        val a = JSONObject(from.readLine() ?: error("the engine stopped"))
        if (a.has("error")) throw RuntimeException(a.getString("error"))
        return if (a.isNull("answer")) Unit else value(a.get("answer"))
    }

    private fun value(v: Any): Any = when (v) {
        is JSONObject -> Base64.getDecoder().decode(v.getString("jpeg"))
        is JSONArray -> List(v.length()) { value(v.get(it)) }
        else -> v
    }

    fun close() = process.destroy()
}
