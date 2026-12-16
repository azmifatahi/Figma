package com.zoltool.proautomation

import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArraySet

/**
 * Isolated persistence for "Smart Automation (Pro)" stored strictly inside
 * `zoltool_pro_automation_prefs` so core `zoltool_prefs` (`custom_macros_json`)
 * is never modified or corrupted.
 */
object ProAutomationStorage {
    private const val PREFS_NAME = "zoltool_pro_automation_prefs"
    private const val KEY_GESTURE_MACROS = "local_gesture_macros_json"
    private const val KEY_VOICE_SCROLL = "voice_scroll_config_json"
    private const val KEY_VOICE_COMMANDS = "voice_commands_json"
    private const val KEY_SCHEDULED_TASKS = "scheduled_tasks_json"
    private const val KEY_ACCESSIBILITY_DISCLOSED = "accessibility_disclosed"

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

    private fun prefs(context: Context): SharedPreferences =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun hasAcceptedAccessibilityDisclosure(context: Context): Boolean =
        prefs(context).getBoolean(KEY_ACCESSIBILITY_DISCLOSED, false)

    fun setAcceptedAccessibilityDisclosure(context: Context, accepted: Boolean) {
        prefs(context).edit().putBoolean(KEY_ACCESSIBILITY_DISCLOSED, accepted).apply()
    }

    // --- Local Gesture Macros ---

    fun loadGestureMacros(context: Context): MutableList<LocalGestureMacro> {
        val raw = prefs(context).getString(KEY_GESTURE_MACROS, null) ?: return mutableListOf()
        return parseGestureMacros(raw)
    }

    fun parseGestureMacros(rawJson: String): MutableList<LocalGestureMacro> = try {
        val arr = JSONArray(rawJson)
        val out = mutableListOf<LocalGestureMacro>()
        for (i in 0 until arr.length()) {
            arr.optJSONObject(i)?.let { out.add(LocalGestureMacro.fromJson(it)) }
        }
        out
    } catch (_: Exception) {
        mutableListOf()
    }

    fun getGestureMacroById(context: Context, id: String): LocalGestureMacro? =
        loadGestureMacros(context).firstOrNull { it.id == id }

    fun saveGestureMacros(context: Context, macros: List<LocalGestureMacro>) {
        val arr = JSONArray()
        macros.forEach { arr.put(it.toJson()) }
        prefs(context).edit().putString(KEY_GESTURE_MACROS, arr.toString()).apply()
        notifyChanged()
    }

    fun upsertGestureMacro(context: Context, macro: LocalGestureMacro): List<LocalGestureMacro> {
        val list = loadGestureMacros(context)
        val updated = macro.copy(updatedAt = System.currentTimeMillis())
        val idx = list.indexOfFirst { it.id == updated.id }
        if (idx >= 0) list[idx] = updated else list.add(updated)
        saveGestureMacros(context, list)
        return list
    }

    fun deleteGestureMacro(context: Context, id: String): List<LocalGestureMacro> {
        val list = loadGestureMacros(context)
        list.removeAll { it.id == id }
        saveGestureMacros(context, list)
        return list
    }

    // --- Voice Scroll Config ---

    fun loadVoiceScrollConfig(context: Context): VoiceScrollConfig {
        val raw = prefs(context).getString(KEY_VOICE_SCROLL, null) ?: return VoiceScrollConfig()
        return try {
            VoiceScrollConfig.fromJson(JSONObject(raw))
        } catch (_: Exception) {
            VoiceScrollConfig()
        }
    }

    fun saveVoiceScrollConfig(context: Context, config: VoiceScrollConfig) {
        prefs(context).edit().putString(KEY_VOICE_SCROLL, config.toJson().toString()).apply()
        notifyChanged()
    }

    // --- Voice Commands ---

    fun loadVoiceCommands(context: Context): MutableList<VoiceCommand> {
        val raw = prefs(context).getString(KEY_VOICE_COMMANDS, null) ?: return mutableListOf()
        return try {
            val arr = JSONArray(raw)
            val out = mutableListOf<VoiceCommand>()
            for (i in 0 until arr.length()) {
                arr.optJSONObject(i)?.let { out.add(VoiceCommand.fromJson(it)) }
            }
            out
        } catch (_: Exception) {
            mutableListOf()
        }
    }

