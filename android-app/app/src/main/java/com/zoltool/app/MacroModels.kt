package com.zoltool.app

import android.content.Context
import android.content.SharedPreferences
import android.graphics.Color
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet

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
    PASTE_CLIPBOARD("PASTE_CLIPBOARD", R.string.act_paste_clipboard),
    SCROLL("SCROLL", R.string.act_scroll),
    TYPE_TEXT("TYPE_TEXT", R.string.act_type_text),
    COPY_PHONE("COPY_PHONE", R.string.act_copy_phone),
    OPEN_DETAILS("OPEN_DETAILS", R.string.act_open_details),
    BACK_TO_CALL("BACK_TO_CALL", R.string.act_back_to_call);

    fun supportsCoordinates(): Boolean = when (this) {
        CLICK, DOUBLE_CLICK, RIGHT_CLICK, PASTE_CLIPBOARD, TYPE_TEXT -> true
        SCROLL, COPY_PHONE, OPEN_DETAILS, BACK_TO_CALL -> false
    }

    fun supportsText(): Boolean = this == TYPE_TEXT || this == PASTE_CLIPBOARD

    fun supportsScroll(): Boolean = this == SCROLL

    companion object {
        fun fromWire(value: String?): ActionType {
            val normalized = value?.trim()?.uppercase(Locale.US) ?: return CLICK
            return entries.firstOrNull { it.wireValue == normalized } ?: CLICK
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

enum class ConnectionMode(val key: String) {
    WIFI("wifi"),
    BLUETOOTH("bluetooth");

    companion object {
        fun fromKey(value: String?): ConnectionMode {
            return if (value.equals("bluetooth", ignoreCase = true)) BLUETOOTH else WIFI
        }
    }
}

data class MacroStep(
    val id: String = UUID.randomUUID().toString(),
    val type: ActionType = ActionType.CLICK,
    val x: Int = 0,
    val y: Int = 0,
    val selector: String = "",
    val text: String = "",
    val scrollDx: Int = 0,
    val scrollDy: Int = 300,
    val delayMs: Long = 0L,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("type", type.wireValue)
        put("x", x)
        put("y", y)
        put("selector", selector)
        put("text", text)
        put("scrollDx", scrollDx)
        put("scrollDy", scrollDy)
        put("delayMs", delayMs.coerceAtLeast(0L))
    }

    companion object {
        fun fromJson(obj: JSONObject): MacroStep {
            val rawDelayMs = if (obj.has("delayMs")) {
                obj.optLong("delayMs", 0L)
            } else {
                (obj.optDouble("delaySeconds", 0.0) * 1000.0).toLong()
            }
            return MacroStep(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString() },
                type = ActionType.fromWire(obj.optString("type")),
                x = obj.optInt("x", 0),
                y = obj.optInt("y", 0),
                selector = obj.optString("selector", ""),
                text = obj.optString("text", ""),
                scrollDx = obj.optInt("scrollDx", obj.optInt("dx", 0)),
                scrollDy = obj.optInt("scrollDy", obj.optInt("dy", 300)),
                delayMs = rawDelayMs.coerceAtLeast(0L),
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
        put("mode", mode.wireValue)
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
                name = obj.optString("name", "Macro"),
                colorHex = obj.optString("colorHex", "#4F46E5"),
                showOnOverlay = obj.optBoolean("showOnOverlay", true),
                mode = mode,
                steps = safeSteps,
                updatedAt = obj.optLong("updatedAt", System.currentTimeMillis()),
            )
        }
    }
}

data class PickedCoordinate(
    val x: Int,
    val y: Int,
    val selector: String,
    val tagName: String,
    val textPreview: String,
    val requestId: String?,
    val stepIndex: Int,
)

data class MacroExecutionStatus(
    val macroId: String,
    val name: String,
    val status: String, // running | completed | stopped | error
    val stepIndex: Int,
    val totalSteps: Int,
    val message: String = "",
) {
    val isRunning: Boolean get() = status == "running"
}

