package com.zoltool.app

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
        assertFalse(KeyboardShortcuts.valid("abc", "x".repeat(501)))
    }
}
