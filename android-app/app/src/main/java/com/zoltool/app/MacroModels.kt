package com.zoltool.app

import android.content.Context
import android.content.SharedPreferences
import android.graphics.Color
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.roundToLong

val MACRO_COLOR_PALETTE: List<String> = listOf(
    "#4F46E5",
    "#0891B2",
    "#059669",
    "#D97706",
    "#DC2626",
    "#7C3AED",
    "#DB2777",
    "#334155",
)

enum class ActionType(val wireValue: String, val labelRes: Int) {
    CLICK("CLICK", R.string.act_click),
    DOUBLE_CLICK("DOUBLE_CLICK", R.string.act_double_click),
    RIGHT_CLICK("RIGHT_CLICK", R.string.act_right_click),
    DRAG("DRAG", R.string.act_drag),
    WAIT("WAIT", R.string.act_wait),
    COPY_SELECTION("COPY_SELECTION", R.string.act_copy_selection),
    PASTE_TEXT("PASTE_TEXT", R.string.act_paste_text),
    TYPE_TEXT("TYPE_TEXT", R.string.act_type_text),
    HOTKEY("HOTKEY", R.string.act_hotkey),
    SCROLL("SCROLL", R.string.act_scroll);

    fun supportsCoordinates(): Boolean = this != WAIT

    fun supportsText(): Boolean = this == TYPE_TEXT || this == PASTE_TEXT || this == HOTKEY

    fun supportsScroll(): Boolean = this == SCROLL

    companion object {
        fun fromWire(value: String?): Pair<ActionType, String?> {
            return when (value?.trim()?.uppercase(Locale.US)) {
                "CLICK", "LEFT_CLICK" -> CLICK to null
                "DOUBLE_CLICK" -> DOUBLE_CLICK to null
                "RIGHT_CLICK" -> RIGHT_CLICK to null
                "DRAG" -> DRAG to null
                "WAIT", "DELAY", "SLEEP" -> WAIT to null
                "COPY_SELECTION", "COPY_PHONE", "COPY" -> COPY_SELECTION to null
                "PASTE_TEXT", "PASTE_CLIPBOARD", "PASTE_LAST_COPIED", "PASTE" -> PASTE_TEXT to null
                "TYPE_TEXT", "TYPE" -> TYPE_TEXT to null
                "HOTKEY", "KEY" -> HOTKEY to null
                "SCROLL" -> SCROLL to null
                // Graceful migration for legacy v1 Chrome extension macros.
                "OPEN_DETAILS" -> HOTKEY to "ctrl+tab"
                "BACK_TO_CALL" -> HOTKEY to "ctrl+shift+tab"
                else -> CLICK to null
            }
        }
    }
}

enum class ButtonMode(val wireValue: String) {
    SINGLE("single"),
    MACRO("macro");

    companion object {
        fun fromWire(value: String?): ButtonMode {
            return if (value.equals("macro", ignoreCase = true)) MACRO else SINGLE
        }
    }
}

