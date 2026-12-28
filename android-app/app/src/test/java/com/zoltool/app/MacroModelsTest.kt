package com.zoltool.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class MacroModelsTest {

    @Before
    fun resetSessionBefore() {
        MacroStorage.clearSession(null)
    }

    @After
    fun resetSessionAfter() {
        MacroStorage.clearSession(null)
    }

    @Test
    fun startScrollRoundTripsAndOldMacroDefaultsToNone() {
        assertEquals("none", CustomMacro.fromJson(JSONObject().put("name", "old")).startScroll)
        for (direction in listOf("none", "top", "bottom")) {
            val saved = CustomMacro(name = "Macro", startScroll = direction)
            assertEquals(direction, CustomMacro.fromJson(saved.toJson()).startScroll)
        }
        assertEquals("none", CustomMacro.fromJson(JSONObject().put("startScroll", "invalid")).startScroll)
    }

    @Test
    fun pageNavigationHotkeysRoundTripBetweenClicks() {
        val steps = listOf(
            MacroStep(type = ActionType.CLICK, x = 12, y = 24),
            MacroStep(type = ActionType.HOTKEY, text = "ctrl+home"),
            MacroStep(type = ActionType.CLICK, x = 20, y = 30),
            MacroStep(type = ActionType.HOTKEY, text = "ctrl+end"),
        )
        val restored = CustomMacro.fromJson(CustomMacro(name = "test", steps = steps).toJson())
        assertEquals(steps, restored.steps)
        assertEquals("ctrl+home", restored.steps[1].text)
        assertEquals("ctrl+end", restored.steps[3].text)
    }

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

    @Test
    fun macroStorageIsolatesSessionsPerLaptopAndClearsOnDisconnect() {
        assertNull(MacroStorage.activeDeviceId)
        assertFalse(MacroStorage.isSessionSynced)
        assertTrue(MacroStorage.loadMacros(null).isEmpty())

        val macroA1 = CustomMacro(id = "a1", name = "Laptop A One", updatedAt = 100L)
        val macroA2 = CustomMacro(id = "a2", name = "Laptop A Deleted Later", updatedAt = 200L)
        val macroB1 = CustomMacro(id = "b1", name = "Laptop B Only", updatedAt = 300L)

        // While disconnected, incoming syncs and local mutations are rejected.
        val rejectedOffline = MacroStorage.applyAuthoritativeSync(
            null,
            MacroStorage.toJsonArray(listOf(macroA1)),
            "laptop-aaa",
        )
        assertFalse(rejectedOffline.accepted)
        assertTrue(MacroStorage.loadMacros(null).isEmpty())
        assertTrue(MacroStorage.upsertMacro(null, macroA1).isEmpty())

        var changeEvents = 0
        val listener: () -> Unit = { changeEvents += 1 }
        MacroStorage.addListener(listener)
        try {
            // Connect to Laptop A: empty & unsynced until authoritative snapshot arrives.
            MacroStorage.beginSession(null, "laptop-aaa")
            assertEquals("laptop-aaa", MacroStorage.activeDeviceId)
            assertFalse(MacroStorage.isSessionSynced)
            assertFalse(MacroStorage.canMutateSession("laptop-aaa"))
            assertTrue(MacroStorage.loadMacros(null).isEmpty())

            // Reject foreign and unscoped payloads while bound to a deviceId-capable laptop.
            assertFalse(
                MacroStorage.applyAuthoritativeSync(
                    null,
                    MacroStorage.toJsonArray(listOf(macroB1)),
                    "laptop-bbb",
                ).accepted,
            )
            assertFalse(
                MacroStorage.applyAuthoritativeSync(
                    null,
                    MacroStorage.toJsonArray(listOf(macroB1)),
                    "",
                ).accepted,
            )
            assertFalse(MacroStorage.isSessionSynced)

            // Accept Laptop A's authoritative snapshot.
            val syncA = MacroStorage.applyAuthoritativeSync(
                null,
                MacroStorage.toJsonArray(listOf(macroA1, macroA2)),
                "laptop-aaa",
            )
            assertTrue(syncA.accepted)
            assertTrue(MacroStorage.isSessionSynced)
            assertTrue(MacroStorage.canMutateSession("laptop-aaa"))
            assertFalse(MacroStorage.canMutateSession("laptop-bbb"))
            assertEquals(listOf("a1", "a2"), MacroStorage.loadMacros(null).map { it.id })

            // Disconnect clears macros immediately.
            MacroStorage.clearSession(null)
            assertNull(MacroStorage.activeDeviceId)
            assertFalse(MacroStorage.isSessionSynced)
            assertTrue(MacroStorage.loadMacros(null).isEmpty())

            // Reconnect to Laptop A after macroA2 was deleted on Laptop A: even applyRemoteSync(mode="merge")
            // must treat Laptop A as authoritative (replace, never echo, never resurrect macroA2).
            MacroStorage.beginSession(null, "laptop-aaa")
            val (reconnected, shouldReply) = MacroStorage.applyRemoteSync(
                null,
                MacroStorage.toJsonArray(listOf(macroA1)),
                mode = "merge",
                deviceId = "laptop-aaa",
            )
            assertFalse(shouldReply)
            assertEquals(listOf("a1"), reconnected.map { it.id })

            // Switching directly to Laptop B immediately discards Laptop A's macros.
            MacroStorage.beginSession(null, "laptop-bbb")
            assertTrue(MacroStorage.loadMacros(null).isEmpty())
            assertFalse(MacroStorage.isSessionSynced)

            // Even a legacy "merge" frame replaces cleanly with Laptop B's empty list.
            val syncB = MacroStorage.applyAuthoritativeSync(null, JSONArray(), "laptop-bbb")
            assertTrue(syncB.accepted)
            assertTrue(MacroStorage.isSessionSynced)
            assertTrue(MacroStorage.loadMacros(null).isEmpty())

            // Legacy pre-deviceId desktop keyed by MAC accepts unscoped payload but rejects a foreign deviceId.
            MacroStorage.beginSession(null, "mac:AA:BB:CC:DD:EE:FF")
            assertFalse(
                MacroStorage.applyAuthoritativeSync(
                    null,
                    MacroStorage.toJsonArray(listOf(macroA1)),
                    "laptop-aaa",
                ).accepted,
            )
            val legacySync = MacroStorage.applyAuthoritativeSync(
                null,
                MacroStorage.toJsonArray(listOf(macroB1)),
                "",
            )
            assertTrue(legacySync.accepted)
            assertEquals(listOf("b1"), MacroStorage.loadMacros(null).map { it.id })
            assertTrue(changeEvents >= 6)
        } finally {
            MacroStorage.removeListener(listener)
        }
    }

    @Test
    fun normalizeDeviceIdValidatesFormat() {
        assertEquals("550e8400-e29b-41d4-a716-446655440000", MacroStorage.normalizeDeviceId("  550e8400-e29b-41d4-a716-446655440000 "))
        assertEquals("mac:AA:BB:CC:DD:EE:FF", MacroStorage.normalizeDeviceId("mac:AA:BB:CC:DD:EE:FF"))
        assertEquals("", MacroStorage.normalizeDeviceId(null))
        assertEquals("", MacroStorage.normalizeDeviceId("   "))
        assertEquals("", MacroStorage.normalizeDeviceId("ab"))
        assertEquals("", MacroStorage.normalizeDeviceId("bad id with space"))
        assertEquals("", MacroStorage.normalizeDeviceId("bad\nid"))
    }
}
