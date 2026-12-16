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
    }
}
