package com.zoltool.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

class MacroModelsTest {

    @Test
    fun dragStepRoundTripsAndNonDragOmitsEndCoords() {
        val drag = MacroStep(
            type = ActionType.DRAG,
            x = 100,
            y = 200,
            endX = 450,
            endY = 210,
            delayMs = 150L,
        )
        val json = drag.toJson()
        assertEquals("DRAG", json.getString("type"))
        assertEquals(450, json.getInt("endX"))
        assertEquals(210, json.getInt("endY"))

        val restored = MacroStep.fromJson(json)
        assertEquals(ActionType.DRAG, restored.type)
        assertEquals(450, restored.endX)
        assertEquals(210, restored.endY)

        val clickJson = MacroStep(type = ActionType.CLICK, x = 10, y = 20).toJson()
        assertFalse(clickJson.has("endX"))
        assertFalse(clickJson.has("endY"))
    }

    @Test
    fun pasteClipboardAliasesClearStaleText() {
        val fromClip = MacroStep.fromJson(
            JSONObject()
                .put("type", "PASTE_CLIPBOARD")
                .put("text", "stale value"),
        )
        assertEquals(ActionType.PASTE_TEXT, fromClip.type)
        assertEquals("", fromClip.text)

        val fromLast = MacroStep.fromJson(
            JSONObject()
                .put("type", "PASTE_LAST_COPIED")
                .put("text", "stale value"),
        )
        assertEquals(ActionType.PASTE_TEXT, fromLast.type)
        assertEquals("", fromLast.text)

        val fixedPaste = MacroStep.fromJson(
            JSONObject()
                .put("type", "PASTE_TEXT")
                .put("text", "مرحبا"),
        )
        assertEquals(ActionType.PASTE_TEXT, fixedPaste.type)
        assertEquals("مرحبا", fixedPaste.text)
    }
}
