package unveil

import kotlin.concurrent.thread

/** Runs the engine's work on one background thread, the most urgent first: what must happen, in order;
 *  then only the newest of each kind of picture. */
class Worker(private val updating: (Boolean) -> Unit = {}) {
    /** Kinds of pictures, the most urgent first. A newer one replaces one that is still waiting. */
    enum class Kind { QUICK, FULL, AREA, LOOK, RECENT }

    private val lock = Object()
    private val must = ArrayDeque<() -> Unit>()
    private val may = arrayOfNulls<() -> Unit>(Kind.entries.size)

    private var running: Any? = null              // the kind of picture, or MUST
    private var told = false

    /** Say so when the photo on the screen starts or stops waiting for something. */
    private fun tell() {
        val now = must.isNotEmpty() || running === MUST || SLOW.any { running == it || may[it.ordinal] != null }
        if (now != told) updating(now)
        told = now
    }

    @Volatile
    var idle = true
        private set

    init {
        thread(name = "unveil", isDaemon = true) { while (true) next()() }
    }

    private fun next(): () -> Unit = synchronized(lock) {
        running = null
        while (true) {
            must.removeFirstOrNull()?.let { running = MUST; tell(); return it }
            val i = may.indexOfFirst { it != null }
            if (i >= 0) return may[i]!!.also { may[i] = null; running = Kind.entries[i]; tell() }
            tell()
            idle = true
            lock.wait()
        }
        @Suppress("UNREACHABLE_CODE")
        error("never")
    }

    fun run(work: () -> Unit) = add { must.addLast(work) }

    fun show(kind: Kind, work: () -> Unit) = add { may[kind.ordinal] = work }

    fun drop(vararg kinds: Kind) = synchronized(lock) { kinds.forEach { may[it.ordinal] = null }; tell() }

    private fun add(put: () -> Unit) = synchronized(lock) {
        put()
        idle = false
        tell()
        lock.notifyAll()
    }

    private companion object {
        val MUST = Any()
        val SLOW = listOf(Kind.FULL, Kind.AREA)   // quick pictures follow the finger; looks and recent photos can take their time
    }
}