    fun saveVoiceCommands(context: Context, commands: List<VoiceCommand>) {
        val arr = JSONArray()
        commands.forEach { arr.put(it.toJson()) }
        prefs(context).edit().putString(KEY_VOICE_COMMANDS, arr.toString()).apply()
        notifyChanged()
    }

    fun upsertVoiceCommand(context: Context, command: VoiceCommand): List<VoiceCommand> {
        val list = loadVoiceCommands(context)
        val updated = command.copy(updatedAt = System.currentTimeMillis())
        val idx = list.indexOfFirst { it.id == updated.id }
        if (idx >= 0) list[idx] = updated else list.add(updated)
        saveVoiceCommands(context, list)
        return list
    }

    fun deleteVoiceCommand(context: Context, id: String): List<VoiceCommand> {
        val list = loadVoiceCommands(context)
        list.removeAll { it.id == id }
        saveVoiceCommands(context, list)
        return list
    }

    // --- Scheduled Tasks ---

    fun loadScheduledTasks(context: Context): MutableList<ScheduledTask> {
        val raw = prefs(context).getString(KEY_SCHEDULED_TASKS, null) ?: return mutableListOf()
        return try {
            val arr = JSONArray(raw)
            val out = mutableListOf<ScheduledTask>()
            for (i in 0 until arr.length()) {
                arr.optJSONObject(i)?.let { out.add(ScheduledTask.fromJson(it)) }
            }
            out
        } catch (_: Exception) {
            mutableListOf()
        }
    }

    fun getScheduledTaskById(context: Context, id: String): ScheduledTask? =
        loadScheduledTasks(context).firstOrNull { it.id == id }

    fun saveScheduledTasks(context: Context, tasks: List<ScheduledTask>) {
        val arr = JSONArray()
        tasks.forEach { arr.put(it.toJson()) }
        prefs(context).edit().putString(KEY_SCHEDULED_TASKS, arr.toString()).apply()
        notifyChanged()
    }

    fun upsertScheduledTask(context: Context, task: ScheduledTask): List<ScheduledTask> {
        val list = loadScheduledTasks(context)
        val updated = task.copy(updatedAt = System.currentTimeMillis())
        val idx = list.indexOfFirst { it.id == updated.id }
        if (idx >= 0) list[idx] = updated else list.add(updated)
        saveScheduledTasks(context, list)
        return list
    }

    fun deleteScheduledTask(context: Context, id: String): List<ScheduledTask> {
        val list = loadScheduledTasks(context)
        list.removeAll { it.id == id }
        saveScheduledTasks(context, list)
        return list
    }

    // --- Merge helpers for JSON backup import ---

    fun mergeGestureMacros(local: List<LocalGestureMacro>, incoming: List<LocalGestureMacro>): List<LocalGestureMacro> {
        val map = LinkedHashMap<String, LocalGestureMacro>()
        local.forEach { map[it.id] = it }
        incoming.forEach { item ->
            val cur = map[item.id]
            if (cur == null || item.updatedAt > cur.updatedAt) map[item.id] = item
        }
        return map.values.toList()
    }

    fun mergeVoiceCommands(local: List<VoiceCommand>, incoming: List<VoiceCommand>): List<VoiceCommand> {
        val map = LinkedHashMap<String, VoiceCommand>()
        local.forEach { map[it.id] = it }
        incoming.forEach { item ->
            val cur = map[item.id]
            if (cur == null || item.updatedAt > cur.updatedAt) map[item.id] = item
        }
        return map.values.toList()
    }

    fun mergeScheduledTasks(local: List<ScheduledTask>, incoming: List<ScheduledTask>): List<ScheduledTask> {
        val map = LinkedHashMap<String, ScheduledTask>()
        local.forEach { map[it.id] = it }
        incoming.forEach { item ->
            val cur = map[item.id]
            if (cur == null || item.updatedAt > cur.updatedAt) map[item.id] = item
        }
        return map.values.toList()
    }

    fun hasAnyProData(context: Context): Boolean =
        loadGestureMacros(context).isNotEmpty() ||
            loadVoiceCommands(context).isNotEmpty() ||
            loadScheduledTasks(context).isNotEmpty()
}
