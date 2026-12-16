package com.zoltool.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SmartBackupCoreTest {
    private val dayMs = 24L * 60L * 60L * 1000L
    private val baseTs = 1_765_000_000_000L

    @Test
    fun autoBackupPolicyRespects3DayChangeAnd30DayMonthlyRules() {
        assertNull(SmartBackupCore.evaluateAutoBackup(baseTs, "h1", 0L, "", hasUserData = false))
        assertEquals(
            SmartBackupCore.REASON_AUTO_CHANGE_3D,
            SmartBackupCore.evaluateAutoBackup(baseTs, "h1", 0L, "", hasUserData = true),
        )
        assertNull(SmartBackupCore.evaluateAutoBackup(baseTs + 2 * dayMs, "h2", baseTs, "h1", true))
        assertNull(SmartBackupCore.evaluateAutoBackup(baseTs + 3 * dayMs, "h1", baseTs, "h1", true))
        assertNull(SmartBackupCore.evaluateAutoBackup(baseTs + 29 * dayMs, "h1", baseTs, "h1", true))
        assertEquals(
            SmartBackupCore.REASON_AUTO_CHANGE_3D,
            SmartBackupCore.evaluateAutoBackup(baseTs + 3 * dayMs, "h2", baseTs, "h1", true),
        )
        assertEquals(
            SmartBackupCore.REASON_AUTO_MONTHLY_30D,
            SmartBackupCore.evaluateAutoBackup(baseTs + 30 * dayMs, "h1", baseTs, "h1", true),
        )
    }

    @Test
    fun retentionSelectsOldestBeyondFiveAndProtectsLatest() {
        val items = (1..8).map { i -> "b$i" to (baseTs + i * 60_000L) }
        val toDelete = SmartBackupCore.selectForDeletion(
            items = items,
            maxBackups = 5,
            idOf = { it.first },
            timestampOf = { it.second },
            protectedId = "b8",
        )
        assertEquals(setOf("b1", "b2", "b3"), toDelete.map { it.first }.toSet())
    }

    @Test
    fun buildAndValidateEnvelopeRoundTripAndChecksum() {
        val data = JSONObject().apply {
            put("desktopMacros", JSONArray().put(JSONObject().put("id", "m1").put("name", "Dial/Call")))
            put("phoneMacros", JSONArray())
            put("voiceCommands", JSONArray().put(JSONObject().put("id", "v1").put("name", "Hi")))
            put("scheduledTasks", JSONArray().put(JSONObject().put("id", "t1").put("messageText", "صباح الخير")))
            put("settings", JSONObject().put("android", JSONObject().put("theme", "dark")))
        }
        val env = SmartBackupCore.buildEnvelope(data, "2.4.0", SmartBackupCore.REASON_MANUAL, baseTs)
        val (_, preview) = SmartBackupCore.parseAndValidate(env.toString())
        assertEquals(1, preview.schemaVersion)
        assertEquals(1, preview.desktopMacroCount)
        assertEquals(1, preview.voiceCommandCount)
        assertEquals(1, preview.scheduledTaskCount)
        assertTrue(preview.hasAndroidSettings)
        assertFalse(preview.hasDesktopSettings)
        assertEquals(true, preview.checksumValid)

        // Modified content triggers checksum warning while still parsing structurally
        env.getJSONObject("data").getJSONArray("desktopMacros").getJSONObject(0).put("name", "Changed")
        val (_, edited) = SmartBackupCore.parseAndValidate(env.toString())
        assertEquals(false, edited.checksumValid)
        assertTrue(edited.warnings.isNotEmpty())
    }

    @Test(expected = SmartBackupCore.ValidationException::class)
    fun rejectsUnsupportedSchemaVersion() {
        val bad = JSONObject()
            .put("schemaVersion", 99)
            .put("format", SmartBackupCore.BACKUP_FORMAT)
            .put("data", JSONObject())
        SmartBackupCore.parseAndValidate(bad.toString())
    }

    @Test(expected = SmartBackupCore.ValidationException::class)
    fun rejectsMalformedJson() {
        SmartBackupCore.parseAndValidate("{broken-json")
    }

    @Test
    fun canonicalJsonMatchesPythonFormatWithoutEscapingSlash() {
        val obj = JSONObject().put("b", "x/y").put("a", 1)
        assertEquals("{\"a\":1,\"b\":\"x/y\"}", SmartBackupCore.canonicalJson(obj))
    }

    @Test
    fun dataHashIgnoresVolatileRuntimeScheduleFields() {
        val d1 = JSONObject().put(
            "scheduledTasks",
            JSONArray().put(JSONObject().put("id", "1").put("messageText", "Hello").put("status", "UPCOMING").put("lastRunAtMs", 0)),
        )
        val d2 = JSONObject().put(
            "scheduledTasks",
            JSONArray().put(JSONObject().put("id", "1").put("messageText", "Hello").put("status", "COMPLETED").put("lastRunAtMs", 99999)),
        )
        assertEquals(SmartBackupCore.computeDataHash(d1), SmartBackupCore.computeDataHash(d2))
    }
}
