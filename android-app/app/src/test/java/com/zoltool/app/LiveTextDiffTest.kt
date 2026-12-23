package com.zoltool.app

import org.junit.Assert.assertEquals
import org.junit.Test

class LiveTextDiffTest {
    @Test fun typingDeleteAndAutocorrect() {
        assertEquals(LiveTextDiff.Edit(0, "a"), LiveTextDiff.compute("", "a"))
        assertEquals(LiveTextDiff.Edit(0, "bc"), LiveTextDiff.compute("a", "abc"))
        assertEquals(LiveTextDiff.Edit(1, ""), LiveTextDiff.compute("abc", "ab"))
        assertEquals(LiveTextDiff.Edit(2, "he"), LiveTextDiff.compute("teh", "the"))
        assertEquals(LiveTextDiff.Edit(2, "Xbc"), LiveTextDiff.compute("abc", "aXbc"))
    }

    @Test fun handlesSurrogatePairsAndCombiningCharacters() {
        assertEquals(LiveTextDiff.Edit(1, ""), LiveTextDiff.compute("A😀", "A"))
        assertEquals(LiveTextDiff.Edit(1, "ب"), LiveTextDiff.compute("اَ", "ب"))
        assertEquals(LiveTextDiff.Edit(1, "اَ"), LiveTextDiff.compute("ا", "اَ"))
    }
}
