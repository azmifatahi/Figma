package com.zoltool.proautomation

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Calendar
import java.util.TimeZone

class ProAutomationCoreTest {
    private val utc = TimeZone.getTimeZone("UTC")

    private fun utcMillis(y: Int, monthZeroBased: Int, d: Int, h: Int, m: Int): Long {
        return Calendar.getInstance(utc).apply {
            clear()
            set(y, monthZeroBased, d, h, m, 0)
        }.timeInMillis
    }

    @Test
    fun scheduleCalculatorOnceDailyAndWeekly() {
        // 2026-12-16 03:30 UTC (Wednesday = Calendar.WEDNESDAY = 4)
        val now = utcMillis(2026, Calendar.DECEMBER, 16, 3, 30)

        // ONCE in future
        val onceFuture = ScheduledTask(
            name = "4AM",
            year = 2026,
            month = Calendar.DECEMBER,
            dayOfMonth = 16,
            hour = 4,
            minute = 0,
            repeat = ScheduleRepeat.ONCE,
            messageText = "صباح الخير",
        )
        assertEquals(
            utcMillis(2026, Calendar.DECEMBER, 16, 4, 0),
            ScheduleCalculator.computeNextTriggerTimeMs(onceFuture, now, utc),
        )
        // Verbatim fixed text (no current time injected)
        assertEquals("صباح الخير", ScheduleCalculator.resolveMessageText(onceFuture))

        // ONCE in past -> 0
        val oncePast = onceFuture.copy(hour = 2, minute = 0)
        assertEquals(0L, ScheduleCalculator.computeNextTriggerTimeMs(oncePast, now, utc))

        // ONCE clamps Feb 31 safely to Feb 28
        val febTask = onceFuture.copy(year = 2027, month = Calendar.FEBRUARY, dayOfMonth = 31)
        assertEquals(
            utcMillis(2027, Calendar.FEBRUARY, 28, 4, 0),
            ScheduleCalculator.computeNextTriggerTimeMs(febTask, now, utc),
        )

        // DAILY after target hour rolls to tomorrow
        val after = utcMillis(2026, Calendar.DECEMBER, 16, 10, 0)
        val daily = onceFuture.copy(repeat = ScheduleRepeat.DAILY)
        assertEquals(
            utcMillis(2026, Calendar.DECEMBER, 17, 4, 0),
            ScheduleCalculator.computeNextTriggerTimeMs(daily, after, utc),
        )

        // WEEKLY_DAYS on Friday only from Wednesday 03:30 -> Friday 2026-12-18 04:00
        val weekly = onceFuture.copy(repeat = ScheduleRepeat.WEEKLY_DAYS, daysOfWeek = setOf(Calendar.FRIDAY))
        assertEquals(
            utcMillis(2026, Calendar.DECEMBER, 18, 4, 0),
            ScheduleCalculator.computeNextTriggerTimeMs(weekly, now, utc),
        )
    }

    @Test
    fun voiceMatcherSupportsArabicNormalizationAppScopeAndPartialGuard() {
        assertEquals("اعلي", VoiceCommandMatcher.normalize("أَعْلَى!"))
        assertEquals("التالي", VoiceCommandMatcher.normalize("التَّالِي،"))

        val scrollCfg = VoiceScrollConfig(
            enabled = true,
            targetPackages = listOf("com.ss.android.ugc.trill"),
        )
        val waCmd = VoiceCommand(
            id = "wa1",
            name = "Greet Ali",
            triggerPhrases = listOf("ارسل لعلي"),
            actionType = VoiceActionType.WHATSAPP_SEND,
            contactPhone = "249913014126",
            messageText = "السلام عليكم",
        )

        // Scroll works inside selected app
        val mDown = VoiceCommandMatcher.match(
            listOf("انزل"),
            "com.ss.android.ugc.trill",
            scrollCfg,
            listOf(waCmd),
            isPartial = true,
        )
        assertTrue(mDown is VoiceMatch.ScrollDown)

        val mUp = VoiceCommandMatcher.match(
            listOf("ارجع"),
            "com.ss.android.ugc.trill",
            scrollCfg,
            listOf(waCmd),
            isPartial = false,
        )
        assertTrue(mUp is VoiceMatch.ScrollUp)

        // Scroll ignored outside selected app
        assertNull(
            VoiceCommandMatcher.match(
                listOf("انزل"),
                "com.android.settings",
                scrollCfg,
                listOf(waCmd),
                isPartial = false,
            ),
        )

        // WhatsApp command skipped on unstable partial result, fired on final result
        assertNull(
            VoiceCommandMatcher.match(
                listOf("أرسل لعلي"),
                "com.android.settings",
                scrollCfg,
                listOf(waCmd),
                isPartial = true,
            ),
        )
        val mWa = VoiceCommandMatcher.match(
            listOf("أرسل لعلي"),
            "com.android.settings",
            scrollCfg,
            listOf(waCmd),
            isPartial = false,
        )
        assertTrue(mWa is VoiceMatch.Command && mWa.command.id == "wa1")
    }

