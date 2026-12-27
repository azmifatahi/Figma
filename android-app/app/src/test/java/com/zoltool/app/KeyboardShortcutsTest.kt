package com.zoltool.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class KeyboardShortcutsTest {
    @Test fun validatesLabelsAndText() {
        assertTrue(KeyboardShortcuts.valid("abc", "A saved phrase"))
        assertTrue(KeyboardShortcuts.valid("تحية", "السلام عليكم"))
        assertFalse(KeyboardShortcuts.valid("   ", "text"))
        assertFalse(KeyboardShortcuts.valid("abc", "  "))
        assertFalse(KeyboardShortcuts.valid("x".repeat(17), "text"))
        assertTrue(KeyboardShortcuts.valid("abc", "x".repeat(10000)))
        assertFalse(KeyboardShortcuts.valid("abc", "x".repeat(32769)))
    }
    @Test fun mergesShortcutsByLabelAndRespectsLimit() {
        val existing = listOf(KeyboardShortcut("A", "old"), KeyboardShortcut("B", "two"))
        val incoming = listOf(KeyboardShortcut("A", "new"), KeyboardShortcut("C", "three"))
        assertEquals(listOf(KeyboardShortcut("A", "new"), KeyboardShortcut("B", "two"),
            KeyboardShortcut("C", "three")), KeyboardShortcuts.merge(existing, incoming))
        val full = (1..12).map { KeyboardShortcut("K$it", "text") }
        val merged = KeyboardShortcuts.merge(full, listOf(KeyboardShortcut("new", "x"), KeyboardShortcut("K1", "updated")))
        assertEquals(12, merged.size)
        assertEquals("updated", merged.first().text)
    }
}
