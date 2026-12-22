package com.zoltool.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** Local-only text snippets. A tap sends the full text to the connected computer. */
data class KeyboardShortcut(val label: String, val text: String)

object KeyboardShortcuts {
    private const val KEY = "overlay_keyboard_shortcuts_v1"
    const val MAX_ITEMS = 12
    const val MAX_LABEL = 16
    const val MAX_TEXT = 500

    fun valid(label: String, text: String): Boolean =
        label.trim().isNotEmpty() && label.trim().length <= MAX_LABEL &&
            text.isNotBlank() && text.length <= MAX_TEXT

    fun load(context: Context): List<KeyboardShortcut> {
        val raw = ZolToolPrefs.prefs(context).getString(KEY, "[]") ?: "[]"
        return try {
            val array = JSONArray(raw)
            (0 until minOf(array.length(), MAX_ITEMS)).mapNotNull { index ->
                val item = array.optJSONObject(index) ?: return@mapNotNull null
                val label = item.optString("label", "").trim()
                val text = item.optString("text", "")
                if (valid(label, text)) KeyboardShortcut(label, text) else null
            }
        } catch (_: Exception) { emptyList() }
    }

    fun save(context: Context, items: List<KeyboardShortcut>) {
        val array = JSONArray()
        items.take(MAX_ITEMS).filter { valid(it.label, it.text) }.forEach {
            array.put(JSONObject().put("label", it.label.trim()).put("text", it.text))
        }
        ZolToolPrefs.prefs(context).edit().putString(KEY, array.toString()).apply()
    }
}
