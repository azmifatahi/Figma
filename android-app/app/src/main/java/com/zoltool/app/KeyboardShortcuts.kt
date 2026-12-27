package com.zoltool.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** Text snippets stored on the phone and optionally included in backups. */
data class KeyboardShortcut(val label: String, val text: String)

object KeyboardShortcuts {
    const val KEY = "overlay_keyboard_shortcuts_v1"
    const val MAX_ITEMS = 12
    const val MAX_LABEL = 16
    // Bounds one JSON message below the desktop transport limit, even with escaping.
    const val MAX_TEXT = 32768

    fun valid(label: String, text: String): Boolean =
        label.trim().isNotEmpty() && label.trim().length <= MAX_LABEL &&
            text.isNotBlank() && text.length <= MAX_TEXT

    fun load(context: Context): List<KeyboardShortcut> {
        val raw = ZolToolPrefs.prefs(context).getString(KEY, "[]") ?: "[]"
        return try { fromJson(JSONArray(raw)) } catch (_: Exception) { emptyList() }
    }

    fun fromJson(array: JSONArray): List<KeyboardShortcut> =
        (0 until minOf(array.length(), MAX_ITEMS)).mapNotNull { index ->
            val item = array.optJSONObject(index) ?: return@mapNotNull null
            val label = item.optString("label", "").trim()
            val text = item.optString("text", "")
            if (valid(label, text)) KeyboardShortcut(label, text) else null
        }

    fun toJson(items: List<KeyboardShortcut>): JSONArray = JSONArray().apply {
        items.take(MAX_ITEMS).filter { valid(it.label, it.text) }.forEach {
            put(JSONObject().put("label", it.label.trim()).put("text", it.text))
        }
    }

    // Merge by label; incoming definitions update matching buttons, up to the UI limit.
    fun merge(existing: List<KeyboardShortcut>, incoming: List<KeyboardShortcut>): List<KeyboardShortcut> {
        val merged = existing.filter { valid(it.label, it.text) }.associateBy { it.label.trim() }.toMutableMap()
        incoming.filter { valid(it.label, it.text) }.forEach { item ->
            val label = item.label.trim()
            if (merged.containsKey(label) || merged.size < MAX_ITEMS) merged[label] = item.copy(label = label)
        }
        return merged.values.take(MAX_ITEMS)
    }

    fun save(context: Context, items: List<KeyboardShortcut>) {
        ZolToolPrefs.prefs(context).edit().putString(KEY, toJson(items).toString()).apply()
    }
}
