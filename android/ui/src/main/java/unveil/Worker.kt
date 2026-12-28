package unveil

import kotlin.concurrent.thread

/** Runs the engine's work on one background thread, the most urgent first: what must happen, in order;
 *  then only the newest of each kind of picture. */
class Worker {
    /** Kinds of pictures, the most urgent first. A newer one replaces one that is still waiting. */
    enum class Kind { QUICK, FULL, AREA, LOOK, RECENT }

    private val lock = Object()
    private val must = ArrayDeque<() -> Unit>()
    private val may = arrayOfNulls<() -> Unit>(Kind.entries.size)

    @Volatile
    var idle = true
        private set

    init {
        thread(name = "unveil", isDaemon = true) { while (true) next()() }
    }

    private fun next(): () -> Unit = synchronized(lock) {
        while (true) {
            must.removeFirstOrNull()?.let { return it }
            val i = may.indexOfFirst { it != null }
            if (i >= 0) return may[i]!!.also { may[i] = null }
            idle = true
            lock.wait()
        }
        @Suppress("UNREACHABLE_CODE")
        error("never")
    }

    fun run(work: () -> Unit) = add { must.addLast(work) }

    fun show(kind: Kind, work: () -> Unit) = add { may[kind.ordinal] = work }

    fun drop(vararg kinds: Kind) = synchronized(lock) { kinds.forEach { may[it.ordinal] = null } }

    private fun add(put: () -> Unit) = synchronized(lock) {
        put()
        idle = false
        lock.notifyAll()
    }
}
