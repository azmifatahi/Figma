package com.zoltool.proautomation

import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import kotlin.math.hypot

enum class GestureActionType(val wireValue: String) {
    GESTURE("GESTURE"),
    TYPE_TEXT("TYPE_TEXT"),
    PASTE_CLIPBOARD("PASTE_CLIPBOARD"),
    COPY_SELECTION("COPY_SELECTION");

    companion object {
        fun fromWire(value: String?): GestureActionType {
            return when (value?.trim()?.uppercase(Locale.US)) {
                "TYPE_TEXT", "TYPE" -> TYPE_TEXT
                "PASTE_CLIPBOARD", "PASTE_LAST_COPIED", "PASTE" -> PASTE_CLIPBOARD
                "COPY_SELECTION", "COPY" -> COPY_SELECTION
                else -> GESTURE
            }
        }
    }
}

data class GestureStep(
    val id: String = UUID.randomUUID().toString(),
    val startX: Float = 0f,
    val startY: Float = 0f,
    val endX: Float = startX,
    val endY: Float = startY,
    val durationMs: Long = 80L,
    val delayBeforeMs: Long = 0L,
    val actionType: GestureActionType = GestureActionType.GESTURE,
    val text: String = "",
) {
    val isSwipe: Boolean
        get() = actionType == GestureActionType.GESTURE &&
            hypot((endX - startX).toDouble(), (endY - startY).toDouble()) >= 18.0

    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("startX", startX.toDouble())
        put("startY", startY.toDouble())
        put("endX", endX.toDouble())
        put("endY", endY.toDouble())
        put("durationMs", durationMs.coerceIn(20L, 10_000L))
        put("delayBeforeMs", delayBeforeMs.coerceAtLeast(0L))
        if (actionType != GestureActionType.GESTURE) {
            put("actionType", actionType.wireValue)
        }
        if (text.isNotEmpty()) {
            put("text", text)
        }
    }

    companion object {
        fun fromJson(obj: JSONObject): GestureStep {
            val sx = obj.optDouble("startX", obj.optDouble("x", 0.0)).toFloat()
            val sy = obj.optDouble("startY", obj.optDouble("y", 0.0)).toFloat()
            val ex = obj.optDouble("endX", sx.toDouble()).toFloat()
            val ey = obj.optDouble("endY", sy.toDouble()).toFloat()
            return GestureStep(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                startX = sx,
                startY = sy,
                endX = ex,
                endY = ey,
                durationMs = obj.optLong("durationMs", obj.optLong("duration", 80L)).coerceIn(20L, 10_000L),
                delayBeforeMs = obj.optLong("delayBeforeMs", obj.optLong("delay", 0L)).coerceAtLeast(0L),
                actionType = GestureActionType.fromWire(obj.optString("actionType", "")),
                text = obj.optString("text", ""),
            )
        }
    }
}

data class LocalGestureMacro(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val repeatCount: Int = 1,
    val steps: List<GestureStep> = emptyList(),
    val updatedAt: Long = System.currentTimeMillis(),
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("name", name)
        put("repeatCount", repeatCount.coerceIn(1, 999))
        put("updatedAt", updatedAt)
        val arr = JSONArray()
        steps.forEach { arr.put(it.toJson()) }
        put("steps", arr)
    }

    companion object {
        fun fromJson(obj: JSONObject): LocalGestureMacro {
            val arr = obj.optJSONArray("steps") ?: JSONArray()
            val parsed = mutableListOf<GestureStep>()
            for (i in 0 until arr.length()) {
                val item = arr.optJSONObject(i) ?: continue
                parsed.add(GestureStep.fromJson(item))
            }
            return LocalGestureMacro(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                name = obj.optString("name", "Gesture Macro").ifBlank { "Gesture Macro" },
                repeatCount = obj.optInt("repeatCount", 1).coerceIn(1, 999),
                steps = parsed,
                updatedAt = obj.optLong("updatedAt", System.currentTimeMillis()),
            )
        }
    }
}

