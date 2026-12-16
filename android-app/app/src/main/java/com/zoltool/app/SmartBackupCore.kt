package com.zoltool.app

import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/**
 * Pure-Kotlin/JVM backup schema, canonical hashing, validation, auto-backup policy,
 * and retention logic matching `desktop-app/backup_manager.py` (schemaVersion = 1).
 */
object SmartBackupCore {
    const val BACKUP_FORMAT = "zoltool-backup"
    const val SCHEMA_VERSION = 1
    const val MIN_SUPPORTED_SCHEMA_VERSION = 1
    const val MAX_SUPPORTED_SCHEMA_VERSION = 1

    const val CHANGE_INTERVAL_MS = 3L * 24L * 60L * 60L * 1000L // 3 days
    const val MONTHLY_INTERVAL_MS = 30L * 24L * 60L * 60L * 1000L // 30 days
    const val MAX_BACKUPS = 5

    const val REASON_MANUAL = "manual"
    const val REASON_AUTO_CHANGE_3D = "auto_change_3d"
    const val REASON_AUTO_MONTHLY_30D = "auto_monthly_30d"
    const val REASON_PRE_IMPORT_SAFETY = "pre_import_safety"
    const val REASON_EXPORT = "export"

    const val BACKUP_PREFIX = "zoltool-backup-"
    const val SAFETY_PREFIX = "zoltool-safety-"

    class ValidationException(message: String) : IllegalArgumentException(message)

    data class BackupPreview(
        val schemaVersion: Int,
        val appVersion: String,
        val platform: String,
        val createdAt: String,
        val reason: String,
        val desktopMacroCount: Int,
        val phoneMacroCount: Int,
        val voiceCommandCount: Int,
        val scheduledTaskCount: Int,
        val hasVoiceScrollConfig: Boolean,
        val hasDesktopSettings: Boolean,
        val hasAndroidSettings: Boolean,
        val checksumValid: Boolean?,
        val warnings: List<String>,
    )

    fun isManagedBackupName(name: String): Boolean =
        name.endsWith(".json", ignoreCase = true) &&
            (name.startsWith(BACKUP_PREFIX) || name.startsWith(SAFETY_PREFIX))

    fun formatIsoUtc(ms: Long): String {
        val fmt = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        fmt.timeZone = TimeZone.getTimeZone("UTC")
        return fmt.format(Date(ms))
    }

