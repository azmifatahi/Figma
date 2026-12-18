package com.zoltool.app

import android.Manifest
import android.app.Activity
import android.app.DownloadManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.content.IntentCompat
import androidx.core.content.pm.PackageInfoCompat
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.lang.ref.WeakReference
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

object UpdateManager {
    private const val UPDATE_CHANNEL_ID = "zoltool_updates_channel"
    private const val UPDATE_NOTIFICATION_ID = 4102
    private const val UPDATES_SUBDIR = "updates"
    private const val STAGED_APK_NAME = "zoltool-update.apk"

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

    sealed class UpdateState {
        data object Idle : UpdateState()
        data class Downloading(
            val version: String,
            val bytesRead: Long,
            val totalBytes: Long,
            val percent: Int,
        ) : UpdateState()

        data class Verifying(val version: String) : UpdateState()
        data class Installing(val version: String) : UpdateState()
        data class WaitingPermission(val version: String) : UpdateState()
        data object Cancelled : UpdateState()
        data class Error(
            val message: String,
            val isSignatureConflict: Boolean = false,
            val canFallbackFileProvider: Boolean = false,
            val apkPath: String = "",
            val releaseUrl: String = "",
        ) : UpdateState()
    }

    interface Listener {
        fun onUpdateStateChanged(state: UpdateState)
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val workerExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "zoltool-ota-worker").apply { isDaemon = true }
    }
    private val manifestClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()
    private val downloadClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .followRedirects(true)
        .followSslRedirects(true)
        .build()

    private val listeners = CopyOnWriteArraySet<Listener>()
    private val isDownloading = AtomicBoolean(false)
    private val cancelRequested = AtomicBoolean(false)

    @Volatile
    private var activeCall: Call? = null

    @Volatile
    var currentState: UpdateState = UpdateState.Idle
        private set

    @Volatile
    var latestInfo: UpdateInfo? = null
        private set

    @Volatile
    private var pendingPermissionInfo: UpdateInfo? = null

    @Volatile
    private var pendingConfirmIntent: Intent? = null

    @Volatile
    private var pendingReadyApk: Pair<String, String>? = null // path to version

    @Volatile
    private var activeInstallVersion: String = ""

    @Volatile
    private var activeInstallReleaseUrl: String = ""

    @Volatile
    private var foregroundActivityRef: WeakReference<Activity>? = null

    fun addListener(listener: Listener) {
        listeners.add(listener)
        val snapshot = currentState
        mainHandler.post { listener.onUpdateStateChanged(snapshot) }
    }

    fun removeListener(listener: Listener) {
        listeners.remove(listener)
    }

    private fun publishState(state: UpdateState) {
        currentState = state
        mainHandler.post {
            for (listener in listeners) {
                listener.onUpdateStateChanged(state)
            }
        }
    }

    fun compareSemver(remote: String, local: String): Int {
        fun parse(v: String): List<Int> = v.trim()
            .removePrefix("v")
            .removePrefix("V")
            .substringBefore('-')
            .substringBefore('+')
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

    fun isBusy(): Boolean = isDownloading.get() ||
        currentState is UpdateState.Verifying ||
        currentState is UpdateState.Installing

    fun cleanupStaleApks(context: Context) {
        if (isDownloading.get() || pendingConfirmIntent != null || pendingReadyApk != null) return
        val appContext = context.applicationContext
        val legacyId = ZolToolPrefs.getLastUpdateDownloadId(appContext)
        if (legacyId > 0L) {
            try {
                val dm = appContext.getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager
                dm?.remove(legacyId)
            } catch (_: Exception) {
            }
            ZolToolPrefs.setLastUpdateDownloadId(appContext, -1L)
        }

        val dirs = listOfNotNull(
            File(appContext.filesDir, UPDATES_SUBDIR),
            appContext.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS),
            appContext.cacheDir,
        )
        for (dir in dirs) {
            if (!dir.isDirectory) continue
            dir.listFiles()?.forEach { file ->
                val lower = file.name.lowercase(Locale.US)
                if (file.isFile && lower.startsWith("zoltool") && (lower.endsWith(".apk") || lower.endsWith(".part"))) {
                    try {
                        file.delete()
                    } catch (_: Exception) {
                    }
                }
            }
        }
    }

    fun checkForUpdates(
        manifestUrl: String = BuildConfig.UPDATE_MANIFEST_URL,
        onResult: (Result<UpdateInfo>) -> Unit,
    ) {
        if (!manifestUrl.lowercase(Locale.US).startsWith("https://")) {
            mainHandler.post { onResult(Result.failure(IOException("Manifest URL must use HTTPS"))) }
            return
        }
        val sep = if (manifestUrl.contains('?')) '&' else '?'
        val request = Request.Builder()
            .url("${manifestUrl}${sep}t=${System.currentTimeMillis()}")
            .header("Cache-Control", "no-cache")
            .header("Pragma", "no-cache")
            .header("Accept", "application/json")
            .build()

        manifestClient.newCall(request).enqueue(object : Callback {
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

                        val version = (androidObj?.optString("version") ?: json.optString("version", ""))
                            .trim()
                            .removePrefix("v")
                            .removePrefix("V")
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
                        if (!apkUrl.lowercase(Locale.US).startsWith("https://")) {
                            mainHandler.post { onResult(Result.failure(IOException("APK URL must use HTTPS"))) }
                            return
                        }

                        val isNewerCode = versionCode > BuildConfig.VERSION_CODE
                        val isNewerNameSameOrHigherCode =
                            (versionCode == 0 || versionCode >= BuildConfig.VERSION_CODE) &&
                                compareSemver(version, BuildConfig.VERSION_NAME) > 0
                        val available = isNewerCode || isNewerNameSameOrHigherCode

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
                        latestInfo = if (available) info else null
                        mainHandler.post { onResult(Result.success(info)) }
                    } catch (e: Exception) {
                        mainHandler.post { onResult(Result.failure(e)) }
                    }
                }
            }
        })
    }

    fun showUpdateDialog(activity: Activity, info: UpdateInfo) {
        if (activity.isFinishing || activity.isDestroyed) return
        val isArabic = Locale.getDefault().language.equals("ar", ignoreCase = true)
        val notes = if (isArabic && info.changelogAr.isNotBlank()) {
            info.changelogAr
        } else {
            info.changelogEn.ifBlank { "ZolTools v${info.version}" }
        }

        val message = buildString {
            append(activity.getString(R.string.update_dialog_versions, BuildConfig.VERSION_NAME, info.version))
            append("\n\n")
            append(notes)
            append("\n\n")
            append(activity.getString(R.string.update_data_preserved))
        }

        MaterialAlertDialogBuilder(activity)
            .setTitle(activity.getString(R.string.update_available_title, info.version))
            .setMessage(message)
            .setPositiveButton(R.string.update_now) { _, _ ->
                startDownloadAndInstall(activity, info)
            }
            .setNegativeButton(R.string.update_later, null)
            .show()
    }

    fun showErrorDialog(activity: Activity, error: UpdateState.Error) {
        if (activity.isFinishing || activity.isDestroyed) return
        val builder = MaterialAlertDialogBuilder(activity)
            .setMessage(error.message)
            .setNegativeButton(R.string.btn_close, null)

        if (error.isSignatureConflict) {
            builder.setTitle(R.string.update_sig_conflict_title)
            builder.setPositiveButton(R.string.update_open_app_info) { _, _ ->
                try {
                    val intent = Intent(
                        Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:${activity.packageName}"),
                    )
                    activity.startActivity(intent)
                } catch (_: Exception) {
                }
            }
            if (error.releaseUrl.startsWith("https://")) {
                builder.setNeutralButton(R.string.update_open_release) { _, _ ->
                    openReleasePage(activity, error.releaseUrl)
                }
            }
        } else {
            builder.setTitle(R.string.section_updates)
            val apkFile = if (error.apkPath.isNotEmpty()) File(error.apkPath) else null
            if (error.canFallbackFileProvider && apkFile != null && apkFile.isFile) {
                builder.setPositiveButton(R.string.update_try_system_installer) { _, _ ->
                    launchFileProviderInstaller(activity, apkFile, error.releaseUrl)
                }
            } else if (error.releaseUrl.startsWith("https://")) {
                builder.setPositiveButton(R.string.update_open_release) { _, _ ->
                    openReleasePage(activity, error.releaseUrl)
                }
            }
        }
        builder.show()
    }

    fun openReleasePage(context: Context, releaseUrl: String) {
        if (!releaseUrl.lowercase(Locale.US).startsWith("https://")) return
        try {
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(releaseUrl)).apply {
                if (context !is Activity) addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
        } catch (_: Exception) {
        }
    }

    fun onActivityResumed(activity: Activity) {
        foregroundActivityRef = WeakReference(activity)
        cancelUpdateNotification(activity)

        val confirm = pendingConfirmIntent
        if (confirm != null) {
            pendingConfirmIntent = null
            if (!launchConfirmIntent(activity, confirm)) {
                val staged = stagedApkFile(activity)
                if (staged.isFile) {
                    launchFileProviderInstaller(activity, staged, activeInstallReleaseUrl)
                }
            }
            return
        }

        val permInfo = pendingPermissionInfo
        if (permInfo != null && activity.packageManager.canRequestPackageInstalls()) {
            pendingPermissionInfo = null
            startDownloadAndInstall(activity, permInfo)
            return
        }

        val ready = pendingReadyApk
        if (ready != null) {
            pendingReadyApk = null
            val apkFile = File(ready.first)
            if (apkFile.isFile) {
                installVerifiedApk(activity, apkFile, ready.second, activeInstallReleaseUrl)
            }
        }
    }

    fun onActivityPaused(activity: Activity) {
        val current = foregroundActivityRef?.get()
        if (current === activity) {
            foregroundActivityRef = null
        }
    }

    fun cancelDownload() {
        cancelRequested.set(true)
        try {
            activeCall?.cancel()
        } catch (_: Exception) {
        }
        activeCall = null
    }

    fun startDownloadAndInstall(activity: Activity, info: UpdateInfo) {
        val appContext = activity.applicationContext
        if (isDownloading.get()) return

        if (!appContext.packageManager.canRequestPackageInstalls()) {
            pendingPermissionInfo = info
            publishState(UpdateState.WaitingPermission(info.version))
            Toast.makeText(activity, R.string.update_install_perm, Toast.LENGTH_LONG).show()
            try {
                val permIntent = Intent(
                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:${appContext.packageName}"),
                )
                activity.startActivity(permIntent)
            } catch (_: Exception) {
                openReleasePage(activity, info.releaseUrl)
            }
            return
        }

        pendingPermissionInfo = null
        pendingConfirmIntent = null
        pendingReadyApk = null
        cancelRequested.set(false)
        activeInstallVersion = info.version
        activeInstallReleaseUrl = info.releaseUrl

        if (!isDownloading.compareAndSet(false, true)) return
        publishState(UpdateState.Downloading(info.version, 0L, 0L, 0))

        workerExecutor.execute {
            val updatesDir = File(appContext.filesDir, UPDATES_SUBDIR).apply { mkdirs() }
            val destFile = File(updatesDir, STAGED_APK_NAME)
            val partFile = File(updatesDir, "$STAGED_APK_NAME.part")
            try {
                deleteQuietly(destFile)
                deleteQuietly(partFile)
                cleanupLegacyExternalApks(appContext)

                val request = Request.Builder()
                    .url(info.apkUrl)
                    .header("Cache-Control", "no-cache")
                    .header("User-Agent", "ZolTools-Android/${BuildConfig.VERSION_NAME}")
                    .build()
                val call = downloadClient.newCall(request)
                activeCall = call

                call.execute().use { res ->
                    if (!res.isSuccessful) {
                        throw IOException("HTTP ${res.code}")
                    }
                    val body = res.body ?: throw IOException("Empty download body")
                    val total = body.contentLength().coerceAtLeast(0L)
                    var downloaded = 0L
                    var lastEmitMs = 0L
                    var lastPct = -1

                    body.byteStream().use { input ->
                        FileOutputStream(partFile).use { output ->
                            val buf = ByteArray(64 * 1024)
                            while (true) {
                                if (cancelRequested.get() || call.isCanceled()) {
                                    throw DownloadCancelledException()
                                }
                                val read = input.read(buf)
                                if (read == -1) break
                                output.write(buf, 0, read)
                                downloaded += read
                                val now = SystemClock.elapsedRealtime()
                                val pct = if (total > 0L) ((downloaded * 100L) / total).toInt().coerceIn(0, 100) else 0
                                if (downloaded == total || now - lastEmitMs >= 100L || (pct != lastPct && now - lastEmitMs >= 40L)) {
                                    lastEmitMs = now
                                    lastPct = pct
                                    publishState(UpdateState.Downloading(info.version, downloaded, total, pct))
                                }
                            }
                            output.flush()
                        }
                    }

                    if (cancelRequested.get()) throw DownloadCancelledException()
                    if (downloaded <= 0L) throw IOException("Downloaded APK is empty")
                    if (total > 0L && downloaded != total) {
                        throw IOException("Incomplete download ($downloaded / $total bytes)")
                    }
                }

                publishState(UpdateState.Verifying(info.version))
                if (!hasZipMagic(partFile)) {
                    throw IOException(appContext.getString(R.string.update_err_invalid_apk))
                }
                if (info.sha256.length == 64) {
                    val actual = computeSha256(partFile)
                    if (!actual.equals(info.sha256, ignoreCase = true)) {
                        throw IOException(appContext.getString(R.string.update_err_sha256))
                    }
                }
                if (!partFile.renameTo(destFile)) {
                    partFile.copyTo(destFile, overwrite = true)
                    deleteQuietly(partFile)
                }

                val check = validateArchiveCompatibility(appContext, destFile)
                if (!check.ok) {
                    if (!check.isSignatureConflict) {
                        deleteQuietly(destFile)
                    }
                    publishState(
                        UpdateState.Error(
                            message = check.errorMessage,
                            isSignatureConflict = check.isSignatureConflict,
                            canFallbackFileProvider = false,
                            apkPath = "",
                            releaseUrl = info.releaseUrl,
                        ),
                    )
                    return@execute
                }

                val fg = foregroundActivityRef?.get()
                if (fg != null && !fg.isFinishing && !fg.isDestroyed) {
                    installVerifiedApk(fg, destFile, info.version, info.releaseUrl)
                } else {
                    pendingReadyApk = destFile.absolutePath to info.version
                    publishState(UpdateState.Installing(info.version))
                    postTapToInstallNotification(appContext, info.version)
                }
            } catch (_: DownloadCancelledException) {
                deleteQuietly(partFile)
                deleteQuietly(destFile)
                publishState(UpdateState.Cancelled)
            } catch (e: IOException) {
                deleteQuietly(partFile)
                if (cancelRequested.get()) {
                    deleteQuietly(destFile)
                    publishState(UpdateState.Cancelled)
                } else {
                    publishState(
                        UpdateState.Error(
                            message = e.message ?: "network",
                            releaseUrl = info.releaseUrl,
                        ),
                    )
                }
            } catch (e: Exception) {
                deleteQuietly(partFile)
                publishState(
                    UpdateState.Error(
                        message = e.message ?: "unexpected error",
                        releaseUrl = info.releaseUrl,
                    ),
                )
            } finally {
                activeCall = null
                isDownloading.set(false)
            }
        }
    }

    private fun installVerifiedApk(context: Context, apkFile: File, version: String, releaseUrl: String) {
        val appContext = context.applicationContext
        publishState(UpdateState.Installing(version))
        try {
            val installer = appContext.packageManager.packageInstaller
            // Abandon stale incomplete sessions owned by our app to avoid session quota errors.
            try {
                for (existing in installer.mySessions) {
                    if (!existing.isActive) {
                        try {
                            installer.abandonSession(existing.sessionId)
                        } catch (_: Exception) {
                        }
                    }
                }
            } catch (_: Exception) {
            }

            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setAppPackageName(appContext.packageName)
                setSize(apkFile.length())
            }
            val sessionId = installer.createSession(params)
            installer.openSession(sessionId).use { session ->
                FileInputStream(apkFile).use { input ->
                    session.openWrite("base.apk", 0L, apkFile.length()).use { out ->
                        input.copyTo(out, bufferSize = 64 * 1024)
                        session.fsync(out)
                    }
                }
                // Explicit Intent is required with FLAG_MUTABLE on Android 14 (targetSdk 34).
                val callbackIntent = Intent(appContext, UpdateInstallReceiver::class.java).apply {
                    action = UpdateInstallReceiver.ACTION_INSTALL_STATUS
                    putExtra(UpdateInstallReceiver.EXTRA_VERSION, version)
                }
                val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0
                val statusPi = PendingIntent.getBroadcast(appContext, sessionId, callbackIntent, flags)
                session.commit(statusPi.intentSender)
            }
        } catch (_: Exception) {
            // Fallback to standard FileProvider ACTION_VIEW installer on OEMs where PackageInstaller throws.
            mainHandler.post {
                val target = foregroundActivityRef?.get() ?: context
                launchFileProviderInstaller(target, apkFile, releaseUrl)
            }
        }
    }

    fun launchFileProviderInstaller(context: Context, apkFile: File, releaseUrl: String = "") {
        val appContext = context.applicationContext
        if (!apkFile.isFile) {
            publishState(UpdateState.Error(appContext.getString(R.string.update_err_invalid_apk), releaseUrl = releaseUrl))
            return
        }
        try {
            val uri = FileProvider.getUriForFile(appContext, "${appContext.packageName}.fileprovider", apkFile)
            val installIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                // Setting clipData alongside dataAndType ensures MIUI/One UI/ColorOS propagate URI read grants.
                clipData = ClipData.newRawUri("", uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                if (context !is Activity) {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
            }
            context.startActivity(installIntent)
            publishState(UpdateState.Idle)
        } catch (e: ActivityNotFoundException) {
            publishState(
                UpdateState.Error(
                    message = appContext.getString(R.string.update_err_no_installer),
                    releaseUrl = releaseUrl,
                ),
            )
        } catch (e: Exception) {
            publishState(
                UpdateState.Error(
                    message = e.message ?: "installer error",
                    releaseUrl = releaseUrl,
                ),
            )
        }
    }

    internal fun handleInstallStatus(appContext: Context, intent: Intent) {
        val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        val rawMsg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty()
        val version = intent.getStringExtra(UpdateInstallReceiver.EXTRA_VERSION).orEmpty().ifEmpty { activeInstallVersion }
        val staged = stagedApkFile(appContext)

        when (status) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java)
                if (confirm == null) {
                    if (staged.isFile) {
                        mainHandler.post { launchFileProviderInstaller(foregroundActivityRef?.get() ?: appContext, staged, activeInstallReleaseUrl) }
                    } else {
                        publishState(UpdateState.Error(appContext.getString(R.string.update_err_invalid_apk), releaseUrl = activeInstallReleaseUrl))
                    }
                    return
                }
                val fg = foregroundActivityRef?.get()
                if (fg != null && !fg.isFinishing && !fg.isDestroyed && launchConfirmIntent(fg, confirm)) {
                    return
                }
                // App is backgrounded — store confirmation intent and notify user so Android 10–14 BAL never drops it.
                pendingConfirmIntent = confirm
                postTapToInstallNotification(appContext, version)
            }

            PackageInstaller.STATUS_SUCCESS -> {
                pendingConfirmIntent = null
                pendingReadyApk = null
                deleteQuietly(staged)
                cancelUpdateNotification(appContext)
                publishState(UpdateState.Idle)
            }

            PackageInstaller.STATUS_FAILURE_ABORTED -> {
                pendingConfirmIntent = null
                publishState(UpdateState.Cancelled)
            }

            PackageInstaller.STATUS_FAILURE_INCOMPATIBLE,
            PackageInstaller.STATUS_FAILURE_CONFLICT -> {
                pendingConfirmIntent = null
                deleteQuietly(staged)
                val isDowngrade = rawMsg.contains("DOWNGRADE", ignoreCase = true)
                if (isDowngrade) {
                    publishState(
                        UpdateState.Error(
                            message = appContext.getString(R.string.update_err_downgrade),
                            releaseUrl = activeInstallReleaseUrl,
                        ),
                    )
                } else {
                    publishState(
                        UpdateState.Error(
                            message = appContext.getString(R.string.update_sig_conflict_body),
                            isSignatureConflict = true,
                            releaseUrl = activeInstallReleaseUrl,
                        ),
                    )
                }
            }

            PackageInstaller.STATUS_FAILURE_STORAGE -> {
                pendingConfirmIntent = null
                deleteQuietly(staged)
                publishState(
                    UpdateState.Error(
                        message = appContext.getString(R.string.update_err_storage),
                        releaseUrl = activeInstallReleaseUrl,
                    ),
                )
            }

            PackageInstaller.STATUS_FAILURE_INVALID -> {
                pendingConfirmIntent = null
                deleteQuietly(staged)
                publishState(
                    UpdateState.Error(
                        message = appContext.getString(R.string.update_err_invalid_apk),
                        releaseUrl = activeInstallReleaseUrl,
                    ),
                )
            }

            else -> {
                pendingConfirmIntent = null
                val detail = rawMsg.ifBlank { "PackageInstaller status $status" }
                publishState(
                    UpdateState.Error(
                        message = detail,
                        canFallbackFileProvider = staged.isFile,
                        apkPath = if (staged.isFile) staged.absolutePath else "",
                        releaseUrl = activeInstallReleaseUrl,
                    ),
                )
            }
        }
    }

    private fun launchConfirmIntent(activity: Activity, confirm: Intent): Boolean {
        return try {
            val copy = Intent(confirm).apply {
                // Keep within current activity when foreground; some OEMs ignore or require NEW_TASK safely.
                removeFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            activity.startActivity(copy)
            true
        } catch (_: Exception) {
            try {
                confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                activity.startActivity(confirm)
                true
            } catch (_: Exception) {
                false
            }
        }
    }

    private data class ArchiveCheckResult(
        val ok: Boolean,
        val errorMessage: String = "",
        val isSignatureConflict: Boolean = false,
    )

    private fun validateArchiveCompatibility(appContext: Context, apkFile: File): ArchiveCheckResult {
        val pm = appContext.packageManager
        val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            PackageManager.GET_SIGNING_CERTIFICATES
        } else {
            @Suppress("DEPRECATION")
            PackageManager.GET_SIGNATURES
        }

        val archiveInfo: PackageInfo = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                pm.getPackageArchiveInfo(apkFile.absolutePath, PackageManager.PackageInfoFlags.of(flags.toLong()))
            } else {
                @Suppress("DEPRECATION")
                pm.getPackageArchiveInfo(apkFile.absolutePath, flags)
            }
        } catch (_: Exception) {
            null
        } ?: return ArchiveCheckResult(false, appContext.getString(R.string.update_err_invalid_apk))

        if (archiveInfo.packageName != appContext.packageName) {
            return ArchiveCheckResult(
                false,
                appContext.getString(R.string.update_err_pkg_mismatch, archiveInfo.packageName, appContext.packageName),
            )
        }

        val installedInfo: PackageInfo? = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                pm.getPackageInfo(appContext.packageName, PackageManager.PackageInfoFlags.of(flags.toLong()))
            } else {
                @Suppress("DEPRECATION")
                pm.getPackageInfo(appContext.packageName, flags)
            }
        } catch (_: Exception) {
            null
        }

        if (installedInfo != null) {
            val installedCode = PackageInfoCompat.getLongVersionCode(installedInfo)
            val archiveCode = PackageInfoCompat.getLongVersionCode(archiveInfo)
            if (archiveCode < installedCode) {
                return ArchiveCheckResult(false, appContext.getString(R.string.update_err_downgrade))
            }

            val installedSigs = extractCertDigests(installedInfo)
            val archiveSigs = extractCertDigests(archiveInfo)
            if (installedSigs.isNotEmpty() && archiveSigs.isNotEmpty() && installedSigs.intersect(archiveSigs).isEmpty()) {
                return ArchiveCheckResult(
                    ok = false,
                    errorMessage = appContext.getString(R.string.update_sig_conflict_body),
                    isSignatureConflict = true,
                )
            }
        }
        return ArchiveCheckResult(true)
    }

    private fun extractCertDigests(info: PackageInfo): Set<String> {
        val signatures = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val si = info.signingInfo
            if (si != null) {
                if (si.hasMultipleSigners()) si.apkContentsSigners else (si.signingCertificateHistory ?: si.apkContentsSigners)
            } else {
                null
            }
        } else {
            @Suppress("DEPRECATION")
            info.signatures
        } ?: return emptySet()

        return signatures.mapNotNull { sig ->
            try {
                sha256Hex(sig.toByteArray())
            } catch (_: Exception) {
                null
            }
        }.toSet()
    }

    private fun ensureNotificationChannel(appContext: Context) {
        val nm = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        if (nm.getNotificationChannel(UPDATE_CHANNEL_ID) != null) return
        val channel = NotificationChannel(
            UPDATE_CHANNEL_ID,
            appContext.getString(R.string.update_notif_channel),
            NotificationManager.IMPORTANCE_HIGH,
        )
        nm.createNotificationChannel(channel)
    }

    private fun postTapToInstallNotification(appContext: Context, version: String) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                appContext,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) return
        }
        try {
            ensureNotificationChannel(appContext)
            val openIntent = Intent(appContext, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
            val pi = PendingIntent.getActivity(
                appContext,
                UPDATE_NOTIFICATION_ID,
                openIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val label = version.ifBlank { BuildConfig.VERSION_NAME }
            val notif = NotificationCompat.Builder(appContext, UPDATE_CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_zoltool_notification)
                .setContentTitle(appContext.getString(R.string.update_notif_ready_title, label))
                .setContentText(appContext.getString(R.string.update_notif_ready_body))
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setAutoCancel(true)
                .setContentIntent(pi)
                .build()
            NotificationManagerCompat.from(appContext).notify(UPDATE_NOTIFICATION_ID, notif)
        } catch (_: SecurityException) {
        } catch (_: Exception) {
        }
    }

    private fun cancelUpdateNotification(context: Context) {
        try {
            NotificationManagerCompat.from(context.applicationContext).cancel(UPDATE_NOTIFICATION_ID)
        } catch (_: Exception) {
        }
    }

    private fun stagedApkFile(context: Context): File =
        File(File(context.applicationContext.filesDir, UPDATES_SUBDIR), STAGED_APK_NAME)

    private fun cleanupLegacyExternalApks(appContext: Context) {
        val legacyId = ZolToolPrefs.getLastUpdateDownloadId(appContext)
        if (legacyId > 0L) {
            try {
                val dm = appContext.getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager
                dm?.remove(legacyId)
            } catch (_: Exception) {
            }
            ZolToolPrefs.setLastUpdateDownloadId(appContext, -1L)
        }
        val extDir = appContext.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
        if (extDir != null && extDir.isDirectory) {
            extDir.listFiles()?.forEach { file ->
                val lower = file.name.lowercase(Locale.US)
                if (file.isFile && lower.startsWith("zoltool") && lower.endsWith(".apk")) {
                    deleteQuietly(file)
                }
            }
        }
    }

    private fun hasZipMagic(file: File): Boolean {
        return try {
            FileInputStream(file).use { input ->
                val header = ByteArray(4)
                val read = input.read(header)
                read == 4 &&
                    header[0] == 0x50.toByte() &&
                    header[1] == 0x4B.toByte() &&
                    header[2] == 0x03.toByte() &&
                    header[3] == 0x04.toByte()
            }
        } catch (_: Exception) {
            false
        }
    }

    private fun computeSha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(64 * 1024)
        FileInputStream(file).use { input ->
            while (true) {
                val read = input.read(buf)
                if (read == -1) break
                digest.update(buf, 0, read)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    private fun deleteQuietly(file: File) {
        try {
            if (file.exists()) file.delete()
        } catch (_: Exception) {
        }
    }

    private class DownloadCancelledException : IOException("Download cancelled")
}
