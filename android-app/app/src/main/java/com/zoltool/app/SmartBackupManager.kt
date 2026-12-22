package com.zoltool.app

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.zoltool.proautomation.LocalGestureMacro
import com.zoltool.proautomation.ProAutomationStorage
import com.zoltool.proautomation.ScheduledTask
import com.zoltool.proautomation.TaskScheduler
import com.zoltool.proautomation.VoiceCommand
import com.zoltool.proautomation.VoiceScrollConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.Locale
import java.util.concurrent.TimeUnit

/**
 * Android Scoped-Storage-compliant Smart Backup manager.
 *
 * - API 29+: stores backups in `Documents/ZolTool/Backups/` via `MediaStore.Files` (no storage permission required),
 *   falling back seamlessly to `getExternalFilesDir(DIRECTORY_DOCUMENTS)/ZolTool/Backups` if an OEM denies MediaStore.
 * - API 26–28: writes to `Documents/ZolTool/Backups/` when writable, otherwise app-scoped Documents folder.
 * - Enforces 5-backup retention (`SmartBackupCore.MAX_BACKUPS`).
 * - Always creates a pre-import safety backup before restoring or importing JSON.
 */
object SmartBackupManager {
    private const val META_PREFS = "zoltool_backup_meta"
    private const val KEY_LAST_AT = "last_backup_at_ms"
    private const val KEY_LAST_HASH = "last_backup_hash"
    private const val KEY_LAST_NAME = "last_backup_name"
    private const val KEY_LAST_REASON = "last_backup_reason"
    private const val KEY_DESKTOP_SETTINGS_VAULT = "desktop_settings_vault_json"

    private const val RELATIVE_FOLDER = "Documents/ZolTool/Backups/"

    data class BackupMeta(
        val lastBackupAtMs: Long = 0L,
        val lastBackupHash: String = "",
        val lastBackupName: String = "",
        val lastBackupReason: String = "",
    )

    data class BackupEntry(
        val id: String,
        val name: String,
        val sizeBytes: Long,
        val createdAtMs: Long,
        val reason: String,
        val mediaUri: Uri? = null,
        val filePath: String? = null,
    )

    enum class ImportMode { MERGE, REPLACE }

    data class ImportResult(
        val mode: ImportMode,
        val safetyBackupName: String,
        val preview: SmartBackupCore.BackupPreview,
        val settingsApplied: Boolean,
        val desktopMacrosApplied: Boolean = false,
        val desktopMacrosSkippedDisconnected: Boolean = false,
    )

    fun displayFolderPath(): String = "Documents/ZolTool/Backups/"

    private fun metaPrefs(context: Context) =
        context.applicationContext.getSharedPreferences(META_PREFS, Context.MODE_PRIVATE)

    fun loadMeta(context: Context): BackupMeta {
        val p = metaPrefs(context)
        return BackupMeta(
            lastBackupAtMs = p.getLong(KEY_LAST_AT, 0L),
            lastBackupHash = p.getString(KEY_LAST_HASH, "") ?: "",
            lastBackupName = p.getString(KEY_LAST_NAME, "") ?: "",
            lastBackupReason = p.getString(KEY_LAST_REASON, "") ?: "",
        )
    }

    private fun saveMeta(context: Context, meta: BackupMeta) {
        metaPrefs(context).edit()
            .putLong(KEY_LAST_AT, meta.lastBackupAtMs)
            .putString(KEY_LAST_HASH, meta.lastBackupHash)
            .putString(KEY_LAST_NAME, meta.lastBackupName)
            .putString(KEY_LAST_REASON, meta.lastBackupReason)
            .apply()
    }

    private fun fallbackDir(context: Context): File {
        val base = context.applicationContext.getExternalFilesDir(Environment.DIRECTORY_DOCUMENTS)
            ?: File(context.applicationContext.filesDir, "Documents")
        return File(base, "ZolTool/Backups")
    }