    fun formatFileStamp(ms: Long, isSafety: Boolean = false): String {
        val fmt = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US)
        fmt.timeZone = TimeZone.getTimeZone("UTC")
        val prefix = if (isSafety) SAFETY_PREFIX else BACKUP_PREFIX
        return "$prefix${fmt.format(Date(ms))}.json"
    }

    private fun quoteString(s: String): String {
        val sb = StringBuilder(s.length + 2)
        sb.append('"')
        for (ch in s) {
            when (ch) {
                '"' -> sb.append("\\\"")
                '\\' -> sb.append("\\\\")
                '\b' -> sb.append("\\b")
                '\u000C' -> sb.append("\\f")
                '\n' -> sb.append("\\n")
                '\r' -> sb.append("\\r")
                '\t' -> sb.append("\\t")
                else -> if (ch.code < 0x20) {
                    sb.append(String.format(Locale.US, "\\u%04x", ch.code))
                } else {
                    sb.append(ch)
                }
            }
        }
        sb.append('"')
        return sb.toString()
    }

    /** Deterministic compact JSON serialization matching Python's `sort_keys=True, separators=(",",":"), ensure_ascii=False`. */
    fun canonicalJson(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> {
            val keys = value.keys().asSequence().toList().sorted()
            val sb = StringBuilder("{")
            keys.forEachIndexed { idx, k ->
                if (idx > 0) sb.append(',')
                sb.append(quoteString(k)).append(':').append(canonicalJson(value.get(k)))
            }
            sb.append('}')
            sb.toString()
        }

        is JSONArray -> {
            val sb = StringBuilder("[")
            for (i in 0 until value.length()) {
                if (i > 0) sb.append(',')
                sb.append(canonicalJson(value.get(i)))
            }
            sb.append(']')
            sb.toString()
        }

        is String -> quoteString(value)
        is Boolean, is Int, is Long, is Short, is Byte -> value.toString()
        is Double -> if (value.isFinite()) {
            if (value == value.toLong().toDouble()) value.toLong().toString() else value.toString()
        } else {
            "null"
        }

        is Float -> if (value.isFinite()) value.toString() else "null"
        else -> JSONObject.quote(value.toString())
    }

    fun sha256Hex(text: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(text.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

    fun computeChecksum(data: JSONObject): String = sha256Hex(canonicalJson(data))

    fun computeDataHash(data: JSONObject): String {
        val clone = JSONObject(data.toString())
        val tasks = clone.optJSONArray("scheduledTasks")
        if (tasks != null) {
            for (i in 0 until tasks.length()) {
                val t = tasks.optJSONObject(i) ?: continue
                t.remove("lastRunAtMs")
                t.remove("nextTriggerAtMs")
                t.remove("status")
                t.remove("lastError")
            }
        }
        return sha256Hex(canonicalJson(clone))
    }

    fun buildEnvelope(
        data: JSONObject,
        appVersion: String,
        reason: String,
        timestampMs: Long,
        platform: String = "android",
    ): JSONObject = JSONObject().apply {
        put("schemaVersion", SCHEMA_VERSION)
        put("format", BACKUP_FORMAT)
        put("appVersion", appVersion)
        put("platform", platform)
        put("createdAt", formatIsoUtc(timestampMs))
        put("createdAtMs", timestampMs)
        put("reason", reason)
        put("checksumSha256", computeChecksum(data))
        put("data", data)
    }

    fun evaluateAutoBackup(
        nowMs: Long,
        currentHash: String,
        lastBackupAtMs: Long,
        lastBackupHash: String,
        hasUserData: Boolean,
    ): String? {
        if (lastBackupAtMs <= 0L) {
            return if (hasUserData) REASON_AUTO_CHANGE_3D else null
        }
        val elapsed = (nowMs - lastBackupAtMs).coerceAtLeast(0L)
        if (elapsed >= MONTHLY_INTERVAL_MS) return REASON_AUTO_MONTHLY_30D
        if (elapsed >= CHANGE_INTERVAL_MS && currentHash != lastBackupHash) return REASON_AUTO_CHANGE_3D
        return null
    }

    /**
     * Given items paired with their timestamp (newest should be kept), returns the items to delete
     * so at most [maxBackups] remain (never returning any item matching [protectedId]).
     */
    fun <T> selectForDeletion(
        items: List<T>,
        maxBackups: Int = MAX_BACKUPS,
        idOf: (T) -> String,
        timestampOf: (T) -> Long,
        protectedId: String? = null,
    ): List<T> {
        val cap = maxBackups.coerceAtLeast(1)
        if (items.size <= cap) return emptyList()
        val sorted = items.sortedWith(compareByDescending<T> { timestampOf(it) }.thenByDescending { idOf(it) })
        val toDelete = mutableListOf<T>()
        var kept = 0
        for (item in sorted) {
            val id = idOf(item)
            if (protectedId != null && id == protectedId) {
                kept++
                continue
            }
            if (kept < cap) {
                kept++
            } else {
                toDelete.add(item)
            }
        }
        return toDelete
    }

    fun parseAndValidate(rawText: String): Pair<JSONObject, BackupPreview> {
        val payload = try {
            JSONObject(rawText)
        } catch (e: Exception) {
            throw ValidationException("Invalid JSON syntax: ${e.message}")
        }

        if (payload.has("format") && !payload.isNull("format")) {
            val fmt = payload.optString("format", "")
            if (fmt != BACKUP_FORMAT) {
                throw ValidationException("Unsupported backup format: $fmt")
            }
        }

        if (!payload.has("schemaVersion") || payload.isNull("schemaVersion")) {
            throw ValidationException("Missing required field: schemaVersion")
        }
        val rawVer = payload.get("schemaVersion")
        if (rawVer is Boolean || rawVer !is Number || rawVer.toDouble() != rawVer.toInt().toDouble()) {
            throw ValidationException("schemaVersion must be an integer.")
        }
        val schemaVer = rawVer.toInt()
        if (schemaVer < MIN_SUPPORTED_SCHEMA_VERSION || schemaVer > MAX_SUPPORTED_SCHEMA_VERSION) {
            throw ValidationException(
                "Unsupported schemaVersion $schemaVer (supported: $MIN_SUPPORTED_SCHEMA_VERSION..$MAX_SUPPORTED_SCHEMA_VERSION).",
            )
        }

        val data = payload.optJSONObject("data")
            ?: throw ValidationException("Missing or invalid 'data' object.")

        val warnings = mutableListOf<String>()
        fun countArray(key: String): Int {
            if (!data.has(key) || data.isNull(key)) return 0
            val arr = data.optJSONArray(key)
                ?: throw ValidationException("Field 'data.$key' must be a JSON array.")
            var valid = 0
            for (i in 0 until arr.length()) {
                if (arr.optJSONObject(i) != null) valid++
            }
            if (valid != arr.length()) {
                warnings.add("Ignored ${arr.length() - valid} invalid entries in $key.")
            }
            return valid
        }

        val desktopCount = countArray("desktopMacros")
        val phoneCount = countArray("phoneMacros")
        val voiceCount = countArray("voiceCommands")
        val taskCount = countArray("scheduledTasks")

        if (data.has("voiceScrollConfig") && !data.isNull("voiceScrollConfig") &&
            data.optJSONObject("voiceScrollConfig") == null
        ) {
            throw ValidationException("Field 'data.voiceScrollConfig' must be a JSON object.")
        }

        val settings = if (data.has("settings") && !data.isNull("settings")) {
            data.optJSONObject("settings")
                ?: throw ValidationException("Field 'data.settings' must be a JSON object.")
        } else {
            JSONObject()
        }
        val desktopSettings = settings.optJSONObject("desktop")
        val androidSettings = settings.optJSONObject("android")
        if (settings.has("desktop") && !settings.isNull("desktop") && desktopSettings == null) {
            throw ValidationException("Field 'data.settings.desktop' must be a JSON object.")
        }
        if (settings.has("android") && !settings.isNull("android") && androidSettings == null) {
            throw ValidationException("Field 'data.settings.android' must be a JSON object.")
        }

        val expectedSha = payload.optString("checksumSha256", "").trim().lowercase(Locale.US)
        val checksumValid: Boolean? = if (expectedSha.isNotEmpty()) {
            val actual = computeChecksum(data).lowercase(Locale.US)
            (actual == expectedSha).also { ok ->
                if (!ok) warnings.add("Checksum mismatch (file may have been edited manually).")
            }
        } else {
            null
        }

        val preview = BackupPreview(
            schemaVersion = schemaVer,
            appVersion = payload.optString("appVersion", ""),
            platform = payload.optString("platform", "unknown"),
            createdAt = payload.optString("createdAt", ""),
            reason = payload.optString("reason", REASON_MANUAL),
            desktopMacroCount = desktopCount,
            phoneMacroCount = phoneCount,
            voiceCommandCount = voiceCount,
            scheduledTaskCount = taskCount,
            hasVoiceScrollConfig = data.optJSONObject("voiceScrollConfig") != null,
            hasDesktopSettings = desktopSettings != null && desktopSettings.length() > 0,
            hasAndroidSettings = androidSettings != null && androidSettings.length() > 0,
            checksumValid = checksumValid,
            warnings = warnings,
        )
        return payload to preview
    }
}