data class VoiceScrollConfig(
    val enabled: Boolean = false,
    val targetPackages: List<String> = emptyList(),
    val downKeywords: List<String> = DEFAULT_DOWN_KEYWORDS,
    val upKeywords: List<String> = DEFAULT_UP_KEYWORDS,
    val language: String = "auto", // auto | ar | en
    val swipeDurationMs: Long = 260L,
    val allApps: Boolean = false,
    val showFloatingIndicator: Boolean = true,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("enabled", enabled)
        put("targetPackages", JSONArray(targetPackages))
        put("downKeywords", JSONArray(downKeywords))
        put("upKeywords", JSONArray(upKeywords))
        put("language", language)
        put("swipeDurationMs", swipeDurationMs.coerceIn(100L, 1200L))
        put("allApps", allApps)
        put("showFloatingIndicator", showFloatingIndicator)
    }

    companion object {
        val DEFAULT_DOWN_KEYWORDS = listOf(
            "انزل", "نزل", "غير", "بدل", "التالي", "تحت", "بعده", "اللي بعده", "مرر", "اقلب",
            "نكست", "نيكست", "داون", "سكيب",
            "next", "down", "scroll down", "skip", "swap", "swipe",
        )
        val DEFAULT_UP_KEYWORDS = listOf(
            "ارجع", "رجع", "فوق", "السابق", "أعلى", "قبله", "اللي قبله",
            "باك", "أب",
            "back", "up", "previous", "prev", "scroll up",
        )

        private fun readStringList(arr: JSONArray?, fallback: List<String>): List<String> {
            if (arr == null) return fallback
            val out = mutableListOf<String>()
            for (i in 0 until arr.length()) {
                val v = arr.optString(i).trim()
                if (v.isNotEmpty()) out.add(v)
            }
            return out
        }

        fun fromJson(obj: JSONObject?): VoiceScrollConfig {
            if (obj == null) return VoiceScrollConfig()
            val lang = obj.optString("language", "auto").lowercase(Locale.US)
            return VoiceScrollConfig(
                enabled = obj.optBoolean("enabled", false),
                targetPackages = readStringList(obj.optJSONArray("targetPackages"), emptyList()),
                downKeywords = readStringList(obj.optJSONArray("downKeywords"), DEFAULT_DOWN_KEYWORDS)
                    .ifEmpty { DEFAULT_DOWN_KEYWORDS },
                upKeywords = readStringList(obj.optJSONArray("upKeywords"), DEFAULT_UP_KEYWORDS)
                    .ifEmpty { DEFAULT_UP_KEYWORDS },
                language = if (lang in setOf("auto", "ar", "en")) lang else "auto",
                swipeDurationMs = obj.optLong("swipeDurationMs", 260L).coerceIn(100L, 1200L),
                allApps = obj.optBoolean("allApps", false),
                showFloatingIndicator = obj.optBoolean("showFloatingIndicator", true),
            )
        }
    }
}

enum class VoiceActionType(val wire: String) {
    OPEN_APP("OPEN_APP"),
    WHATSAPP_SEND("WHATSAPP_SEND"),
    RUN_LOCAL_MACRO("RUN_LOCAL_MACRO"),
    SCROLL_DOWN("SCROLL_DOWN"),
    SCROLL_UP("SCROLL_UP");

    companion object {
        fun fromWire(value: String?): VoiceActionType =
            entries.firstOrNull { it.wire.equals(value?.trim(), ignoreCase = true) } ?: OPEN_APP
    }
}