data class MacroStep(
    val id: String = UUID.randomUUID().toString(),
    val type: ActionType = ActionType.CLICK,
    val x: Int = 0,
    val y: Int = 0,
    val text: String = "",
    val scrollDx: Int = 0,
    val scrollDy: Int = 300,
    val delayMs: Long = 0L,
    val label: String = "",
    val endX: Int = 0,
    val endY: Int = 0,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("type", type.wireValue)
        put("x", x)
        put("y", y)
        put("text", text)
        put("scrollDx", scrollDx)
        put("scrollDy", scrollDy)
        put("delayMs", delayMs.coerceAtLeast(0L))
        if (type == ActionType.DRAG) {
            put("endX", endX)
            put("endY", endY)
        }
        if (label.isNotBlank()) put("label", label)
    }

    companion object {
        fun fromJson(obj: JSONObject): MacroStep {
            val rawType = obj.optString("type").trim().uppercase(Locale.US)
            val (action, legacyHotkey) = ActionType.fromWire(rawType)
            val rawDelayMs = when {
                obj.has("delayMs") -> obj.optLong("delayMs", 0L)
                obj.has("delay_ms") -> obj.optLong("delay_ms", 0L)
                obj.has("delaySeconds") -> (obj.optDouble("delaySeconds", 0.0) * 1000.0).roundToLong()
                obj.has("delay_seconds") -> (obj.optDouble("delay_seconds", 0.0) * 1000.0).roundToLong()
                else -> 0L
            }
            var text = if (rawType == "PASTE_CLIPBOARD" || rawType == "PASTE_LAST_COPIED") {
                ""
            } else {
                obj.optString("text", "")
            }
            if (text.isBlank() && action == ActionType.HOTKEY) {
                val keysArr = obj.optJSONArray("keys")
                if (keysArr != null && keysArr.length() > 0) {
                    val parts = mutableListOf<String>()
                    for (i in 0 until keysArr.length()) {
                        val k = keysArr.optString(i).trim()
                        if (k.isNotEmpty()) parts.add(k)
                    }
                    text = parts.joinToString("+")
                } else if (!legacyHotkey.isNullOrBlank()) {
                    text = legacyHotkey
                }
            }
            return MacroStep(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                type = action,
                x = obj.optInt("x", 0),
                y = obj.optInt("y", 0),
                text = text,
                scrollDx = obj.optInt("scrollDx", obj.optInt("scroll_dx", obj.optInt("dx", 0))),
                scrollDy = obj.optInt("scrollDy", obj.optInt("scroll_dy", obj.optInt("dy", 0))),
                delayMs = rawDelayMs.coerceAtLeast(0L),
                label = obj.optString("label", ""),
                endX = obj.optInt("endX", obj.optInt("end_x", 0)),
                endY = obj.optInt("endY", obj.optInt("end_y", 0)),
            )
        }
    }
}

data class CustomMacro(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val colorHex: String = MACRO_COLOR_PALETTE.first(),
    val showOnOverlay: Boolean = true,
    val mode: ButtonMode = ButtonMode.SINGLE,
    val steps: List<MacroStep> = listOf(MacroStep()),
    val updatedAt: Long = System.currentTimeMillis(),
) {
    fun totalDelayMs(): Long = steps.sumOf { it.delayMs.coerceAtLeast(0L) }

    fun parsedColor(): Int {
        return try {
            Color.parseColor(if (colorHex.matches(Regex("^#[0-9a-fA-F]{6}$"))) colorHex else "#4F46E5")
        } catch (_: IllegalArgumentException) {
            Color.parseColor("#4F46E5")
        }
    }

    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("name", name)
        put("colorHex", colorHex)
        put("showOnOverlay", showOnOverlay)
        put("mode", if (mode == ButtonMode.MACRO || steps.size > 1) ButtonMode.MACRO.wireValue else ButtonMode.SINGLE.wireValue)
        put("updatedAt", updatedAt)
        val arr = JSONArray()
        steps.forEach { arr.put(it.toJson()) }
        put("steps", arr)
    }

    companion object {
        fun fromJson(obj: JSONObject): CustomMacro {
            val arr = obj.optJSONArray("steps") ?: JSONArray()
            val parsedSteps = mutableListOf<MacroStep>()
            for (i in 0 until arr.length()) {
                val item = arr.optJSONObject(i) ?: continue
                parsedSteps.add(MacroStep.fromJson(item))
            }
            val safeSteps = if (parsedSteps.isEmpty()) listOf(MacroStep()) else parsedSteps
            val mode = if (obj.has("mode")) {
                ButtonMode.fromWire(obj.optString("mode"))
            } else if (safeSteps.size > 1) {
                ButtonMode.MACRO
            } else {
                ButtonMode.SINGLE
            }
            return CustomMacro(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                name = obj.optString("name", "Macro").ifBlank { "Macro" },
                colorHex = obj.optString("colorHex", obj.optString("color_hex", "#4F46E5")).uppercase(Locale.US),
                showOnOverlay = obj.optBoolean("showOnOverlay", obj.optBoolean("show_on_overlay", true)),
                mode = mode,
                steps = safeSteps,
                updatedAt = obj.optLong("updatedAt", obj.optLong("updated_at", System.currentTimeMillis())),
            )
        }
    }
}

