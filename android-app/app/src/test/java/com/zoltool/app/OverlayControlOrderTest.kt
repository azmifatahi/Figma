package com.zoltool.app

import org.junit.Assert.assertEquals
import org.junit.Test

class OverlayControlOrderTest {
    @Test fun defaultAndMalformedSettingsAreSafe() {
        assertEquals(OverlayControlOrder.default, OverlayControlOrder.parse(""))
        assertEquals(listOf("scroll", "mouse", "prev", "paste", "enter", "backspace", "next"),
            OverlayControlOrder.parse("scroll,unknown,mouse,scroll"))
    }
    @Test fun moveKeepsAllControlsAndRespectsEnds() {
        val order = OverlayControlOrder.default
        assertEquals(order, OverlayControlOrder.move(order, "prev", -1))
        assertEquals(listOf("prev", "paste", "mouse", "enter", "scroll", "backspace", "next"),
            OverlayControlOrder.move(order, "mouse", -1))
        assertEquals(order, OverlayControlOrder.move(order, "missing", 1))
    }
}