data class VoiceCommand(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val triggerPhrases: List<String>,
    val actionType: VoiceActionType = VoiceActionType.OPEN_APP,
    val targetPackage: String = "",
    val targetAppLabel: String = "",
    val contactPhone: String = "",
    val contactName: String = "",
    val messageText: String = "",
    val localMacroId: String = "",
    val enabled: Boolean = true,
    val updatedAt: Long = System.currentTimeMillis(),
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("name", name)
        put("triggerPhrases", JSONArray(triggerPhrases))
        put("actionType", actionType.wire)
        put("targetPackage", targetPackage)
        put("targetAppLabel", targetAppLabel)
        put("contactPhone", contactPhone)
        put("contactName", contactName)
        put("messageText", messageText)
        put("localMacroId", localMacroId)
        put("enabled", enabled)
        put("updatedAt", updatedAt)
    }

    companion object {
        fun fromJson(obj: JSONObject): VoiceCommand {
            val arr = obj.optJSONArray("triggerPhrases") ?: JSONArray()
            val phrases = mutableListOf<String>()
            for (i in 0 until arr.length()) {
                val p = arr.optString(i).trim()
                if (p.isNotEmpty()) phrases.add(p)
            }
            return VoiceCommand(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                name = obj.optString("name", "Voice Command").ifBlank { "Voice Command" },
                triggerPhrases = phrases,
                actionType = VoiceActionType.fromWire(obj.optString("actionType")),
                targetPackage = obj.optString("targetPackage", ""),
                targetAppLabel = obj.optString("targetAppLabel", ""),
                contactPhone = obj.optString("contactPhone", ""),
                contactName = obj.optString("contactName", ""),
                messageText = obj.optString("messageText", ""),
                localMacroId = obj.optString("localMacroId", ""),
                enabled = obj.optBoolean("enabled", true),
                updatedAt = obj.optLong("updatedAt", System.currentTimeMillis()),
            )
        }
    }
}

enum class ScheduleRepeat(val wire: String) {
    ONCE("ONCE"),
    DAILY("DAILY"),
    WEEKLY_DAYS("WEEKLY_DAYS");

    companion object {
        fun fromWire(value: String?): ScheduleRepeat =
            entries.firstOrNull { it.wire.equals(value?.trim(), ignoreCase = true) } ?: ONCE
    }
}

enum class ScheduledTaskStatus(val wire: String) {
    UPCOMING("UPCOMING"),
    RUNNING("RUNNING"),
    COMPLETED("COMPLETED"),
    FAILED("FAILED");

    companion object {
        fun fromWire(value: String?): ScheduledTaskStatus =
            entries.firstOrNull { it.wire.equals(value?.trim(), ignoreCase = true) } ?: UPCOMING
    }
}

enum class ScheduledActionType(val wire: String) {
    WHATSAPP_SEND("WHATSAPP_SEND"),
    OPEN_APP("OPEN_APP"),
    RUN_LOCAL_MACRO("RUN_LOCAL_MACRO");

    companion object {
        fun fromWire(value: String?): ScheduledActionType =
            entries.firstOrNull { it.wire.equals(value?.trim(), ignoreCase = true) } ?: WHATSAPP_SEND
    }
}

