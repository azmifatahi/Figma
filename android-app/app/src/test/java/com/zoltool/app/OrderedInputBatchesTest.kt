package com.zoltool.app

import org.junit.Assert.*
import org.junit.Test

class OrderedInputBatchesTest {
    @Test fun respectsCommandAndDirectionBoundaries() {
        val q = OrderedInputBatches<Any>()
        val output = Any()
        val (first, n1) = q.append(output, "SCROLL", 0, 30)
        val (same, n2) = q.append(output, "SCROLL", 0, 25)
        assertTrue(n1); assertFalse(n2); assertSame(first, same)
        q.seal() // a click, key, or recording stop has been enqueued
        val (later, n3) = q.append(output, "SCROLL", 0, 10)
        assertTrue(n3); assertNotSame(first, later)
        assertEquals(0 to 55, q.take(first))
        val (reverse, n4) = q.append(output, "SCROLL", 0, -8)
        assertTrue(n4); assertNotSame(later, reverse)
        assertEquals(0 to 10, q.take(later))
        assertEquals(0 to -8, q.take(reverse))
    }

    @Test fun splitsAtBackendLimitAndSessionOrInputChanges() {
        val q = OrderedInputBatches<Any>()
        val output = Any()
        val (first, _) = q.append(output, "SCROLL", 800, 0)
        val (second, isNew) = q.append(output, "SCROLL", 500, 0)
        assertTrue(isNew); assertEquals(800 to 0, q.take(first))
        val (_, moveIsNew) = q.append(output, "MOUSE_MOVE", 1, 0)
        assertTrue(moveIsNew)
        val (_, sessionIsNew) = q.append(Any(), "MOUSE_MOVE", 1, 0)
        assertTrue(sessionIsNew)
        assertEquals(500 to 0, q.take(second))
    }
}