fun formatDurationShort(ms: Long): String {
    val safe = ms.coerceAtLeast(0L)
    val seconds = safe / 1000.0
    return if (safe % 1000L == 0L) {
        String.format(Locale.US, "%ds", safe / 1000L)
    } else {
        String.format(Locale.US, "%.1fs", seconds)
    }
}

object ZolToolPrefs {
    private const val PREFS_NAME = "zoltool_prefs"
    private const val KEY_BRIDGE_URL = "bridge_url"
    private const val KEY_PIN = "pairing_pin"
    private const val KEY_SENSITIVITY = "touchpad_sensitivity"
    private const val KEY_OVERLAY_X = "overlay_x"
    private const val KEY_OVERLAY_Y = "overlay_y"
    private const val KEY_OVERLAY_MINIMIZED = "overlay_minimized"
    private const val KEY_OVERLAY_SHOW_TOUCHPAD = "overlay_show_touchpad"
    private const val KEY_LANGUAGE = "app_language"
    private const val KEY_THEME = "app_theme"
    private const val KEY_CONNECTION_MODE = "connection_mode"
    private const val KEY_BT_ADDRESS = "bluetooth_device_address"
    private const val KEY_BT_NAME = "bluetooth_device_name"

    fun prefs(context: Context): SharedPreferences {
        return context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    }

    fun getBridgeUrl(context: Context): String = prefs(context).getString(KEY_BRIDGE_URL, "ws://192.168.1.100:8765") ?: "ws://192.168.1.100:8765"
    fun setBridgeUrl(context: Context, url: String) = prefs(context).edit().putString(KEY_BRIDGE_URL, url.trim()).apply()

    fun getPin(context: Context): String = prefs(context).getString(KEY_PIN, "") ?: ""
    fun setPin(context: Context, pin: String) = prefs(context).edit().putString(KEY_PIN, pin.trim()).apply()

    fun getSensitivity(context: Context): Float = prefs(context).getFloat(KEY_SENSITIVITY, 1.8f).coerceIn(0.5f, 4.0f)
    fun setSensitivity(context: Context, value: Float) = prefs(context).edit().putFloat(KEY_SENSITIVITY, value.coerceIn(0.5f, 4.0f)).apply()

    fun getOverlayX(context: Context): Int = prefs(context).getInt(KEY_OVERLAY_X, 24)
    fun getOverlayY(context: Context): Int = prefs(context).getInt(KEY_OVERLAY_Y, 180)
    fun setOverlayPosition(context: Context, x: Int, y: Int) {
        prefs(context).edit().putInt(KEY_OVERLAY_X, x).putInt(KEY_OVERLAY_Y, y).apply()
    }

    fun isOverlayMinimized(context: Context): Boolean = prefs(context).getBoolean(KEY_OVERLAY_MINIMIZED, false)
    fun setOverlayMinimized(context: Context, minimized: Boolean) = prefs(context).edit().putBoolean(KEY_OVERLAY_MINIMIZED, minimized).apply()

    fun isOverlayTouchpadVisible(context: Context): Boolean = prefs(context).getBoolean(KEY_OVERLAY_SHOW_TOUCHPAD, true)
    fun setOverlayTouchpadVisible(context: Context, visible: Boolean) = prefs(context).edit().putBoolean(KEY_OVERLAY_SHOW_TOUCHPAD, visible).apply()

    fun getLanguage(context: Context): String? = prefs(context).getString(KEY_LANGUAGE, null)
    fun setLanguage(context: Context, lang: String) = prefs(context).edit().putString(KEY_LANGUAGE, lang).apply()

    fun getTheme(context: Context): String = prefs(context).getString(KEY_THEME, "system") ?: "system"
    fun setTheme(context: Context, theme: String) = prefs(context).edit().putString(KEY_THEME, theme).apply()

    fun getConnectionMode(context: Context): ConnectionMode = ConnectionMode.fromKey(prefs(context).getString(KEY_CONNECTION_MODE, "wifi"))
    fun setConnectionMode(context: Context, mode: ConnectionMode) = prefs(context).edit().putString(KEY_CONNECTION_MODE, mode.key).apply()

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