data class ScheduledTask(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val hour: Int = 8,
    val minute: Int = 0,
    val year: Int = 2026,
    val month: Int = 0, // 0-based Calendar.MONTH
    val dayOfMonth: Int = 1,
    val repeat: ScheduleRepeat = ScheduleRepeat.ONCE,
    val daysOfWeek: Set<Int> = emptySet(), // Calendar.SUNDAY (1) .. Calendar.SATURDAY (7)
    val actionType: ScheduledActionType = ScheduledActionType.WHATSAPP_SEND,
    val targetPackage: String = "",
    val targetAppLabel: String = "",
    val contactPhone: String = "",
    val contactName: String = "",
    /** Sent verbatim as written by the user; never appended with the current time. */
    val messageText: String = "",
    val localMacroId: String = "",
    val enabled: Boolean = true,
    val status: ScheduledTaskStatus = ScheduledTaskStatus.UPCOMING,
    val lastRunAtMs: Long = 0L,
    val lastError: String = "",
    val nextTriggerAtMs: Long = 0L,
    val updatedAt: Long = System.currentTimeMillis(),
) {
    fun requestCode(): Int = (id.hashCode() and 0x7FFFFFFF).coerceAtLeast(1000)

    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("name", name)
        put("hour", hour.coerceIn(0, 23))
        put("minute", minute.coerceIn(0, 59))
        put("year", year)
        put("month", month.coerceIn(0, 11))
        put("dayOfMonth", dayOfMonth.coerceIn(1, 31))
        put("repeat", repeat.wire)
        put("daysOfWeek", JSONArray(daysOfWeek.sorted()))
        put("actionType", actionType.wire)
        put("targetPackage", targetPackage)
        put("targetAppLabel", targetAppLabel)
        put("contactPhone", contactPhone)
        put("contactName", contactName)
        put("messageText", messageText)
        put("localMacroId", localMacroId)
        put("enabled", enabled)
        put("status", status.wire)
        put("lastRunAtMs", lastRunAtMs)
        put("lastError", lastError)
        put("nextTriggerAtMs", nextTriggerAtMs)
        put("updatedAt", updatedAt)
    }

    companion object {
        fun fromJson(obj: JSONObject): ScheduledTask {
            val daysArr = obj.optJSONArray("daysOfWeek") ?: JSONArray()
            val days = mutableSetOf<Int>()
            for (i in 0 until daysArr.length()) {
                val d = daysArr.optInt(i, -1)
                if (d in Calendar.SUNDAY..Calendar.SATURDAY) days.add(d)
            }
            return ScheduledTask(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                name = obj.optString("name", "Scheduled Task").ifBlank { "Scheduled Task" },
                hour = obj.optInt("hour", 8).coerceIn(0, 23),
                minute = obj.optInt("minute", 0).coerceIn(0, 59),
                year = obj.optInt("year", 2026),
                month = obj.optInt("month", 0).coerceIn(0, 11),
                dayOfMonth = obj.optInt("dayOfMonth", 1).coerceIn(1, 31),
                repeat = ScheduleRepeat.fromWire(obj.optString("repeat")),
                daysOfWeek = days,
                actionType = ScheduledActionType.fromWire(obj.optString("actionType")),
                targetPackage = obj.optString("targetPackage", ""),
                targetAppLabel = obj.optString("targetAppLabel", ""),
                contactPhone = obj.optString("contactPhone", ""),
                contactName = obj.optString("contactName", ""),
                messageText = obj.optString("messageText", ""),
                localMacroId = obj.optString("localMacroId", ""),
                enabled = obj.optBoolean("enabled", true),
                status = ScheduledTaskStatus.fromWire(obj.optString("status")),
                lastRunAtMs = obj.optLong("lastRunAtMs", 0L),
                lastError = obj.optString("lastError", ""),
                nextTriggerAtMs = obj.optLong("nextTriggerAtMs", 0L),
                updatedAt = obj.optLong("updatedAt", System.currentTimeMillis()),
            )
        }
    }
}

/** Pure-Kotlin scheduler math (no Android dependencies) for exact AlarmManager/WorkManager scheduling. */
object ScheduleCalculator {
    fun computeNextTriggerTimeMs(
        task: ScheduledTask,
        nowMs: Long,
        timeZone: TimeZone = TimeZone.getDefault(),
    ): Long {
        if (!task.enabled) return 0L
        return when (task.repeat) {
            ScheduleRepeat.ONCE -> {
                val cal = Calendar.getInstance(timeZone).apply {
                    clear()
                    isLenient = false
                    set(Calendar.YEAR, task.year)
                    set(Calendar.MONTH, task.month.coerceIn(0, 11))
                    set(Calendar.DAY_OF_MONTH, 1)
                    val maxDay = getActualMaximum(Calendar.DAY_OF_MONTH)
                    set(Calendar.DAY_OF_MONTH, task.dayOfMonth.coerceIn(1, maxDay))
                    set(Calendar.HOUR_OF_DAY, task.hour.coerceIn(0, 23))
                    set(Calendar.MINUTE, task.minute.coerceIn(0, 59))
                    set(Calendar.SECOND, 0)
                    set(Calendar.MILLISECOND, 0)
                }
                if (cal.timeInMillis > nowMs) cal.timeInMillis else 0L
            }

            ScheduleRepeat.DAILY -> {
                val cal = Calendar.getInstance(timeZone).apply {
                    timeInMillis = nowMs
                    set(Calendar.HOUR_OF_DAY, task.hour.coerceIn(0, 23))
                    set(Calendar.MINUTE, task.minute.coerceIn(0, 59))
                    set(Calendar.SECOND, 0)
                    set(Calendar.MILLISECOND, 0)
                }
                if (cal.timeInMillis <= nowMs) {
                    cal.add(Calendar.DAY_OF_YEAR, 1)
                }
                cal.timeInMillis
            }

            ScheduleRepeat.WEEKLY_DAYS -> {
                val allowed = task.daysOfWeek.filter { it in Calendar.SUNDAY..Calendar.SATURDAY }.toSet()
                if (allowed.isEmpty()) {
                    return computeNextTriggerTimeMs(task.copy(repeat = ScheduleRepeat.DAILY), nowMs, timeZone)
                }
                for (offset in 0..7) {
                    val cal = Calendar.getInstance(timeZone).apply {
                        timeInMillis = nowMs
                        add(Calendar.DAY_OF_YEAR, offset)
                        set(Calendar.HOUR_OF_DAY, task.hour.coerceIn(0, 23))
                        set(Calendar.MINUTE, task.minute.coerceIn(0, 59))
                        set(Calendar.SECOND, 0)
                        set(Calendar.MILLISECOND, 0)
                    }
                    if (cal.get(Calendar.DAY_OF_WEEK) in allowed && cal.timeInMillis > nowMs) {
                        return cal.timeInMillis
                    }
                }
                0L
            }
        }
    }

