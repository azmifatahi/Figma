package com.zoltool.proautomation

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.zoltool.app.R
import com.zoltool.app.ThemeAndLocaleHelper
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.util.Locale
import java.util.concurrent.CopyOnWriteArraySet
import kotlin.math.abs
import kotlin.math.min

/**
 * Isolated hands-free voice command listener using Android's [SpeechRecognizer].
 * Supports Arabic & English keywords for app-scoped scrolling and custom voice actions.
 */
class VoiceCommandService : Service() {

    data class VoiceStatus(
        val isListening: Boolean = false,
        val ready: Boolean = false,
        val lastHeard: String = "",
        val lastAction: String = "",
        val info: String = "",
        val error: String = "",
        val locale: String = "",
        val activeApp: String = "",
    )

    companion object {
        private const val CHANNEL_ID = "zoltool_pro_voice_channel"
        private const val NOTIFICATION_ID = 4102
        private const val ACTION_START = "com.zoltool.proautomation.VOICE_START"
        private const val ACTION_STOP = "com.zoltool.proautomation.VOICE_STOP"
        private const val ACTION_RELOAD_CONFIG = "com.zoltool.proautomation.VOICE_RELOAD_CONFIG"

        private const val TRIGGER_COOLDOWN_MS = 700L
        private const val READY_WATCHDOG_MS = 10_000L
        private const val MAX_SESSION_WATCHDOG_MS = 45_000L
        private const val NOTIF_UPDATE_THROTTLE_MS = 850L

        // API 31+ SpeechRecognizer error codes declared explicitly for InlinedApi cleanliness on API 26+.
        private const val ERR_TOO_MANY_REQUESTS = 10
        private const val ERR_SERVER_DISCONNECTED = 11
        private const val ERR_LANGUAGE_NOT_SUPPORTED = 12
        private const val ERR_LANGUAGE_UNAVAILABLE = 13

        private val ARABIC_COUNTRIES = setOf(
            "EG", "SD", "SA", "AE", "KW", "QA", "BH", "OM", "JO", "LB", "IQ", "SY", "YE", "LY", "TN", "DZ", "MA", "PS",
        )

        @Volatile
        var currentStatus: VoiceStatus = VoiceStatus()
            private set

        @Volatile
        private var serviceRunning: Boolean = false

        private val mainHandler = Handler(Looper.getMainLooper())
        private val listeners = CopyOnWriteArraySet<(VoiceStatus) -> Unit>()

        fun addListener(listener: (VoiceStatus) -> Unit) {
            listeners.add(listener)
        }

        fun removeListener(listener: (VoiceStatus) -> Unit) {
            listeners.remove(listener)
        }

        private fun emitStatus(status: VoiceStatus) {
            currentStatus = status
            mainHandler.post { listeners.forEach { it.invoke(status) } }
        }

        fun hasAudioPermission(context: Context): Boolean =
            ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED

        fun isRecognizerSupported(context: Context): Boolean {
            if (SpeechRecognizer.isRecognitionAvailable(context)) return true
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                return try {
                    SpeechRecognizer.isOnDeviceRecognitionAvailable(context)
                } catch (_: Exception) {
                    false
                }
            }
            return false
        }

        fun start(context: Context): Boolean {
            val appCtx = context.applicationContext
            if (!ProAccessManager.isFeatureEnabled(appCtx, ProAccessManager.Feature.VOICE_COMMANDS)) {
                return false
            }
            if (!hasAudioPermission(appCtx)) return false
            if (!isRecognizerSupported(appCtx)) {
                emitStatus(VoiceStatus(isListening = false, error = appCtx.getString(R.string.pro_voice_unavailable)))
                return false
            }
            val intent = Intent(appCtx, VoiceCommandService::class.java).apply { action = ACTION_START }
            return try {
                ContextCompat.startForegroundService(appCtx, intent)
                true
            } catch (e: Exception) {
                emitStatus(
                    VoiceStatus(
                        isListening = false,
                        error = appCtx.getString(R.string.pro_voice_err_start, e.message ?: ""),
                    ),
                )
                false
            }
        }