    @Test
    fun modelsJsonRoundTripAndFeatureGateDefaults() {
        assertTrue(ProAccessManager.IS_PRO_ENABLED)
        assertTrue(FeatureGate.isValidLicenseFormat("ZOL-AB12-CD34-EF56"))
        assertFalse(FeatureGate.isValidLicenseFormat("INVALID"))

        val gesture = LocalGestureMacro(
            name = "SwipeUp",
            repeatCount = 3,
            steps = listOf(GestureStep(startX = 500f, startY = 1200f, endX = 500f, endY = 300f, durationMs = 250L, delayBeforeMs = 400L)),
        )
        val restoredGesture = LocalGestureMacro.fromJson(gesture.toJson())
        assertEquals(gesture.name, restoredGesture.name)
        assertEquals(3, restoredGesture.repeatCount)
        assertTrue(restoredGesture.steps.first().isSwipe)

        val cfg = VoiceScrollConfig(
            enabled = true,
            targetPackages = listOf("com.facebook.katana", "com.zhiliaoapp.musically"),
            allApps = true,
            showFloatingIndicator = false,
            language = "ar",
        )
        val restoredCfg = VoiceScrollConfig.fromJson(cfg.toJson())
        assertTrue(restoredCfg.allApps)
        assertFalse(restoredCfg.showFloatingIndicator)
        assertEquals("ar", restoredCfg.language)
        assertEquals(listOf("com.facebook.katana", "com.zhiliaoapp.musically"), restoredCfg.targetPackages)
    }

    @Test
    fun voiceMatcherHandlesTransliterationsConjunctionAllAppsAndDiagnostics() {
        // Simulates a v2.4.0 upgraded config with only the original short keyword list.
        val legacyCfg = VoiceScrollConfig(
            enabled = true,
            targetPackages = listOf("com.facebook.katana", "com.zhiliaoapp.musically"),
            downKeywords = listOf("انزل", "غير", "next", "down", "skip"),
            upKeywords = listOf("ارجع", "back", "up"),
        )
        // Arabic STT transliterations & dialect variants
        assertTrue(VoiceCommandMatcher.match(listOf("نكست"), "com.facebook.katana", legacyCfg, emptyList(), true) is VoiceMatch.ScrollDown)
        assertTrue(VoiceCommandMatcher.match(listOf("داون"), "com.zhiliaoapp.musically", legacyCfg, emptyList(), true) is VoiceMatch.ScrollDown)
        assertTrue(VoiceCommandMatcher.match(listOf("نزل"), "com.facebook.katana", legacyCfg, emptyList(), false) is VoiceMatch.ScrollDown)
        assertTrue(VoiceCommandMatcher.match(listOf("وانزل"), "com.facebook.katana", legacyCfg, emptyList(), false) is VoiceMatch.ScrollDown)
        assertTrue(VoiceCommandMatcher.match(listOf("\u200Fباك\u200E"), "com.zhiliaoapp.musically", legacyCfg, emptyList(), true) is VoiceMatch.ScrollUp)
        assertTrue(VoiceCommandMatcher.match(listOf("رجع"), "com.facebook.katana", legacyCfg, emptyList(), false) is VoiceMatch.ScrollUp)
        // English words also match
        assertTrue(VoiceCommandMatcher.match(listOf("Next!"), "com.facebook.katana", legacyCfg, emptyList(), true) is VoiceMatch.ScrollDown)
        assertTrue(VoiceCommandMatcher.match(listOf("go back"), "com.zhiliaoapp.musically", legacyCfg, emptyList(), true) is VoiceMatch.ScrollUp)

        // Ignored inside ZolTool itself, while matchScrollKeywordOnly still catches it for diagnostic feedback
        assertNull(VoiceCommandMatcher.match(listOf("انزل"), "com.zoltool.app", legacyCfg, emptyList(), true))
        assertTrue(VoiceCommandMatcher.matchScrollKeywordOnly(listOf("انزل"), legacyCfg) is VoiceMatch.ScrollDown)

        // allApps mode allows any non-ZolTool app but still blocks ZolTool itself
        val allCfg = legacyCfg.copy(allApps = true, targetPackages = emptyList())
        assertTrue(VoiceCommandMatcher.match(listOf("next"), "com.instagram.android", allCfg, emptyList(), true) is VoiceMatch.ScrollDown)
        assertNull(VoiceCommandMatcher.match(listOf("next"), "com.zoltool.app", allCfg, emptyList(), true))

        // Disabled scroll never triggers
        val offCfg = legacyCfg.copy(enabled = false)
        assertNull(VoiceCommandMatcher.match(listOf("انزل"), "com.facebook.katana", offCfg, emptyList(), true))
    }

    @Test
    fun gestureStepTextAndClipboardRoundTripPreservesLegacyJson() {
        val tap = GestureStep(startX = 120f, startY = 240f, durationMs = 80L)
        val tapJson = tap.toJson()
        assertFalse(tapJson.has("actionType"))
        assertFalse(tapJson.has("text"))
        assertEquals(GestureActionType.GESTURE, GestureStep.fromJson(tapJson).actionType)

        val typeStep = GestureStep(
            actionType = GestureActionType.TYPE_TEXT,
            text = "مرحبا Hello 123!",
            delayBeforeMs = 200L,
        )
        assertFalse(typeStep.isSwipe)
        val restoredType = GestureStep.fromJson(typeStep.toJson())
        assertEquals(GestureActionType.TYPE_TEXT, restoredType.actionType)
        assertEquals("مرحبا Hello 123!", restoredType.text)

        val pasteStep = GestureStep(actionType = GestureActionType.PASTE_CLIPBOARD)
        val copyStep = GestureStep(actionType = GestureActionType.COPY_SELECTION)
        assertEquals(GestureActionType.PASTE_CLIPBOARD, GestureStep.fromJson(pasteStep.toJson()).actionType)
        assertEquals(GestureActionType.COPY_SELECTION, GestureStep.fromJson(copyStep.toJson()).actionType)
    }
}