    /** Formats fixed user message verbatim without ever inserting the current time. */
    fun resolveMessageText(task: ScheduledTask): String = task.messageText
}

sealed class VoiceMatch {
    data class ScrollDown(val keyword: String) : VoiceMatch()
    data class ScrollUp(val keyword: String) : VoiceMatch()
    data class Command(val command: VoiceCommand, val matchedPhrase: String) : VoiceMatch()
}

/** Pure-Kotlin bilingual (Arabic + English) speech matcher with Arabic normalization. */
object VoiceCommandMatcher {
    private val ARABIC_DIACRITICS = Regex("[\u0610-\u061A\u064B-\u065F\u0670\u0640]")
    private val INVISIBLE_MARKS = Regex("[\u200B-\u200F\u202A-\u202E\uFEFF]")
    private val MULTI_SPACE = Regex("\\s+")
    private val PUNCTUATION = Regex("[.,!?;:،؛؟\"'()\\[\\]{}\\-_/\\\\]+")

    // Phonetic/transliteration & dialect variants so upgraded configs still match bilingual STT output.
    private val DOWN_ALIAS_MAP = mapOf(
        "انزل" to listOf("نزل", "ينزل", "نزول", "انزلي"),
        "غير" to listOf("غيره", "غيري", "غيرها", "يغير"),
        "بدل" to listOf("بدله", "بدلي", "بدلها"),
        "التالي" to listOf("بعده", "بعدو", "اللي بعده", "الي بعده", "مرر", "اقلب"),
        "next" to listOf("نكست", "نيكست", "نكس"),
        "down" to listOf("داون"),
        "skip" to listOf("سكيب", "سكب"),
    )
    private val UP_ALIAS_MAP = mapOf(
        "ارجع" to listOf("رجع", "يرجع", "ارجعي", "رجوع"),
        "فوق" to listOf("لفوق", "اطلع", "طلع"),
        "السابق" to listOf("قبله", "قبلو", "اللي قبله", "الي قبله"),
        "back" to listOf("باك"),
        "up" to listOf("اب"),
        "previous" to listOf("prev", "بريفيوس"),
    )

    fun normalize(raw: String): String {
        if (raw.isBlank()) return ""
        val sb = StringBuilder(raw.length)
        for (ch in raw.lowercase(Locale.ROOT)) {
            when (ch) {
                'أ', 'إ', 'آ', 'ٱ' -> sb.append('ا')
                'ة' -> sb.append('ه')
                'ى' -> sb.append('ي')
                else -> sb.append(ch)
            }
        }
        return sb.toString()
            .replace(INVISIBLE_MARKS, "")
            .replace(ARABIC_DIACRITICS, "")
            .replace(PUNCTUATION, " ")
            .replace(MULTI_SPACE, " ")
            .trim()
    }

