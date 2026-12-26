package trial

import android.content.Context
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** What a job took: seconds, and the most memory the app held (MB). */
class Took(json: String) {
    val all = JSONObject(json)
    val seconds = all.getDouble("seconds")
    val memory = all.getInt("memory")
}

/** Unveil's engine (python/unveil_phone.py). Every call is slow: never on the main thread. */
class Engine(context: Context) {
    private val phone = Python.getInstance().getModule("unveil_phone")
    private val hotPixels = File(context.filesDir, "hotpixels_D90.npz").also { f ->
        if (!f.exists()) context.assets.open(f.name).use { from -> f.outputStream().use { from.copyTo(it) } }
    }
    val looks = names("looks")
    val whiteBalances = names("white_balances")

    private fun names(what: String): List<String> {
        val a = JSONArray(phone.callAttr(what).toString())
        return List(a.length()) { a.getString(it) }
    }

    fun open(photo: File, clean: Boolean, whiteBalance: String) =
        Took(phone.callAttr("open_photo", photo.path, clean, whiteBalance, hotPixels.path).toString())

    fun preview(look: String, exposure: Double, swap: Boolean): Pair<ByteArray, Took> {
        val both = phone.callAttr("preview", look, exposure, swap).asList()
        return both[0].toJava(ByteArray::class.java) to Took(both[1].toString())
    }

    fun save(to: File, look: String, exposure: Double, swap: Boolean) =
        Took(phone.callAttr("save", to.path, look, exposure, swap).toString())
}
