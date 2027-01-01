package unveil

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.MediaStore
import android.provider.OpenableColumns
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** A photo that was open before. */
data class Recent(val id: String, val name: String, val uri: String)

/** Photos in and out of the app: copies to work on, the list of recent ones, and saving. */
class Photos(private val context: Context) {
    private val list = File(context.filesDir, "recent.json")
    private val small = File(context.filesDir, "recent").apply { mkdirs() }

    // ---- in
    fun nameOf(uri: Uri): String {
        if (uri.scheme == "content") context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst() && !it.isNull(0)) return it.getString(0)
        }
        return uri.lastPathSegment ?: "photo"
    }

    /** Copy the photo into the app: the engine reads files. Only the open photo's copy is kept. */
    /** progress: 0 to 1, when Android knows how big the photo is. */
    fun copy(uri: Uri, name: String, progress: (Float) -> Unit): File {
        val folder = File(context.cacheDir, "photo").apply { deleteRecursively(); mkdirs() }
        val file = File(folder, name.replace(Regex("[^A-Za-z0-9._-]"), "_"))
        (context.contentResolver.openInputStream(uri) ?: error("The photo can't be read")).use { from ->
            val size = runCatching { context.contentResolver.openAssetFileDescriptor(uri, "r")?.use { it.length } }.getOrNull() ?: 0
            file.outputStream().use { to ->
                val part = ByteArray(1 shl 20)
                var done = 0L
                while (true) {
                    val n = from.read(part)
                    if (n < 0) break
                    to.write(part, 0, n)
                    done += n
                    if (size > 0) progress((done.toFloat() / size).coerceAtMost(1f))
                }
            }
        }
        return file
    }

    /** Whether this is a file with edits (a zip file) and not a photo. */
    fun holdsEdits(uri: Uri): Boolean = (context.contentResolver.openInputStream(uri) ?: error("The file can't be read")).use {
        it.read() == 'P'.code && it.read() == 'K'.code && it.read() == 3 && it.read() == 4
    }

    /** Copy a file with edits into the app; the open photo's copy stays. */
    fun copyEdits(uri: Uri): File = File(context.cacheDir, "taken.unveil").also { file ->
        (context.contentResolver.openInputStream(uri) ?: error("The file can't be read")).use { from -> file.outputStream().use { from.copyTo(it) } }
    }

    /** Ask Android to let the app open this photo again later; false when it isn't that kind of link. */
    fun keepAccess(uri: Uri): Boolean = uri.scheme == "file" || runCatching {
        context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }.isSuccess

    // ---- recent
    fun recent(): List<Recent> = runCatching {
        JSONArray(list.readText()).objects { Recent(it.getString("id"), it.getString("name"), it.getString("uri")) }
    }.getOrDefault(emptyList())

    fun picture(id: String) = File(small, "$id.jpg")

    fun remember(photo: Recent, picture: ByteArray) {
        val all = listOf(photo) + recent().filter { it.id != photo.id }
        picture(photo.id).writeBytes(picture)
        write(all.take(MOST))
        all.drop(MOST).forEach { picture(it.id).delete(); letGo(it) }
    }

    /** Take a photo off the list. The photo itself and its edit stay. */
    fun forget(photo: Recent) {
        write(recent().filter { it.id != photo.id })
        picture(photo.id).delete()
        letGo(photo)
    }

    private fun letGo(photo: Recent) {
        runCatching { context.contentResolver.releasePersistableUriPermission(Uri.parse(photo.uri), Intent.FLAG_GRANT_READ_URI_PERMISSION) }
    }

    private fun write(all: List<Recent>) {
        val new = File(context.filesDir, "recent.new")
        new.writeText(JSONArray(all.map { JSONObject(mapOf("id" to it.id, "name" to it.name, "uri" to it.uri)) }).toString())
        new.renameTo(list)
    }

    // ---- out
    /** Put a finished JPEG in Pictures/Unveil, where the gallery finds it. */
    fun publish(jpeg: File, name: String) =
        publish(jpeg, name, "image/jpeg", "Pictures/Unveil", MediaStore.Images.Media.EXTERNAL_CONTENT_URI)

    /** Put a file with edits in Download/Unveil, where a PC finds it over a cable. */
    fun publishEdits(file: File, name: String) =
        publish(file, name, EDITS, "Download/Unveil", MediaStore.Downloads.EXTERNAL_CONTENT_URI)

    private fun publish(file: File, name: String, type: String, folder: String, collection: Uri): Uri {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, type)
            put(MediaStore.MediaColumns.RELATIVE_PATH, folder)
            put(MediaStore.MediaColumns.IS_PENDING, 1)               // other apps see it once it is complete
        }
        val to = resolver.insert(collection, values) ?: error("Android has no place for the file")
        try {
            (resolver.openOutputStream(to) ?: error("The file can't be written")).use { out -> file.inputStream().use { it.copyTo(out) } }
        } catch (e: Throwable) {
            resolver.delete(to, null, null)
            throw e
        }
        resolver.update(to, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        return to
    }

    companion object {
        private const val MOST = 60
        const val EDITS = "application/octet-stream"
    }
}