data class PickedCoordinate(
    val x: Int,
    val y: Int,
    val requestId: String?,
    val stepIndex: Int,
)

data class RecordingStatus(
    val requestId: String?,
    val state: String, // recording | picking | stopped | cancelled
    val stepCount: Int,
    val mode: String, // live | pick
    val message: String = "",
) {
    val isActive: Boolean get() = state == "recording" || state == "picking"
}

data class RecordedStepsResult(
    val requestId: String?,
    val mode: String,
    val steps: List<MacroStep>,
)

data class MacroExecutionStatus(
    val macroId: String,
    val name: String,
    val status: String, // running | completed | stopped | error
    val stepIndex: Int,
    val totalSteps: Int,
    val nextDelayMs: Long = 0L,
    val message: String = "",
) {
    val isRunning: Boolean get() = status == "running"
}

/** Splits a non-negative delay in milliseconds into (minutes, seconds). */
fun splitDelayMs(delayMs: Long): Pair<Int, Double> {
    val safe = delayMs.coerceAtLeast(0L)
    var minutes = (safe / 60_000L).toInt()
    val remMs = safe % 60_000L
    var seconds = (remMs / 100.0).roundToInt() / 10.0
    if (seconds >= 60.0) {
        minutes += 1
        seconds = 0.0
    }
    return minutes to seconds
}

/** Combines minutes and seconds into a non-negative integer millisecond delay. */
fun combineDelayMs(minutes: Int, seconds: Double): Long {
    val safeMin = minutes.coerceIn(0, 720)
    val safeSec = seconds.coerceIn(0.0, 3600.0)
    return ((safeMin * 60.0 + safeSec) * 1000.0).roundToLong().coerceAtLeast(0L)
}

fun formatSecondsField(seconds: Double): String {
    val safe = seconds.coerceAtLeast(0.0)
    return if (abs(safe - safe.roundToInt()) < 0.05) {
        safe.roundToInt().toString()
    } else {
        String.format(Locale.US, "%.1f", safe)
    }
}

/** Formats a millisecond duration as readable minutes & seconds (e.g. 0.5s, 15s, 1m 30s). */
fun formatDurationShort(ms: Long, context: Context? = null): String {
    val safe = ms.coerceAtLeast(0L)
    if (safe == 0L) {
        return context?.getString(R.string.dur_zero) ?: "0s"
    }
    val (minutes, seconds) = splitDelayMs(safe)
    val secStr = formatSecondsField(seconds)
    val hasSec = seconds >= 0.05
    return when {
        minutes > 0 && hasSec -> context?.getString(R.string.dur_min_sec, minutes, secStr) ?: "${minutes}m ${secStr}s"
        minutes > 0 -> context?.getString(R.string.dur_min, minutes) ?: "${minutes}m"
        else -> context?.getString(R.string.dur_sec, secStr) ?: "${secStr}s"
    }
}

object ZolToolPrefs {
    private const val PREFS_NAME = "zoltool_prefs"
    private const val KEY_PIN = "pairing_pin"
    private const val KEY_SENSITIVITY = "touchpad_sensitivity"
    private const val KEY_OVERLAY_X = "overlay_x"
    private const val KEY_OVERLAY_Y = "overlay_y"
    private const val KEY_BUBBLE_X = "overlay_bubble_x"
    private const val KEY_BUBBLE_Y = "overlay_bubble_y"
    private const val KEY_OVERLAY_MINIMIZED = "overlay_minimized"
    private const val KEY_OVERLAY_SHOW_TOUCHPAD = "overlay_show_touchpad"
    private const val KEY_LANGUAGE = "app_language"
    private const val KEY_THEME = "app_theme"
    private const val KEY_BT_ADDRESS = "bluetooth_device_address"
    private const val KEY_BT_NAME = "bluetooth_device_name"
    private const val KEY_LAST_UPDATE_DOWNLOAD_ID = "last_update_download_id"

    fun prefs(context: Context): SharedPreferences {
        return context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    }