    fun isTargetPackageAllowed(
        foregroundPackage: String?,
        scrollConfig: VoiceScrollConfig,
        selfPackage: String = "com.zoltool.app",
    ): Boolean {
        if (!scrollConfig.enabled) return false
        if (scrollConfig.allApps) {
            return foregroundPackage.isNullOrBlank() ||
                !foregroundPackage.equals(selfPackage, ignoreCase = true)
        }
        if (foregroundPackage.isNullOrBlank()) return false
        return scrollConfig.targetPackages.any { it.equals(foregroundPackage, ignoreCase = true) }
    }

    fun matchScrollKeywordOnly(
        spokenCandidates: List<String>,
        scrollConfig: VoiceScrollConfig,
    ): VoiceMatch? {
        val normalizedList = spokenCandidates.map { normalize(it) }.filter { it.isNotEmpty() }
        if (normalizedList.isEmpty()) return null

        val downList = expandWithAliases(scrollConfig.downKeywords, DOWN_ALIAS_MAP)
        for ((rawKw, normKw) in downList) {
            if (normalizedList.any { containsPhrase(it, normKw) }) {
                return VoiceMatch.ScrollDown(rawKw)
            }
        }
        val upList = expandWithAliases(scrollConfig.upKeywords, UP_ALIAS_MAP)
        for ((rawKw, normKw) in upList) {
            if (normalizedList.any { containsPhrase(it, normKw) }) {
                return VoiceMatch.ScrollUp(rawKw)
            }
        }
        return null
    }

    fun match(
        spokenCandidates: List<String>,
        foregroundPackage: String?,
        scrollConfig: VoiceScrollConfig,
        commands: List<VoiceCommand>,
        isPartial: Boolean,
        selfPackage: String = "com.zoltool.app",
    ): VoiceMatch? {
        val normalizedList = spokenCandidates.map { normalize(it) }.filter { it.isNotEmpty() }
        if (normalizedList.isEmpty()) return null

        // 1. Custom commands (prefer longest phrase first so specific commands win over short keywords).
        val enabledCommands = commands.filter { it.enabled && it.triggerPhrases.isNotEmpty() }
        val rankedPhrases = enabledCommands.flatMap { cmd ->
            cmd.triggerPhrases.mapNotNull { phrase ->
                val norm = normalize(phrase)
                if (norm.isEmpty()) null else Triple(cmd, phrase, norm)
            }
        }.sortedByDescending { it.third.length }

        for ((cmd, rawPhrase, normPhrase) in rankedPhrases) {
            // Avoid firing irreversible WhatsApp sends on unstable partial speech recognition.
            if (isPartial && cmd.actionType == VoiceActionType.WHATSAPP_SEND) continue
            if (normalizedList.any { spoken -> containsPhrase(spoken, normPhrase) }) {
                return VoiceMatch.Command(cmd, rawPhrase)
            }
        }

        // 2. App-scoped (or all-apps) voice scrolling (fast on both partial and final results).
        if (isTargetPackageAllowed(foregroundPackage, scrollConfig, selfPackage)) {
            return matchScrollKeywordOnly(spokenCandidates, scrollConfig)
        }
        return null
    }

    private fun expandWithAliases(
        keywords: List<String>,
        aliasMap: Map<String, List<String>>,
    ): List<Pair<String, String>> {
        val out = LinkedHashMap<String, String>()
        for (kw in keywords) {
            val nk = normalize(kw)
            if (nk.isNotEmpty()) {
                out.putIfAbsent(nk, kw)
                aliasMap[nk]?.forEach { alias ->
                    val na = normalize(alias)
                    if (na.isNotEmpty()) out.putIfAbsent(na, kw)
                }
            }
        }
        // Longer phrases first so multi-word triggers take precedence cleanly.
        return out.entries.sortedByDescending { it.key.length }.map { it.value to it.key }
    }

    private fun containsPhrase(spoken: String, phrase: String): Boolean {
        if (spoken == phrase) return true
        val padded = " $spoken "
        if (padded.contains(" $phrase ")) return true
        // Handle single Arabic word prefixed with conjunction "و" (e.g. "وانزل", "وغير", "وارجع").
        if (phrase.length >= 3 && !phrase.contains(' ') && phrase.any { it in '\u0600'..'\u06FF' }) {
            if (padded.contains(" و$phrase ")) return true
        }
        return false
    }
}