        fun reloadConfig(context: Context) {
            if (!serviceRunning && !currentStatus.isListening) return
            val appCtx = context.applicationContext
            val intent = Intent(appCtx, VoiceCommandService::class.java).apply { action = ACTION_RELOAD_CONFIG }
            try {
                appCtx.startService(intent)
            } catch (_: Exception) {
                // Ignore if service already stopped or background start restricted.
            }
        }

        fun stop(context: Context) {
            try {
                context.applicationContext.stopService(Intent(context.applicationContext, VoiceCommandService::class.java))
            } catch (_: Exception) {
            }
            emitStatus(currentStatus.copy(isListening = false, ready = false))
        }
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private var uiCtx: Context? = null
    private var recognizer: SpeechRecognizer? = null
    private var usingOnDeviceRecognizer = false
    private var shouldListen = false
    private var isInForeground = false
    private var activeSessionId = 0L
    private var sessionConsumed = false
    private var consecutiveErrors = 0
    private var localeFallbackIndex = 0
    private var lastConfiguredLang = ""
    private var lastTriggerKey = ""
    private var lastTriggerMs = 0L
    private var lastNotifUpdateMs = 0L
    private var lastActionAtMs = 0L

    // Optional compact floating mic indicator pill (shown only when overlay permission is granted).
    private var windowManager: WindowManager? = null
    private var pillView: View? = null
    private var pillDot: View? = null
    private var pillLabel: TextView? = null

    private val refreshPillRunnable = Runnable {
        if (shouldListen) renderFloatingPill(currentStatus)
    }

    private var pendingRecreate = false
    private val restartRunnable = Runnable {
        if (shouldListen) {
            val recreate = pendingRecreate
            pendingRecreate = false
            startListeningSession(recreateRecognizer = recreate)
        }
    }

    private val watchdogRunnable = Runnable {
        if (!shouldListen) return@Runnable
        consecutiveErrors++
        updateStatusAndUi(
            currentStatus.copy(
                isListening = true,
                ready = false,
                info = localizedString(R.string.pro_voice_reconnecting),
            ),
        )
        startListeningSession(recreateRecognizer = true)
    }

    private fun localizedCtx(): Context {
        return uiCtx ?: ThemeAndLocaleHelper.createOverlayContext(this).also { uiCtx = it }
    }

    private fun localizedString(resId: Int, vararg args: Any): String {
        val ctx = localizedCtx()
        return if (args.isEmpty()) ctx.getString(resId) else ctx.getString(resId, *args)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        serviceRunning = true
        windowManager = getSystemService(WindowManager::class.java)
        uiCtx = ThemeAndLocaleHelper.createOverlayContext(this)
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        uiCtx = ThemeAndLocaleHelper.createOverlayContext(this)
        val action = intent?.action

        if (action == ACTION_STOP || !hasAudioPermission(this)) {
            shouldListen = false
            emitStatus(currentStatus.copy(isListening = false, ready = false))
            stopSelf()
            return START_NOT_STICKY
        }

        if (action == ACTION_RELOAD_CONFIG) {
            if (!shouldListen) return START_NOT_STICKY
            val cfg = ProAutomationStorage.loadVoiceScrollConfig(this)
            syncFloatingPillVisibility(cfg)
            if (cfg.language != lastConfiguredLang) {
                lastConfiguredLang = cfg.language
                localeFallbackIndex = 0
                consecutiveErrors = 0
                startListeningSession(recreateRecognizer = true)
            } else {
                renderFloatingPill(currentStatus)
            }
            return START_NOT_STICKY
        }

        if (!ProAccessManager.isFeatureEnabled(this, ProAccessManager.Feature.VOICE_COMMANDS)) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (!isRecognizerSupported(this)) {
            emitStatus(VoiceStatus(isListening = false, error = localizedString(R.string.pro_voice_unavailable)))
            stopSelf()
            return START_NOT_STICKY
        }

        if (!isInForeground && !startForegroundCompat(localizedString(R.string.pro_voice_notif_text))) {
            stopSelf()
            return START_NOT_STICKY
        }

        val cfg = ProAutomationStorage.loadVoiceScrollConfig(this)
        lastConfiguredLang = cfg.language
        localeFallbackIndex = 0
        consecutiveErrors = 0
        shouldListen = true
        syncFloatingPillVisibility(cfg)
        updateStatusAndUi(
            VoiceStatus(
                isListening = true,
                ready = false,
                info = localizedString(R.string.pro_voice_starting),
                locale = currentLocaleTag(cfg.language),
            ),
            forceNotif = true,
        )
        mainHandler.post { startListeningSession(recreateRecognizer = recognizer == null) }
        // Use START_NOT_STICKY so Android 14+ never crashes restarting a microphone FGS from background.
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        shouldListen = false
        serviceRunning = false
        isInForeground = false
        activeSessionId++
        mainHandler.removeCallbacksAndMessages(null)
        serviceScope.cancel()
        destroyRecognizer()
        removeFloatingPill()
        emitStatus(currentStatus.copy(isListening = false, ready = false))
        super.onDestroy()
    }