    fun getPin(context: Context): String = prefs(context).getString(KEY_PIN, "") ?: ""
    fun setPin(context: Context, pin: String) = prefs(context).edit().putString(KEY_PIN, pin.trim()).apply()

    fun getSensitivity(context: Context): Float = prefs(context).getFloat(KEY_SENSITIVITY, 1.8f).coerceIn(0.5f, 4.0f)
    fun setSensitivity(context: Context, value: Float) = prefs(context).edit().putFloat(KEY_SENSITIVITY, value.coerceIn(0.5f, 4.0f)).apply()

    fun getOverlayX(context: Context): Int = prefs(context).getInt(KEY_OVERLAY_X, 24)
    fun getOverlayY(context: Context): Int = prefs(context).getInt(KEY_OVERLAY_Y, 180)
    fun setOverlayPosition(context: Context, x: Int, y: Int) {
        prefs(context).edit().putInt(KEY_OVERLAY_X, x).putInt(KEY_OVERLAY_Y, y).apply()
    }

    fun hasBubblePosition(context: Context): Boolean {
        val p = prefs(context)
        return p.contains(KEY_BUBBLE_X) && p.contains(KEY_BUBBLE_Y)
    }

    fun getBubbleX(context: Context): Int = prefs(context).getInt(KEY_BUBBLE_X, getOverlayX(context))
    fun getBubbleY(context: Context): Int = prefs(context).getInt(KEY_BUBBLE_Y, getOverlayY(context))
    fun setBubblePosition(context: Context, x: Int, y: Int) {
        prefs(context).edit().putInt(KEY_BUBBLE_X, x).putInt(KEY_BUBBLE_Y, y).apply()
    }

    fun getLastUpdateDownloadId(context: Context): Long = prefs(context).getLong(KEY_LAST_UPDATE_DOWNLOAD_ID, -1L)
    fun setLastUpdateDownloadId(context: Context, id: Long) {
        prefs(context).edit().putLong(KEY_LAST_UPDATE_DOWNLOAD_ID, id).apply()
    }

    fun isOverlayMinimized(context: Context): Boolean = prefs(context).getBoolean(KEY_OVERLAY_MINIMIZED, false)
    fun setOverlayMinimized(context: Context, minimized: Boolean) = prefs(context).edit().putBoolean(KEY_OVERLAY_MINIMIZED, minimized).apply()

    fun isOverlayTouchpadVisible(context: Context): Boolean = prefs(context).getBoolean(KEY_OVERLAY_SHOW_TOUCHPAD, true)
    fun setOverlayTouchpadVisible(context: Context, visible: Boolean) = prefs(context).edit().putBoolean(KEY_OVERLAY_SHOW_TOUCHPAD, visible).apply()

    fun getLanguage(context: Context): String? = prefs(context).getString(KEY_LANGUAGE, null)
    fun setLanguage(context: Context, lang: String) = prefs(context).edit().putString(KEY_LANGUAGE, lang).apply()

    fun getTheme(context: Context): String = prefs(context).getString(KEY_THEME, "system") ?: "system"
    fun setTheme(context: Context, theme: String) = prefs(context).edit().putString(KEY_THEME, theme).apply()

    fun getBluetoothAddress(context: Context): String = prefs(context).getString(KEY_BT_ADDRESS, "") ?: ""
    fun getBluetoothName(context: Context): String = prefs(context).getString(KEY_BT_NAME, "") ?: ""
    fun setBluetoothDevice(context: Context, name: String, address: String) {
        prefs(context).edit()
            .putString(KEY_BT_NAME, name.trim())
            .putString(KEY_BT_ADDRESS, address.trim().uppercase(Locale.US))
            .apply()
    }
}

object MacroStorage {
    private const val KEY_MACROS_JSON = "custom_macros_json"
    private val listeners = CopyOnWriteArraySet<() -> Unit>()

    fun addListener(listener: () -> Unit) {
        listeners.add(listener)
    }

    fun removeListener(listener: () -> Unit) {
        listeners.remove(listener)
    }

