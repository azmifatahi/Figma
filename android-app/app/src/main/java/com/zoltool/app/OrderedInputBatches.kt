package com.zoltool.app

/** Caller serializes access. Only consecutive input of one direction may coalesce. */
internal class OrderedInputBatches<T : Any> {
    class Batch<T : Any>(val output: T, val type: String, var dx: Int, var dy: Int)
    private var current: Batch<T>? = null

    fun append(output: T, type: String, dx: Int, dy: Int): Pair<Batch<T>, Boolean> {
        val batch = current
        fun compatible(a: Int, b: Int): Boolean =
            (a == 0 || b == 0 || (a > 0) == (b > 0)) && kotlin.math.abs(a.toLong() + b) <= 1200
        if (batch != null && batch.output === output && batch.type == type &&
            compatible(batch.dx, dx) && compatible(batch.dy, dy)) {
            batch.dx += dx
            batch.dy += dy
            return batch to false
        }
        val next = Batch(output, type, dx, dy)
        current = next
        return next to true
    }

    fun seal() { current = null }

    fun take(batch: Batch<T>): Pair<Int, Int> {
        if (current === batch) current = null
        return batch.dx to batch.dy
    }
}