    private fun buildNotification(text: String): Notification {
        val stopPending = PendingIntent.getService(
            this,
            902,
            Intent(this, VoiceCommandService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val openPending = PendingIntent.getActivity(
            this,
            903,
            Intent(this, ProAutomationActivity::class.java).apply {
                putExtra(ProAutomationActivity.EXTRA_INITIAL_TAB, 1)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_zoltool_notification)
            .setContentTitle(localizedString(R.string.pro_voice_notif_title))
            .setContentText(text)
            .setContentIntent(openPending)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .addAction(0, localizedString(R.string.btn_stop), stopPending)
            .build()
    }

    private fun startForegroundCompat(text: String): Boolean {
        return try {
            val notification = buildNotification(text)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
            isInForeground = true
            lastNotifUpdateMs = SystemClock.uptimeMillis()
            true
        } catch (e: Exception) {
            emitStatus(
                VoiceStatus(
                    isListening = false,
                    error = localizedString(R.string.pro_voice_err_start, e.message ?: ""),
                ),
            )
            false
        }
    }

    private fun createNotificationChannel() {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            localizedString(R.string.pro_voice_notif_title),
            NotificationManager.IMPORTANCE_LOW,
        ).apply { setShowBadge(false) }
        nm.createNotificationChannel(channel)
    }

    private fun updateStatusAndUi(status: VoiceStatus, forceNotif: Boolean = false) {
        emitStatus(status)
        mainHandler.post {
            renderFloatingPill(status)
            if (!isInForeground || !shouldListen) return@post
            val now = SystemClock.uptimeMillis()
            if (!forceNotif && (now - lastNotifUpdateMs) < NOTIF_UPDATE_THROTTLE_MS) return@post
            lastNotifUpdateMs = now
            val line = when {
                status.error.isNotBlank() -> status.error
                status.lastAction.isNotBlank() && status.lastHeard.isNotBlank() ->
                    "\"${status.lastHeard}\" → ${status.lastAction}"
                status.info.isNotBlank() -> status.info
                status.lastHeard.isNotBlank() -> localizedString(R.string.pro_voice_last_heard, status.lastHeard)
                status.ready -> localizedString(R.string.pro_voice_notif_text)
                else -> localizedString(R.string.pro_voice_starting)
            }
            try {
                getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, buildNotification(line))
            } catch (_: SecurityException) {
                // Ignore if POST_NOTIFICATIONS is not granted.
            }
        }
    }

    private fun resolveLocaleFallbackChain(langPref: String): List<String> {
        val sys = Locale.getDefault()
        val sysTag = sys.toLanguageTag()
        val appIsAr = ThemeAndLocaleHelper.getSavedLanguage(this) == ThemeAndLocaleHelper.LANG_AR
        val preferredAr = if (sys.language.equals("ar", ignoreCase = true) && sys.country.uppercase(Locale.US) in ARABIC_COUNTRIES) {
            sysTag
        } else {
            "ar-EG"
        }
        return when (langPref) {
            "ar" -> listOf(preferredAr, "ar-SA", "ar-EG", "ar", "")
            "en" -> listOf("en-US", "en-GB", "en", "")
            else -> if (appIsAr || sys.language.equals("ar", ignoreCase = true)) {
                listOf(preferredAr, "ar-SA", "ar-EG", "ar", "en-US", "")
            } else {
                listOf("en-US", "en-GB", "en", "")
            }
        }.distinct()
    }

    private fun currentLocaleTag(langPref: String): String {
        val chain = resolveLocaleFallbackChain(langPref)
        val idx = localeFallbackIndex.coerceIn(0, chain.lastIndex)
        return chain[idx]
    }

    private fun ensureRecognizer(forceRecreate: Boolean): SpeechRecognizer? {
        if (forceRecreate) destroyRecognizer()
        recognizer?.let { return it }

        val created = try {
            if (SpeechRecognizer.isRecognitionAvailable(this)) {
                usingOnDeviceRecognizer = false
                SpeechRecognizer.createSpeechRecognizer(this)
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                SpeechRecognizer.isOnDeviceRecognitionAvailable(this)
            ) {
                usingOnDeviceRecognizer = true
                SpeechRecognizer.createOnDeviceSpeechRecognizer(this)
            } else {
                null
            }
        } catch (e: Exception) {
            updateStatusAndUi(
                VoiceStatus(isListening = false, error = e.message ?: localizedString(R.string.pro_voice_unavailable)),
                forceNotif = true,
            )
            null
        }
        recognizer = created
        return created
    }

    private fun startListeningSession(recreateRecognizer: Boolean) {
        if (!shouldListen) return
        mainHandler.removeCallbacks(restartRunnable)
        mainHandler.removeCallbacks(watchdogRunnable)

        val sr = ensureRecognizer(forceRecreate = recreateRecognizer)
        if (sr == null) {
            if (!isRecognizerSupported(this)) {
                shouldListen = false
                stopSelf()
            } else {
                scheduleRestart(2500L, recreate = true)
            }
            return
        }

        val sid = ++activeSessionId
        sessionConsumed = false
        val cfg = ProAutomationStorage.loadVoiceScrollConfig(this)
        val localeTag = currentLocaleTag(cfg.language)

        sr.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {
                if (sid != activeSessionId || !shouldListen) return
                consecutiveErrors = 0
                mainHandler.removeCallbacks(watchdogRunnable)
                mainHandler.postDelayed(watchdogRunnable, MAX_SESSION_WATCHDOG_MS)
                val clearInfo = if (currentStatus.info == localizedString(R.string.pro_voice_starting) ||
                    currentStatus.info == localizedString(R.string.pro_voice_reconnecting)
                ) {
                    ""
                } else {
                    currentStatus.info
                }
                updateStatusAndUi(
                    currentStatus.copy(
                        isListening = true,
                        ready = true,
                        info = clearInfo,
                        error = "",
                        locale = localeTag,
                    ),
                )
            }

            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(eventType: Int, params: Bundle?) {}

            override fun onPartialResults(partialResults: Bundle?) {
                if (sid != activeSessionId || !shouldListen || sessionConsumed) return
                val list = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: return
                handleRecognized(list, isPartial = true)
            }

            override fun onResults(results: Bundle?) {
                if (sid != activeSessionId || !shouldListen) return
                mainHandler.removeCallbacks(watchdogRunnable)
                if (!sessionConsumed) {
                    val list = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: emptyList()
                    handleRecognized(list, isPartial = false)
                }
                scheduleRestart(280L, recreate = false)
            }

            override fun onError(error: Int) {
                if (sid != activeSessionId || !shouldListen) return
                mainHandler.removeCallbacks(watchdogRunnable)
                if (sessionConsumed) {
                    scheduleRestart(280L, recreate = false)
                    return
                }
                when (error) {
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> {
                        shouldListen = false
                        updateStatusAndUi(
                            VoiceStatus(isListening = false, error = localizedString(R.string.pro_voice_perm_required)),
                            forceNotif = true,
                        )
                        stopSelf()
                    }

                    SpeechRecognizer.ERROR_NO_MATCH,
                    SpeechRecognizer.ERROR_SPEECH_TIMEOUT,
                    -> {
                        // Normal silence/background noise: restart promptly reusing the same recognizer.
                        consecutiveErrors = 0
                        scheduleRestart(350L, recreate = false)
                    }

                    ERR_LANGUAGE_NOT_SUPPORTED,
                    ERR_LANGUAGE_UNAVAILABLE,
                    -> {
                        val chain = resolveLocaleFallbackChain(cfg.language)
                        if (localeFallbackIndex + 1 < chain.size) {
                            localeFallbackIndex++
                            updateStatusAndUi(
                                currentStatus.copy(
                                    isListening = true,
                                    ready = false,
                                    info = localizedString(R.string.pro_voice_reconnecting),
                                    error = "",
                                    locale = currentLocaleTag(cfg.language),
                                ),
                            )
                            scheduleRestart(450L, recreate = true)
                        } else {
                            consecutiveErrors++
                            updateStatusAndUi(
                                currentStatus.copy(
                                    isListening = true,
                                    ready = false,
                                    error = describeSpeechError(error),
                                ),
                                forceNotif = true,
                            )
                            scheduleRestart(backoffMs(1800L), recreate = true)
                        }
                    }

                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY,
                    SpeechRecognizer.ERROR_CLIENT,
                    ERR_SERVER_DISCONNECTED,
                    ERR_TOO_MANY_REQUESTS,
                    SpeechRecognizer.ERROR_AUDIO,
                    -> {
                        consecutiveErrors++
                        val errText = if (error == SpeechRecognizer.ERROR_AUDIO || consecutiveErrors >= 2) {
                            describeSpeechError(error)
                        } else {
                            ""
                        }
                        updateStatusAndUi(
                            currentStatus.copy(
                                isListening = true,
                                ready = false,
                                info = if (errText.isEmpty()) localizedString(R.string.pro_voice_reconnecting) else "",
                                error = errText,
                            ),
                            forceNotif = errText.isNotEmpty(),
                        )
                        scheduleRestart(backoffMs(900L), recreate = true)
                    }

                    SpeechRecognizer.ERROR_NETWORK,
                    SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
                    SpeechRecognizer.ERROR_SERVER,
                    -> {
                        consecutiveErrors++
                        updateStatusAndUi(
                            currentStatus.copy(
                                isListening = true,
                                ready = false,
                                error = describeSpeechError(error),
                            ),
                            forceNotif = true,
                        )
                        scheduleRestart(backoffMs(2000L), recreate = consecutiveErrors >= 2)
                    }

                    else -> {
                        consecutiveErrors++
                        updateStatusAndUi(
                            currentStatus.copy(
                                isListening = true,
                                ready = false,
                                error = describeSpeechError(error),
                            ),
                        )
                        scheduleRestart(backoffMs(1200L), recreate = consecutiveErrors >= 2)
                    }
                }
            }
        })

        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            if (localeTag.isNotBlank()) {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, localeTag)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, localeTag)
            }
            // Allow Android's recognizer to return bilingual words (e.g. "next" during Arabic mode).
            putExtra(RecognizerIntent.EXTRA_ONLY_RETURN_LANGUAGE_PREFERENCE, false)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, packageName)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_MINIMUM_LENGTH_MILLIS, 1500L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1200L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 900L)
        }
        try {
            sr.startListening(intent)
            mainHandler.postDelayed(watchdogRunnable, READY_WATCHDOG_MS)
        } catch (e: Exception) {
            consecutiveErrors++
            updateStatusAndUi(
                currentStatus.copy(
                    isListening = true,
                    ready = false,
                    error = e.message ?: describeSpeechError(SpeechRecognizer.ERROR_CLIENT),
                ),
            )
            scheduleRestart(backoffMs(1200L), recreate = true)
        }
    }

    private fun backoffMs(baseMs: Long): Long {
        val factor = 1L shl (consecutiveErrors - 1).coerceIn(0, 3)
        return min(baseMs * factor, 5500L)
    }

    private fun describeSpeechError(code: Int): String = when (code) {
        SpeechRecognizer.ERROR_AUDIO -> localizedString(R.string.pro_voice_err_audio)
        SpeechRecognizer.ERROR_NETWORK,
        SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
        -> localizedString(R.string.pro_voice_err_network)
        SpeechRecognizer.ERROR_SERVER,
        ERR_SERVER_DISCONNECTED,
        -> localizedString(R.string.pro_voice_err_server)
        SpeechRecognizer.ERROR_RECOGNIZER_BUSY,
        ERR_TOO_MANY_REQUESTS,
        -> localizedString(R.string.pro_voice_err_busy)
        ERR_LANGUAGE_NOT_SUPPORTED,
        ERR_LANGUAGE_UNAVAILABLE,
        -> localizedString(R.string.pro_voice_err_language)
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> localizedString(R.string.pro_voice_perm_required)
        else -> localizedString(R.string.pro_voice_err_generic, code)
    }

    private fun scheduleRestart(delayMs: Long, recreate: Boolean) {
        if (!shouldListen) return
        pendingRecreate = pendingRecreate || recreate
        mainHandler.removeCallbacks(restartRunnable)
        mainHandler.postDelayed(restartRunnable, delayMs)
    }

    private fun resetSessionAfterTrigger() {
        sessionConsumed = true
        activeSessionId++
        mainHandler.removeCallbacks(watchdogRunnable)
        try {
            recognizer?.cancel()
        } catch (_: Exception) {
            scheduleRestart(350L, recreate = true)
            return
        }
        scheduleRestart(300L, recreate = false)
    }

    private fun destroyRecognizer() {
        activeSessionId++
        mainHandler.removeCallbacks(watchdogRunnable)
        recognizer?.let { sr ->
            try {
                sr.cancel()
            } catch (_: Exception) {
            }
            try {
                sr.destroy()
            } catch (_: Exception) {
            }
        }
        recognizer = null
        usingOnDeviceRecognizer = false
    }

    private fun resolveAppDisplayName(pkg: String?): String {
        if (pkg.isNullOrBlank()) return "?"
        return try {
            val ai = packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(ai).toString()
        } catch (_: Exception) {
            pkg
        }
    }

    private fun handleRecognized(candidates: List<String>, isPartial: Boolean) {
        val top = candidates.firstOrNull { it.isNotBlank() }?.trim() ?: return
        val scrollConfig = ProAutomationStorage.loadVoiceScrollConfig(this)
        val commands = ProAutomationStorage.loadVoiceCommands(this)
        val svc = ProAccessibilityService.instance
        val fgPkg = svc?.resolveActiveForegroundPackage() ?: ProAccessibilityService.currentForegroundPackage

        val match = VoiceCommandMatcher.match(
            spokenCandidates = candidates,
            foregroundPackage = fgPkg,
            scrollConfig = scrollConfig,
            commands = commands,
            isPartial = isPartial,
            selfPackage = packageName,
        )

        if (match == null) {
            // Surface live partial/final speech AND helpful diagnostic when user speaks a scroll word
            // while still inside ZolTool, with voice scroll off, or inside an unselected app.
            val scrollCandidate = VoiceCommandMatcher.matchScrollKeywordOnly(candidates, scrollConfig)
            val infoHint = when {
                scrollCandidate != null && !scrollConfig.enabled ->
                    localizedString(R.string.pro_voice_hint_scroll_off)
                scrollCandidate != null && svc == null ->
                    ""
                scrollCandidate != null && fgPkg.equals(packageName, ignoreCase = true) ->
                    localizedString(R.string.pro_voice_hint_open_target)
                scrollCandidate != null && !VoiceCommandMatcher.isTargetPackageAllowed(fgPkg, scrollConfig, packageName) ->
                    localizedString(R.string.pro_voice_hint_wrong_app, resolveAppDisplayName(fgPkg))
                else -> if (isPartial) currentStatus.info else ""
            }
            val errHint = if (scrollCandidate != null && svc == null) {
                localizedString(R.string.pro_a11y_required_short)
            } else {
                ""
            }
            updateStatusAndUi(
                currentStatus.copy(
                    isListening = true,
                    ready = true,
                    lastHeard = top,
                    info = infoHint,
                    error = errHint,
                    activeApp = fgPkg.orEmpty(),
                ),
                forceNotif = !isPartial && (infoHint.isNotEmpty() || errHint.isNotEmpty()),
            )
            return
        }

        val triggerKey = when (match) {
            is VoiceMatch.ScrollDown -> "SCROLL_DOWN"
            is VoiceMatch.ScrollUp -> "SCROLL_UP"
            is VoiceMatch.Command -> "CMD:${match.command.id}"
        }
        val now = System.currentTimeMillis()
        if (triggerKey == lastTriggerKey && (now - lastTriggerMs) < TRIGGER_COOLDOWN_MS) {
            if (isPartial) resetSessionAfterTrigger()
            return
        }
        lastTriggerKey = triggerKey
        lastTriggerMs = now

        executeMatch(match, top, scrollConfig, fgPkg.orEmpty())
        if (isPartial) {
            resetSessionAfterTrigger()
        } else {
            sessionConsumed = true
        }
    }

    private fun executeMatch(
        match: VoiceMatch,
        heard: String,
        scrollConfig: VoiceScrollConfig,
        activeApp: String,
    ) {
        val svc = ProAccessibilityService.instance
        val locale = currentLocaleTag(scrollConfig.language)

        fun reportScroll(actionLabel: String, down: Boolean) {
            if (svc == null) {
                updateStatusAndUi(
                    VoiceStatus(true, true, heard, "", "", localizedString(R.string.pro_a11y_required_short), locale, activeApp),
                    forceNotif = true,
                )
                return
            }
            updateStatusAndUi(
                VoiceStatus(true, true, heard, actionLabel, "", "", locale, activeApp),
                forceNotif = true,
            )
            lastActionAtMs = SystemClock.uptimeMillis()
            mainHandler.removeCallbacks(refreshPillRunnable)
            mainHandler.postDelayed(refreshPillRunnable, 2100L)
            val callback: (Boolean) -> Unit = { ok ->
                if (!ok && shouldListen) {
                    updateStatusAndUi(
                        currentStatus.copy(
                            lastHeard = heard,
                            lastAction = "",
                            error = localizedString(R.string.pro_voice_err_gesture_failed),
                        ),
                        forceNotif = true,
                    )
                }
            }
            if (down) {
                svc.performScrollDown(scrollConfig.swipeDurationMs, callback)
            } else {
                svc.performScrollUp(scrollConfig.swipeDurationMs, callback)
            }
        }

        when (match) {
            is VoiceMatch.ScrollDown -> reportScroll(localizedString(R.string.pro_voice_act_scroll_down), down = true)
            is VoiceMatch.ScrollUp -> reportScroll(localizedString(R.string.pro_voice_act_scroll_up), down = false)
            is VoiceMatch.Command -> {
                val cmd = match.command
                when (cmd.actionType) {
                    VoiceActionType.SCROLL_DOWN -> reportScroll(cmd.name, down = true)
                    VoiceActionType.SCROLL_UP -> reportScroll(cmd.name, down = false)
                    VoiceActionType.OPEN_APP -> {
                        val ok = ProAccessibilityService.openApp(this, cmd.targetPackage)
                        updateStatusAndUi(
                            VoiceStatus(
                                true,
                                true,
                                heard,
                                if (ok) cmd.name else "",
                                "",
                                if (ok) "" else localizedString(R.string.pro_err_open_app),
                                locale,
                                activeApp,
                            ),
                            forceNotif = true,
                        )
                    }

                    VoiceActionType.RUN_LOCAL_MACRO -> {
                        val macro = ProAutomationStorage.getGestureMacroById(this, cmd.localMacroId)
                        if (macro != null && svc != null) {
                            ProAccessibilityService.playMacro(this, macro)
                            updateStatusAndUi(
                                VoiceStatus(true, true, heard, cmd.name, "", "", locale, activeApp),
                                forceNotif = true,
                            )
                        } else {
                            updateStatusAndUi(
                                VoiceStatus(true, true, heard, "", "", localizedString(R.string.pro_a11y_required_short), locale, activeApp),
                                forceNotif = true,
                            )
                        }
                    }

                    VoiceActionType.WHATSAPP_SEND -> {
                        if (svc == null) {
                            updateStatusAndUi(
                                VoiceStatus(true, true, heard, "", "", localizedString(R.string.pro_a11y_required_short), locale, activeApp),
                                forceNotif = true,
                            )
                            return
                        }
                        updateStatusAndUi(
                            VoiceStatus(true, true, heard, cmd.name, "", "", locale, activeApp),
                            forceNotif = true,
                        )
                        serviceScope.launch {
                            val (ok, err) = svc.sendWhatsAppMessageSuspend(
                                phone = cmd.contactPhone,
                                contactName = cmd.contactName,
                                exactMessageText = cmd.messageText,
                            )
                            if (!ok && shouldListen) {
                                updateStatusAndUi(
                                    currentStatus.copy(error = err ?: localizedString(R.string.pro_err_whatsapp)),
                                    forceNotif = true,
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    // --- Optional compact floating mic status pill ---

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()

    private fun syncFloatingPillVisibility(cfg: VoiceScrollConfig) {
        if (shouldListen && cfg.showFloatingIndicator && Settings.canDrawOverlays(this)) {
            if (pillView == null) showFloatingPill()
        } else {
            removeFloatingPill()
        }
    }

    @SuppressLint("ClickableViewAccessibility", "RtlHardcoded")
    private fun showFloatingPill() {
        val wm = windowManager ?: return
        val ctx = localizedCtx()
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(6), dp(8), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(Color.parseColor("#E60F172A"))
                setStroke(dp(1), Color.parseColor("#5538BDF8"))
                cornerRadius = dp(20).toFloat()
            }
            elevation = dp(8).toFloat()
        }

        val dot = View(ctx).apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.parseColor("#F59E0B"))
            }
        }
        container.addView(dot, LinearLayout.LayoutParams(dp(9), dp(9)).apply { marginEnd = dp(7) })

        val label = TextView(ctx).apply {
            text = localizedString(R.string.pro_voice_pill_listening)
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            maxWidth = dp(180)
        }
        container.addView(label, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { marginEnd = dp(8) })

        val btnClose = TextView(ctx).apply {
            text = "✕"
            setTextColor(Color.parseColor("#FCA5A5"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(dp(6), dp(2), dp(6), dp(2))
            isClickable = true
            isFocusable = true
            setOnClickListener {
                shouldListen = false
                stopSelf()
            }
        }
        container.addView(btnClose)

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.LEFT
            x = dp(12)
            y = dp(72)
        }

        var initX = 0
        var initY = 0
        var touchX = 0f
        var touchY = 0f
        var dragged = false
        label.setOnTouchListener { _, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    initX = params.x
                    initY = params.y
                    touchX = ev.rawX
                    touchY = ev.rawY
                    dragged = false
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (ev.rawX - touchX).toInt()
                    val dy = (ev.rawY - touchY).toInt()
                    if (abs(dx) > dp(4) || abs(dy) > dp(4)) dragged = true
                    if (dragged) {
                        params.x = initX + dx
                        params.y = initY + dy
                        try {
                            wm.updateViewLayout(container, params)
                        } catch (_: Exception) {
                        }
                    }
                    true
                }
                else -> false
            }
        }

        try {
            wm.addView(container, params)
            pillView = container
            pillDot = dot
            pillLabel = label
        } catch (_: Exception) {
            // Non-fatal if overlay permission was revoked concurrently.
        }
    }

    private fun renderFloatingPill(status: VoiceStatus) {
        val label = pillLabel ?: return
        val dot = pillDot ?: return
        val dotColor = when {
            status.error.isNotBlank() -> "#EF4444"
            status.ready -> "#22C55E"
            else -> "#F59E0B"
        }
        (dot.background as? GradientDrawable)?.setColor(Color.parseColor(dotColor))
        val showRecentAction = status.lastAction.isNotBlank() &&
            (SystemClock.uptimeMillis() - lastActionAtMs) < 2000L
        label.text = when {
            status.error.isNotBlank() -> status.error
            showRecentAction -> "✓ ${status.lastAction}"
            status.info.isNotBlank() -> status.info
            status.ready -> localizedString(R.string.pro_voice_pill_listening)
            else -> localizedString(R.string.pro_voice_starting)
        }
    }

    private fun removeFloatingPill() {
        val v = pillView ?: return
        pillView = null
        pillDot = null
        pillLabel = null
        try {
            windowManager?.removeView(v)
        } catch (_: Exception) {
        }
    }
}