    private fun notifyChanged() {
        listeners.forEach { it.invoke() }
    }

    fun loadMacros(context: Context): MutableList<CustomMacro> {
        val raw = ZolToolPrefs.prefs(context).getString(KEY_MACROS_JSON, null) ?: return mutableListOf()
        return try {
            fromJsonArray(JSONArray(raw))
        } catch (_: Exception) {
            mutableListOf()
        }
    }

    fun getMacroById(context: Context, id: String): CustomMacro? {
        return loadMacros(context).firstOrNull { it.id == id }
    }

    fun saveMacros(context: Context, macros: List<CustomMacro>) {
        ZolToolPrefs.prefs(context).edit()
            .putString(KEY_MACROS_JSON, toJsonArray(macros).toString())
            .apply()
        notifyChanged()
    }

    fun upsertMacro(context: Context, macro: CustomMacro): List<CustomMacro> {
        val list = loadMacros(context)
        val idx = list.indexOfFirst { it.id == macro.id }
        val updated = macro.copy(updatedAt = System.currentTimeMillis())
        if (idx >= 0) {
            list[idx] = updated
        } else {
            list.add(updated)
        }
        saveMacros(context, list)
        return list
    }

    fun deleteMacro(context: Context, id: String): List<CustomMacro> {
        val list = loadMacros(context)
        list.removeAll { it.id == id }
        saveMacros(context, list)
        return list
    }

    fun duplicateMacro(context: Context, id: String): List<CustomMacro> {
        val list = loadMacros(context)
        val idx = list.indexOfFirst { it.id == id }
        if (idx >= 0) {
            val orig = list[idx]
            val copy = orig.copy(
                id = UUID.randomUUID().toString(),
                name = "${orig.name} (2)",
                steps = orig.steps.map { it.copy(id = UUID.randomUUID().toString()) },
                updatedAt = System.currentTimeMillis(),
            )
            list.add(idx + 1, copy)
            saveMacros(context, list)
        }
        return list
    }

    fun moveMacro(context: Context, fromIndex: Int, toIndex: Int): List<CustomMacro> {
        val list = loadMacros(context)
        if (fromIndex in list.indices && toIndex in list.indices && fromIndex != toIndex) {
            val item = list.removeAt(fromIndex)
            list.add(toIndex, item)
            saveMacros(context, list)
        }
        return list
    }

    /**
     * Applies an incoming SYNC_MACROS payload from ZolTool Desktop.
     * - `merge`: Last-Write-Wins merge by ID using `updatedAt`, preserving unmatched items.
     *            Returns `shouldReplyReplace = true` so the peer converges.
     * - `replace`: Authoritative overwrite (no echo back, avoiding sync loops).
     */
    fun applyRemoteSync(
        context: Context,
        array: JSONArray,
        mode: String = "replace",
    ): Pair<List<CustomMacro>, Boolean> {
        val incoming = fromJsonArray(array)
        return if (mode.equals("merge", ignoreCase = true)) {
            val merged = mergeMacros(loadMacros(context), incoming)
            saveMacros(context, merged)
            merged to true
        } else {
            saveMacros(context, incoming)
            incoming to false
        }
    }

    fun mergeMacros(local: List<CustomMacro>, remote: List<CustomMacro>): List<CustomMacro> {
        val byId = LinkedHashMap<String, CustomMacro>()
        for (item in local) {
            byId[item.id] = item
        }
        for (item in remote) {
            val existing = byId[item.id]
            if (existing == null || item.updatedAt > existing.updatedAt) {
                byId[item.id] = item
            }
        }
        return byId.values.toList()
    }

    fun toJsonArray(macros: List<CustomMacro>): JSONArray {
        val arr = JSONArray()
        macros.forEach { arr.put(it.toJson()) }
        return arr
    }

    fun fromJsonArray(array: JSONArray): MutableList<CustomMacro> {
        val list = mutableListOf<CustomMacro>()
        for (i in 0 until array.length()) {
            val obj = array.optJSONObject(i) ?: continue
            list.add(CustomMacro.fromJson(obj))
        }
        return list
    }
}
