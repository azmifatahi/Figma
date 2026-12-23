package com.zoltool.app

import java.text.BreakIterator
import java.util.Locale

/** Difference between the last locally mirrored suffix and the current IME text. */
internal object LiveTextDiff {
    data class Edit(val backspaces: Int, val text: String)

    fun compute(previous: String, current: String): Edit {
        var shared = 0
        while (shared < previous.length && shared < current.length && previous[shared] == current[shared]) shared++
        val oldBreaks = BreakIterator.getCharacterInstance(Locale.ROOT).apply { setText(previous) }
        val newBreaks = BreakIterator.getCharacterInstance(Locale.ROOT).apply { setText(current) }
        // Do not split a combining sequence or surrogate pair at the common prefix.
        while (shared > 0 && (!oldBreaks.isBoundary(shared) || !newBreaks.isBoundary(shared))) shared--
        var count = 0
        var index = oldBreaks.following(shared)
        while (index != BreakIterator.DONE) {
            count++
            index = oldBreaks.next()
        }
        return Edit(count, current.substring(shared))
    }
}