    @Suppress("DEPRECATION")
    private fun legacyPublicDir(): File {
        val docs = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS)
        return File(docs, "ZolTool/Backups")
    }

    fun buildBackupData(context: Context): Pair<JSONObject, Boolean> {
        val desktopMacros = MacroStorage.loadMacros(context)
        val phoneMacros = ProAutomationStorage.loadGestureMacros(context)
        val voiceCommands = ProAutomationStorage.loadVoiceCommands(context)
        val voiceScroll = ProAutomationStorage.loadVoiceScrollConfig(context)
        val tasks = ProAutomationStorage.loadScheduledTasks(context)

        val desktopArr = JSONArray().apply { desktopMacros.forEach { put(it.toJson()) } }
        val phoneArr = JSONArray().apply { phoneMacros.forEach { put(it.toJson()) } }
        val voiceArr = JSONArray().apply { voiceCommands.forEach { put(it.toJson()) } }
        val taskArr = JSONArray().apply { tasks.forEach { put(it.toJson()) } }

        val androidSettings = JSONObject().apply {
            put("language", ZolToolPrefs.getLanguage(context) ?: ThemeAndLocaleHelper.getSavedLanguage(context))
            put("theme", ZolToolPrefs.getTheme(context))
            put("sensitivity", ZolToolPrefs.getSensitivity(context).toDouble())
            put("overlayShowTouchpad", ZolToolPrefs.isOverlayTouchpadVisible(context))
            put("overlayMinimized", ZolToolPrefs.isOverlayMinimized(context))
            put("keyboardShortcuts", KeyboardShortcuts.toJson(KeyboardShortcuts.load(context)))
        }
        val settingsObj = JSONObject().apply {
            put("android", androidSettings)
            val savedDesktop = metaPrefs(context).getString(KEY_DESKTOP_SETTINGS_VAULT, null)
            if (!savedDesktop.isNullOrBlank()) {
                try {
                    put("desktop", JSONObject(savedDesktop))
                } catch (_: Exception) {
                }
            }
        }

        val data = JSONObject().apply {
            put("desktopMacros", desktopArr)
            put("phoneMacros", phoneArr)
            put("voiceCommands", voiceArr)
            put("voiceScrollConfig", voiceScroll.toJson())
            put("scheduledTasks", taskArr)
            put("settings", settingsObj)
        }
        val hasUserData = desktopMacros.isNotEmpty() ||
            phoneMacros.isNotEmpty() ||
            voiceCommands.isNotEmpty() ||
            tasks.isNotEmpty() || KeyboardShortcuts.load(context).isNotEmpty()
        return data to hasUserData
    }

    fun buildExportJson(context: Context, reason: String = SmartBackupCore.REASON_EXPORT): String {
        val (data, _) = buildBackupData(context)
        val env = SmartBackupCore.buildEnvelope(
            data = data,
            appVersion = BuildConfig.VERSION_NAME,
            reason = reason,
            timestampMs = System.currentTimeMillis(),
            platform = "android",
        )
        return env.toString(2) + "\n"
    }

    fun createShareableExportUri(context: Context): Uri {
        val dir = File(context.applicationContext.cacheDir, "shared_backups").apply { mkdirs() }
        // Clean older temp share exports.
        dir.listFiles()?.sortedByDescending { it.lastModified() }?.drop(2)?.forEach { it.delete() }
        val name = SmartBackupCore.formatFileStamp(System.currentTimeMillis(), isSafety = false)
            .replace(SmartBackupCore.BACKUP_PREFIX, "zoltool-export-")
        val out = File(dir, name)
        out.writeText(buildExportJson(context, SmartBackupCore.REASON_EXPORT), Charsets.UTF_8)
        return FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", out)
    }

    fun writeExportToUri(context: Context, uri: Uri) {
        val content = buildExportJson(context, SmartBackupCore.REASON_EXPORT)
        context.contentResolver.openOutputStream(uri, "wt")?.use { stream ->
            stream.write(content.toByteArray(Charsets.UTF_8))
            stream.flush()
        } ?: throw IOException("Unable to open destination file for writing.")
    }

    @Synchronized
    fun createBackup(
        context: Context,
        reason: String = SmartBackupCore.REASON_MANUAL,
        updateMeta: Boolean = true,
    ): BackupEntry {
        val appCtx = context.applicationContext
        val now = System.currentTimeMillis()
        val isSafety = reason == SmartBackupCore.REASON_PRE_IMPORT_SAFETY
        val (data, _) = buildBackupData(appCtx)
        val dataHash = SmartBackupCore.computeDataHash(data)
        val envelope = SmartBackupCore.buildEnvelope(
            data = data,
            appVersion = BuildConfig.VERSION_NAME,
            reason = reason,
            timestampMs = now,
            platform = "android",
        )
        val text = envelope.toString(2) + "\n"
        val bytes = text.toByteArray(Charsets.UTF_8)
        val baseName = SmartBackupCore.formatFileStamp(now, isSafety = isSafety)
        val existingNames = listBackups(appCtx).map { it.name }.toSet()
        val finalName = if (baseName !in existingNames) {
            baseName
        } else {
            val stem = baseName.removeSuffix(".json")
            "$stem-${String.format(Locale.US, "%03d", (now % 1000L).toInt())}.json"
        }

        val entry = saveBytes(appCtx, finalName, bytes, now, reason)
        enforceRetention(appCtx, protectedId = entry.id)

        if (updateMeta && !isSafety) {
            saveMeta(
                appCtx,
                BackupMeta(
                    lastBackupAtMs = now,
                    lastBackupHash = dataHash,
                    lastBackupName = entry.name,
                    lastBackupReason = reason,
                ),
            )
        }
        return entry
    }

    fun runAutoBackupIfDue(context: Context): BackupEntry? {
        val appCtx = context.applicationContext
        val now = System.currentTimeMillis()
        val meta = loadMeta(appCtx)
        val (data, hasData) = buildBackupData(appCtx)
        val currentHash = SmartBackupCore.computeDataHash(data)
        val reason = SmartBackupCore.evaluateAutoBackup(
            nowMs = now,
            currentHash = currentHash,
            lastBackupAtMs = meta.lastBackupAtMs,
            lastBackupHash = meta.lastBackupHash,
            hasUserData = hasData,
        ) ?: return null
        return createBackup(appCtx, reason = reason, updateMeta = true)
    }

    private fun saveBytes(
        context: Context,
        fileName: String,
        bytes: ByteArray,
        timestampMs: Long,
        reason: String,
    ): BackupEntry {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            try {
                val resolver = context.contentResolver
                val collection = MediaStore.Files.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                val values = ContentValues().apply {
                    put(MediaStore.MediaColumns.DISPLAY_NAME, fileName)
                    put(MediaStore.MediaColumns.MIME_TYPE, "application/json")
                    put(MediaStore.MediaColumns.RELATIVE_PATH, RELATIVE_FOLDER)
                    put(MediaStore.MediaColumns.IS_PENDING, 1)
                }
                val uri = resolver.insert(collection, values)
                if (uri != null) {
                    try {
                        resolver.openOutputStream(uri)?.use { it.write(bytes); it.flush() }
                            ?: throw IOException("Null output stream from MediaStore")
                        val done = ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }
                        resolver.update(uri, done, null, null)
                        return BackupEntry(
                            id = uri.toString(),
                            name = fileName,
                            sizeBytes = bytes.size.toLong(),
                            createdAtMs = timestampMs,
                            reason = reason,
                            mediaUri = uri,
                        )
                    } catch (e: Exception) {
                        resolver.delete(uri, null, null)
                        throw e
                    }
                }
            } catch (_: Exception) {
                // Fall through to app-scoped Documents folder.
            }
        } else {
            // API 26–28: attempt public Documents/ZolTool/Backups first when writable.
            try {
                val pub = legacyPublicDir()
                if ((pub.exists() || pub.mkdirs()) && pub.canWrite()) {
                    val out = File(pub, fileName)
                    out.writeBytes(bytes)
                    return BackupEntry(
                        id = out.absolutePath,
                        name = fileName,
                        sizeBytes = bytes.size.toLong(),
                        createdAtMs = timestampMs,
                        reason = reason,
                        filePath = out.absolutePath,
                    )
                }
            } catch (_: Exception) {
                // Fall through to app-scoped Documents folder.
            }
        }

        val dir = fallbackDir(context).apply { mkdirs() }
        val out = File(dir, fileName)
        val tmp = File(dir, "$fileName.tmp")
        tmp.writeBytes(bytes)
        if (!tmp.renameTo(out)) {
            out.writeBytes(bytes)
            tmp.delete()
        }
        return BackupEntry(
            id = out.absolutePath,
            name = fileName,
            sizeBytes = bytes.size.toLong(),
            createdAtMs = timestampMs,
            reason = reason,
            filePath = out.absolutePath,
        )
    }

    fun listBackups(context: Context): List<BackupEntry> {
        val appCtx = context.applicationContext
        val entries = mutableListOf<BackupEntry>()
        val seenIds = mutableSetOf<String>()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            try {
                val collection = MediaStore.Files.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                val projection = arrayOf(
                    MediaStore.MediaColumns._ID,
                    MediaStore.MediaColumns.DISPLAY_NAME,
                    MediaStore.MediaColumns.SIZE,
                    MediaStore.MediaColumns.DATE_ADDED,
                    MediaStore.MediaColumns.DATE_MODIFIED,
                    MediaStore.MediaColumns.RELATIVE_PATH,
                )
                val selection = "${MediaStore.MediaColumns.RELATIVE_PATH} LIKE ?"
                val args = arrayOf("Documents/ZolTool/Backups%")
                appCtx.contentResolver.query(collection, projection, selection, args, null)?.use { cursor ->
                    val idCol = cursor.getColumnIndexOrThrow(MediaStore.MediaColumns._ID)
                    val nameCol = cursor.getColumnIndexOrThrow(MediaStore.MediaColumns.DISPLAY_NAME)
                    val sizeCol = cursor.getColumnIndexOrThrow(MediaStore.MediaColumns.SIZE)
                    val modCol = cursor.getColumnIndexOrThrow(MediaStore.MediaColumns.DATE_MODIFIED)
                    while (cursor.moveToNext()) {
                        val name = cursor.getString(nameCol) ?: continue
                        if (!SmartBackupCore.isManagedBackupName(name)) continue
                        val rowId = cursor.getLong(idCol)
                        val uri = ContentUris.withAppendedId(collection, rowId)
                        val size = cursor.getLong(sizeCol)
                        val modMs = cursor.getLong(modCol) * 1000L
                        val id = uri.toString()
                        if (seenIds.add(id)) {
                            val header = readHeaderSafe(appCtx, uri, null, name, modMs)
                            entries.add(
                                BackupEntry(
                                    id = id,
                                    name = name,
                                    sizeBytes = size,
                                    createdAtMs = header.first,
                                    reason = header.second,
                                    mediaUri = uri,
                                ),
                            )
                        }
                    }
                }
            } catch (_: Exception) {
            }
        }

        val dirs = mutableListOf(fallbackDir(appCtx))
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            dirs.add(0, legacyPublicDir())
        }
        for (dir in dirs) {
            val files = try {
                dir.listFiles()
            } catch (_: Exception) {
                null
            } ?: continue
            for (f in files) {
                if (!f.isFile || !SmartBackupCore.isManagedBackupName(f.name)) continue
                val id = f.absolutePath
                if (seenIds.add(id)) {
                    val header = readHeaderSafe(appCtx, null, f, f.name, f.lastModified())
                    entries.add(
                        BackupEntry(
                            id = id,
                            name = f.name,
                            sizeBytes = f.length(),
                            createdAtMs = header.first,
                            reason = header.second,
                            filePath = id,
                        ),
                    )
                }
            }
        }

        return entries.sortedWith(compareByDescending<BackupEntry> { it.createdAtMs }.thenByDescending { it.name })
    }

    private fun readHeaderSafe(
        context: Context,
        uri: Uri?,
        file: File?,
        name: String,
        fallbackMs: Long,
    ): Pair<Long, String> {
        val defaultReason = if (name.startsWith(SmartBackupCore.SAFETY_PREFIX)) {
            SmartBackupCore.REASON_PRE_IMPORT_SAFETY
        } else {
            SmartBackupCore.REASON_MANUAL
        }
        return try {
            val raw = readText(context, uri, file)
            val obj = JSONObject(raw)
            val ts = obj.optLong("createdAtMs", 0L).let { if (it > 0L) it else fallbackMs }
            val reason = obj.optString("reason", defaultReason).ifBlank { defaultReason }
            ts to reason
        } catch (_: Exception) {
            fallbackMs to defaultReason
        }
    }

    private fun enforceRetention(context: Context, protectedId: String?) {
        val all = listBackups(context)
        val stale = SmartBackupCore.selectForDeletion(
            items = all,
            maxBackups = SmartBackupCore.MAX_BACKUPS,
            idOf = { it.id },
            timestampOf = { it.createdAtMs },
            protectedId = protectedId,
        )
        for (item in stale) {
            try {
                if (item.mediaUri != null) {
                    context.contentResolver.delete(item.mediaUri, null, null)
                } else if (item.filePath != null) {
                    File(item.filePath).delete()
                }
            } catch (_: Exception) {
            }
        }
    }

    fun readEntryText(context: Context, entry: BackupEntry): String =
        readText(context, entry.mediaUri, entry.filePath?.let { File(it) })

    fun readUriText(context: Context, uri: Uri): String = readText(context, uri, null)

    private fun readText(context: Context, uri: Uri?, file: File?): String {
        val maxBytes = 12 * 1024 * 1024
        if (uri != null) {
            context.contentResolver.openInputStream(uri)?.use { stream ->
                val out = java.io.ByteArrayOutputStream()
                val buf = ByteArray(16 * 1024)
                var total = 0
                while (true) {
                    val read = stream.read(buf)
                    if (read <= 0) break
                    total += read
                    if (total > maxBytes) {
                        throw SmartBackupCore.ValidationException("Backup file is too large (max 12 MB).")
                    }
                    out.write(buf, 0, read)
                }
                return out.toByteArray().toString(Charsets.UTF_8)
            } ?: throw IOException("Could not open backup URI.")
        }
        if (file != null) {
            if (file.length() > maxBytes) {
                throw SmartBackupCore.ValidationException("Backup file is too large (max 12 MB).")
            }
            return file.readText(Charsets.UTF_8)
        }
        throw IOException("Backup source missing.")
    }

    fun inspectRawText(rawText: String): Pair<JSONObject, SmartBackupCore.BackupPreview> =
        SmartBackupCore.parseAndValidate(rawText)

    fun importFromRawText(
        context: Context,
        rawText: String,
        mode: ImportMode,
        applySettings: Boolean = true,
    ): ImportResult {
        val appCtx = context.applicationContext
        val (payload, preview) = SmartBackupCore.parseAndValidate(rawText)
        val data = payload.getJSONObject("data")

        // Mandatory pre-import safety backup before touching any local state.
        val safety = createBackup(
            appCtx,
            reason = SmartBackupCore.REASON_PRE_IMPORT_SAFETY,
            updateMeta = false,
        )

        // 1. Desktop/remote macros (scoped strictly to the currently connected & synced laptop)
        val incomingDesktop = data.optJSONArray("desktopMacros")?.let { MacroStorage.fromJsonArray(it) } ?: emptyList()
        val hasSyncedLaptop = BluetoothBridgeClient.activeSyncedDeviceId() != null
        val desktopMacrosApplied: Boolean
        val desktopMacrosSkippedDisconnected: Boolean
        if (hasSyncedLaptop) {
            if (mode == ImportMode.MERGE) {
                MacroStorage.saveMacros(appCtx, MacroStorage.mergeMacros(MacroStorage.loadMacros(appCtx), incomingDesktop))
            } else {
                MacroStorage.saveMacros(appCtx, incomingDesktop)
            }
            desktopMacrosApplied = true
            desktopMacrosSkippedDisconnected = false
        } else {
            // Never persist desktop macros on a disconnected phone where they could bleed into another laptop.
            desktopMacrosApplied = false
            desktopMacrosSkippedDisconnected = incomingDesktop.isNotEmpty()
        }

        // 2. Phone local gesture macros (Pro)
        val incomingPhone = mutableListOf<LocalGestureMacro>()
        data.optJSONArray("phoneMacros")?.let { arr ->
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { incomingPhone.add(LocalGestureMacro.fromJson(it)) }
        }
        if (mode == ImportMode.MERGE) {
            ProAutomationStorage.saveGestureMacros(
                appCtx,
                ProAutomationStorage.mergeGestureMacros(ProAutomationStorage.loadGestureMacros(appCtx), incomingPhone),
            )
        } else {
            ProAutomationStorage.saveGestureMacros(appCtx, incomingPhone)
        }

        // 3. Voice commands (Pro)
        val incomingVoice = mutableListOf<VoiceCommand>()
        data.optJSONArray("voiceCommands")?.let { arr ->
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { incomingVoice.add(VoiceCommand.fromJson(it)) }
        }
        if (mode == ImportMode.MERGE) {
            ProAutomationStorage.saveVoiceCommands(
                appCtx,
                ProAutomationStorage.mergeVoiceCommands(ProAutomationStorage.loadVoiceCommands(appCtx), incomingVoice),
            )
        } else {
            ProAutomationStorage.saveVoiceCommands(appCtx, incomingVoice)
        }

        // 4. Voice scroll config
        data.optJSONObject("voiceScrollConfig")?.let {
            ProAutomationStorage.saveVoiceScrollConfig(appCtx, VoiceScrollConfig.fromJson(it))
        }

        // 5. Scheduled tasks (cancel old alarms first when replacing, then reschedule all)
        val existingTasks = ProAutomationStorage.loadScheduledTasks(appCtx)
        val incomingTasks = mutableListOf<ScheduledTask>()
        data.optJSONArray("scheduledTasks")?.let { arr ->
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { incomingTasks.add(ScheduledTask.fromJson(it)) }
        }
        if (mode == ImportMode.REPLACE) {
            existingTasks.forEach { TaskScheduler.cancelTask(appCtx, it) }
            ProAutomationStorage.saveScheduledTasks(appCtx, incomingTasks)
        } else {
            ProAutomationStorage.saveScheduledTasks(
                appCtx,
                ProAutomationStorage.mergeScheduledTasks(existingTasks, incomingTasks),
            )
        }
        runCatching { TaskScheduler.rescheduleAll(appCtx) }

        // 6. Settings (never overwrite active Bluetooth pairing address or PIN)
        var appliedSettings = false
        val settings = data.optJSONObject("settings")
        val desktopSettings = settings?.optJSONObject("desktop")
        if (desktopSettings != null && desktopSettings.length() > 0) {
            metaPrefs(appCtx).edit().putString(KEY_DESKTOP_SETTINGS_VAULT, desktopSettings.toString()).apply()
        }
        val androidSettings = settings?.optJSONObject("android")
        if (applySettings && androidSettings != null && androidSettings.length() > 0) {
            // Old backups have no shortcuts field: leave the current shortcuts untouched.
            androidSettings.optJSONArray("keyboardShortcuts")?.let { array ->
                val incoming = KeyboardShortcuts.fromJson(array)
                val result = if (mode == ImportMode.MERGE)
                    KeyboardShortcuts.merge(KeyboardShortcuts.load(appCtx), incoming) else incoming
                KeyboardShortcuts.save(appCtx, result)
            }
            if (androidSettings.has("language")) {
                ThemeAndLocaleHelper.setLanguage(appCtx, androidSettings.optString("language", "en"))
            }
            if (androidSettings.has("theme")) {
                ThemeAndLocaleHelper.setTheme(appCtx, ThemeMode.fromKey(androidSettings.optString("theme", "system")))
            }
            if (androidSettings.has("sensitivity")) {
                ZolToolPrefs.setSensitivity(appCtx, androidSettings.optDouble("sensitivity", 1.8).toFloat())
            }
            if (androidSettings.has("overlayShowTouchpad")) {
                ZolToolPrefs.setOverlayTouchpadVisible(appCtx, androidSettings.optBoolean("overlayShowTouchpad", true))
            }
            if (androidSettings.has("overlayMinimized")) {
                ZolToolPrefs.setOverlayMinimized(appCtx, androidSettings.optBoolean("overlayMinimized", false))
            }
            appliedSettings = true
        }

        return ImportResult(
            mode = mode,
            safetyBackupName = safety.name,
            preview = preview,
            settingsApplied = appliedSettings,
            desktopMacrosApplied = desktopMacrosApplied,
            desktopMacrosSkippedDisconnected = desktopMacrosSkippedDisconnected,
        )
    }

    fun reasonLabelRes(reason: String): Int = when (reason) {
        SmartBackupCore.REASON_AUTO_CHANGE_3D -> R.string.backup_reason_auto_3d
        SmartBackupCore.REASON_AUTO_MONTHLY_30D -> R.string.backup_reason_auto_30d
        SmartBackupCore.REASON_PRE_IMPORT_SAFETY -> R.string.backup_reason_safety
        SmartBackupCore.REASON_EXPORT -> R.string.backup_reason_export
        else -> R.string.backup_reason_manual
    }
}

class SmartBackupWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        try {
            SmartBackupManager.runAutoBackupIfDue(applicationContext)
            Result.success()
        } catch (_: Exception) {
            Result.retry()
        }
    }
}

object SmartBackupScheduler {
    private const val UNIQUE_WORK_NAME = "zoltool_smart_backup_periodic"

    fun ensureScheduled(context: Context) {
        val request = PeriodicWorkRequestBuilder<SmartBackupWorker>(12, TimeUnit.HOURS).build()
        WorkManager.getInstance(context.applicationContext)
            .enqueueUniquePeriodicWork(UNIQUE_WORK_NAME, ExistingPeriodicWorkPolicy.KEEP, request)
    }
}
