package com.zoltool.app

import android.app.Activity
import android.app.DownloadManager
import android.content.ActivityNotFoundException
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

object UpdateManager {
    data class UpdateInfo(
        val version: String,
        val versionCode: Int,
        val apkUrl: String,
        val sha256: String,
        val releaseUrl: String,
        val changelogEn: String,
        val changelogAr: String,
        val isUpdateAvailable: Boolean,
    )

    private val mainHandler = Handler(Looper.getMainLooper())
    private val verifyExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "zoltool-apk-verify").apply { isDaemon = true }
    }
    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    @Volatile
    private var pendingUpdateInfo: UpdateInfo? = null

    private var activeReceiver: BroadcastReceiver? = null
    private val receiverLock = Any()

    fun compareSemver(remote: String, local: String): Int {
        fun parse(v: String): List<Int> = v.trim()
            .removePrefix("v")
            .removePrefix("V")
            .substringBefore('-')
            .split('.')
            .map { it.toIntOrNull() ?: 0 }

        val a = parse(remote)
        val b = parse(local)
        val maxLen = maxOf(a.size, b.size)
        for (i in 0 until maxLen) {
            val av = a.getOrElse(i) { 0 }
            val bv = b.getOrElse(i) { 0 }
            if (av != bv) return av.compareTo(bv)
        }
        return 0
    }

    fun checkForUpdates(manifestUrl: String = BuildConfig.UPDATE_MANIFEST_URL, onResult: (Result<UpdateInfo>) -> Unit) {
        val sep = if (manifestUrl.contains('?')) '&' else '?'
        val request = Request.Builder()
            .url("${manifestUrl}${sep}t=${System.currentTimeMillis()}")
            .header("Cache-Control", "no-cache")
            .build()

        httpClient.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                mainHandler.post { onResult(Result.failure(e)) }
            }

            override fun onResponse(call: Call, response: Response) {
                response.use { res ->
                    if (!res.isSuccessful) {
                        mainHandler.post { onResult(Result.failure(IOException("HTTP ${res.code}"))) }
                        return
                    }
                    val body = res.body?.string()
                    if (body.isNullOrBlank()) {
                        mainHandler.post { onResult(Result.failure(IOException("Empty response"))) }
                        return
                    }
                    try {
                        val json = JSONObject(body)
                        val androidObj = json.optJSONObject("android")
                        val legacyChangelog = json.optJSONObject("changelog")

                        val version = (androidObj?.optString("version") ?: json.optString("version", "")).trim()
                        val versionCode = androidObj?.optInt("version_code", json.optInt("version_code", 0))
                            ?: json.optInt("version_code", 0)
                        val apkUrl = (androidObj?.optString("apk_url") ?: json.optString("apk_url", "")).trim()
                        val sha256 = (androidObj?.optString("sha256") ?: json.optString("sha256", ""))
                            .trim()
                            .lowercase(Locale.US)
                        val releaseUrl = json.optString("release_url", "").trim()
                        val changelogEn = (androidObj?.optString("changelog_en")
                            ?.takeIf { it.isNotBlank() }
                            ?: legacyChangelog?.optString("en", "")
                            ?: "").trim()
                        val changelogAr = (androidObj?.optString("changelog_ar")
                            ?.takeIf { it.isNotBlank() }
                            ?: legacyChangelog?.optString("ar", "")
                            ?: "").trim()

                        if (version.isEmpty() || apkUrl.isEmpty()) {
                            mainHandler.post { onResult(Result.failure(IOException("Invalid update manifest"))) }
                            return
                        }

                        val available = (versionCode > BuildConfig.VERSION_CODE) ||
                            (compareSemver(version, BuildConfig.VERSION_NAME) > 0)

                        val info = UpdateInfo(
                            version = version,
                            versionCode = versionCode,
                            apkUrl = apkUrl,
                            sha256 = sha256,
                            releaseUrl = releaseUrl,
                            changelogEn = changelogEn,
                            changelogAr = changelogAr,
                            isUpdateAvailable = available,
                        )
                        mainHandler.post { onResult(Result.success(info)) }
                    } catch (e: Exception) {
                        mainHandler.post { onResult(Result.failure(e)) }
                    }
                }
            }
        })
    }

    private fun computeSha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(64 * 1024)
        FileInputStream(file).use { input ->
            while (true) {
                val read = input.read(buf)
                if (read <= 0) break
                digest.update(buf, 0, read)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun unregisterActiveReceiver(appContext: Context) {
        synchronized(receiverLock) {
            activeReceiver?.let { existing ->
                try {
                    appContext.unregisterReceiver(existing)
                } catch (_: IllegalArgumentException) {
                    // Already unregistered.
                }
                activeReceiver = null
            }
        }
    }

    private fun clearStaleApkDownloads(appContext: Context, dm: DownloadManager) {
        val prevId = ZolToolPrefs.getLastUpdateDownloadId(appContext)
        if (prevId >= 0L) {
            try {
                dm.remove(prevId)
            } catch (_: Exception) {
                // Ignore if already purged by system.
            }
            ZolToolPrefs.setLastUpdateDownloadId(appContext, -1L)
        }

        // Remove any lingering DownloadManager rows queued by earlier ZolTool update attempts.
        try {
            dm.query(DownloadManager.Query())?.use { cursor ->
                val idIdx = cursor.getColumnIndex(DownloadManager.COLUMN_ID)
                val titleIdx = cursor.getColumnIndex(DownloadManager.COLUMN_TITLE)
                if (idIdx >= 0 && titleIdx >= 0) {
                    while (cursor.moveToNext()) {
                        val title = cursor.getString(titleIdx).orEmpty()
                        if (title.startsWith("ZolTool v")) {
                            val id = cursor.getLong(idIdx)
                            try {
                                dm.remove(id)
                            } catch (_: Exception) {
                                // Ignore individual removal errors.
                            }
                        }
                    }
                }
            }
        } catch (_: Exception) {
            // Some OEM builds restrict unfiltered queries; tracked ID removal above still applies.
        }

        // Delete all previous zoltool*.apk files (including any -1.apk suffixed copies) so
        // DownloadManager never renames the new file or exposes a stale APK.
        val dirs = listOfNotNull(
            appContext.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS),
            appContext.cacheDir,
            File(appContext.filesDir, "updates"),
        )
        for (dir in dirs) {
            if (!dir.isDirectory) continue
            dir.listFiles()?.forEach { file ->
                val lower = file.name.lowercase(Locale.US)
                if (file.isFile && lower.startsWith("zoltool") && lower.endsWith(".apk")) {
                    file.delete()
                }
            }
        }
    }

    fun showUpdateDialog(activity: Activity, info: UpdateInfo, onStatusText: (String) -> Unit = {}) {
        if (activity.isFinishing || activity.isDestroyed) return
        val isArabic = ThemeAndLocaleHelper.isRtl(activity)
        val notes = if (isArabic && info.changelogAr.isNotBlank()) {
            info.changelogAr
        } else {
            info.changelogEn.ifBlank { info.version }
        }

        MaterialAlertDialogBuilder(activity)
            .setTitle(activity.getString(R.string.update_available_title, info.version))
            .setMessage(notes)
            .setPositiveButton(R.string.update_now) { _, _ ->
                downloadAndInstall(activity, info, onStatusText)
            }
            .setNegativeButton(R.string.update_later, null)
            .show()
    }

    fun resumePendingInstall(activity: Activity, onStatusText: (String) -> Unit = {}) {
        val pending = pendingUpdateInfo ?: return
        pendingUpdateInfo = null
        if (activity.applicationContext.packageManager.canRequestPackageInstalls()) {
            downloadAndInstall(activity, pending, onStatusText)
        }
    }

    fun downloadAndInstall(activity: Activity, info: UpdateInfo, onStatusText: (String) -> Unit = {}) {
        val appContext = activity.applicationContext
        if (!info.apkUrl.startsWith("https://", ignoreCase = true)) {
            val msg = activity.getString(R.string.update_failed, "HTTPS APK URL required")
            onStatusText(msg)
            Toast.makeText(appContext, msg, Toast.LENGTH_LONG).show()
            return
        }

        if (!appContext.packageManager.canRequestPackageInstalls()) {
            pendingUpdateInfo = info
            val permMsg = activity.getString(R.string.update_install_perm)
            onStatusText(permMsg)
            Toast.makeText(appContext, permMsg, Toast.LENGTH_LONG).show()
            val intent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${appContext.packageName}"),
            )
            try {
                activity.startActivity(intent)
            } catch (_: ActivityNotFoundException) {
                pendingUpdateInfo = null
                val failMsg = activity.getString(R.string.update_failed, "Install settings unavailable")
                onStatusText(failMsg)
            }
            return
        }

        pendingUpdateInfo = null
        val dm = appContext.getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager
        if (dm == null) {
            val msg = activity.getString(R.string.update_failed, "DownloadManager unavailable")
            onStatusText(msg)
            return
        }

        val downloadsDir = appContext.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
        if (downloadsDir == null) {
            val msg = activity.getString(R.string.update_failed, "Download storage unavailable")
            onStatusText(msg)
            Toast.makeText(appContext, msg, Toast.LENGTH_LONG).show()
            return
        }
        if (!downloadsDir.exists()) {
            downloadsDir.mkdirs()
        }

        unregisterActiveReceiver(appContext)
        clearStaleApkDownloads(appContext, dm)

        val safeVersion = info.version.replace(Regex("[^0-9A-Za-z._-]"), "_")
        val fileName = "zoltool-$safeVersion.apk"
        val targetFile = File(downloadsDir, fileName)
        if (targetFile.exists()) {
            targetFile.delete()
        }

        val request = DownloadManager.Request(Uri.parse(info.apkUrl))
            .setTitle("ZolTool v${info.version}")
            .setDescription(appContext.getString(R.string.update_downloading, info.version))
            .setMimeType("application/vnd.android.package-archive")
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            .setDestinationInExternalFilesDir(appContext, Environment.DIRECTORY_DOWNLOADS, fileName)
            .setAllowedOverMetered(true)
            .setAllowedOverRoaming(true)

        val downloadId = try {
            dm.enqueue(request)
        } catch (e: Exception) {
            val msg = activity.getString(R.string.update_failed, e.message ?: "enqueue error")
            onStatusText(msg)
            Toast.makeText(appContext, msg, Toast.LENGTH_LONG).show()
            return
        }
        ZolToolPrefs.setLastUpdateDownloadId(appContext, downloadId)

        val downloadingMsg = activity.getString(R.string.update_downloading, info.version)
        onStatusText(downloadingMsg)
        Toast.makeText(appContext, downloadingMsg, Toast.LENGTH_SHORT).show()

        val receiver = object : BroadcastReceiver() {
            override fun onReceive(ctx: Context, intent: Intent) {
                val completedId = intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1L)
                if (completedId != downloadId) return
                unregisterActiveReceiver(appContext)

                val query = DownloadManager.Query().setFilterById(downloadId)
                dm.query(query)?.use { cursor ->
                    if (!cursor.moveToFirst()) return
                    val statusIdx = cursor.getColumnIndex(DownloadManager.COLUMN_STATUS)
                    val status = if (statusIdx >= 0) cursor.getInt(statusIdx) else DownloadManager.STATUS_FAILED
                    if (status == DownloadManager.STATUS_SUCCESSFUL) {
                        val localUriIdx = cursor.getColumnIndex(DownloadManager.COLUMN_LOCAL_URI)
                        val localUriStr = if (localUriIdx >= 0) cursor.getString(localUriIdx) else null
                        val resolvedFile = resolveDownloadedApk(targetFile, localUriStr)
                        if (resolvedFile == null || !resolvedFile.exists()) {
                            val failMsg = appContext.getString(R.string.update_failed, "Downloaded APK missing")
                            mainHandler.post {
                                onStatusText(failMsg)
                                Toast.makeText(appContext, failMsg, Toast.LENGTH_LONG).show()
                            }
                            return
                        }
                        verifyExecutor.execute {
                            val expected = info.sha256
                            val checksumOk = if (expected.matches(Regex("^[0-9a-f]{64}$"))) {
                                try {
                                    computeSha256(resolvedFile) == expected
                                } catch (_: Exception) {
                                    false
                                }
                            } else {
                                true
                            }
                            if (!checksumOk) {
                                resolvedFile.delete()
                                val failMsg = appContext.getString(R.string.update_failed, "SHA-256 mismatch")
                                mainHandler.post {
                                    onStatusText(failMsg)
                                    Toast.makeText(appContext, failMsg, Toast.LENGTH_LONG).show()
                                }
                                return@execute
                            }
                            val readyMsg = appContext.getString(R.string.update_ready)
                            mainHandler.post {
                                onStatusText(readyMsg)
                                Toast.makeText(appContext, readyMsg, Toast.LENGTH_SHORT).show()
                                launchApkInstaller(appContext, resolvedFile, onStatusText)
                            }
                        }
                    } else {
                        val reasonIdx = cursor.getColumnIndex(DownloadManager.COLUMN_REASON)
                        val reason = if (reasonIdx >= 0) cursor.getInt(reasonIdx) else -1
                        val failMsg = appContext.getString(R.string.update_failed, "code $reason")
                        mainHandler.post {
                            onStatusText(failMsg)
                            Toast.makeText(appContext, failMsg, Toast.LENGTH_LONG).show()
                        }
                    }
                }
            }
        }

        synchronized(receiverLock) {
            activeReceiver = receiver
        }
        ContextCompat.registerReceiver(
            appContext,
            receiver,
            IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE),
            ContextCompat.RECEIVER_EXPORTED,
        )
    }

    private fun resolveDownloadedApk(expectedFile: File, localUriStr: String?): File? {
        if (expectedFile.exists() && expectedFile.length() > 0L) {
            return expectedFile
        }
        if (!localUriStr.isNullOrBlank()) {
            val uri = Uri.parse(localUriStr)
            if (uri.scheme == "file" && !uri.path.isNullOrBlank()) {
                val candidate = File(uri.path!!)
                if (candidate.exists() && candidate.length() > 0L) {
                    return candidate
                }
            }
        }
        return null
    }

    private fun launchApkInstaller(context: Context, apkFile: File, onStatusText: (String) -> Unit = {}) {
        try {
            val uri = FileProvider.getUriForFile(
                context,
                "${context.packageName}.fileprovider",
                apkFile,
            )
            val installIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            context.startActivity(installIntent)
        } catch (e: Exception) {
            val failMsg = context.getString(R.string.update_failed, e.message ?: "installer error")
            onStatusText(failMsg)
            Toast.makeText(context, failMsg, Toast.LENGTH_LONG).show()
        }
    }
}
