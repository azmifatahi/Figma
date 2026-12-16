package com.zoltool.proautomation

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.zoltool.app.R
import com.zoltool.app.ThemeAndLocaleHelper
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.util.concurrent.CopyOnWriteArraySet

/**
 * Isolated hands-free voice command listener using Android's [SpeechRecognizer].
 * Supports Arabic & English keywords for app-scoped scrolling and custom voice actions.
 */
class VoiceCommandService : Service() {

    data class VoiceStatus(
        val isListening: Boolean = false,
        val lastHeard: String = "",
        val lastAction: String = "",
        val error: String = "",
    )

    companion object {
        private const val CHANNEL_ID = "zoltool_pro_voice_channel"
        private const val NOTIFICATION_ID = 4102
        private const val ACTION_START = "com.zoltool.proautomation.VOICE_START"
        private const val ACTION_STOP = "com.zoltool.proautomation.VOICE_STOP"
        private const val TRIGGER_COOLDOWN_MS = 1100L

        @Volatile
        var currentStatus: VoiceStatus = VoiceStatus()
            private set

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

        fun start(context: Context): Boolean {
            if (!ProAccessManager.isFeatureEnabled(context, ProAccessManager.Feature.VOICE_COMMANDS)) {
                return false
            }
            if (!hasAudioPermission(context)) return false
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                emitStatus(VoiceStatus(isListening = false, error = context.getString(R.string.pro_voice_unavailable)))
                return false
            }
            val intent = Intent(context, VoiceCommandService::class.java).apply { action = ACTION_START }
            ContextCompat.startForegroundService(context, intent)
            return true
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, VoiceCommandService::class.java))
            } catch (_: Exception) {
            }
            emitStatus(currentStatus.copy(isListening = false))
        }
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var recognizer: SpeechRecognizer? = null
    private var shouldListen = false
    private var lastTriggerKey = ""
    private var lastTriggerMs = 0L

    private val restartRunnable = Runnable {
        if (shouldListen) startListeningSession()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP || !hasAudioPermission(this)) {
            shouldListen = false
            emitStatus(currentStatus.copy(isListening = false))
            stopSelf()
            return START_NOT_STICKY
        }
        if (!ProAccessManager.isFeatureEnabled(this, ProAccessManager.Feature.VOICE_COMMANDS)) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            emitStatus(VoiceStatus(isListening = false, error = getString(R.string.pro_voice_unavailable)))
            stopSelf()
            return START_NOT_STICKY
        }

        startForegroundCompat()
        shouldListen = true
        emitStatus(VoiceStatus(isListening = true, lastHeard = "", lastAction = "", error = ""))
        mainHandler.post { startListeningSession() }
        return START_STICKY
    }

    override fun onDestroy() {
        shouldListen = false
        mainHandler.removeCallbacksAndMessages(null)
        destroyRecognizer()
        emitStatus(currentStatus.copy(isListening = false))
        super.onDestroy()
    }

    private fun startForegroundCompat() {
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
        val notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_zoltool_notification)
            .setContentTitle(getString(R.string.pro_voice_notif_title))
            .setContentText(getString(R.string.pro_voice_notif_text))
            .setContentIntent(openPending)
            .setOngoing(true)
            .setSilent(true)
            .addAction(0, getString(R.string.btn_stop), stopPending)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun createNotificationChannel() {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.pro_voice_notif_title),
            NotificationManager.IMPORTANCE_LOW,
        ).apply { setShowBadge(false) }
        nm.createNotificationChannel(channel)
    }

    private fun resolveSpeechLocale(): String {
        val cfg = ProAutomationStorage.loadVoiceScrollConfig(this)
        return when (cfg.language) {
            "ar" -> "ar-SA"
            "en" -> "en-US"
            else -> if (ThemeAndLocaleHelper.getSavedLanguage(this) == ThemeAndLocaleHelper.LANG_AR) "ar-SA" else "en-US"
        }
    }

    private fun startListeningSession() {
        if (!shouldListen) return
        mainHandler.removeCallbacks(restartRunnable)
        destroyRecognizer()
        val sr = try {
            SpeechRecognizer.createSpeechRecognizer(this)
        } catch (e: Exception) {
            emitStatus(VoiceStatus(isListening = false, error = e.message ?: getString(R.string.pro_voice_unavailable)))
            stopSelf()
            return
        }
        recognizer = sr
        sr.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(eventType: Int, params: Bundle?) {}

            override fun onPartialResults(partialResults: Bundle?) {
                val list = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: return
                handleRecognized(list, isPartial = true)
            }

            override fun onResults(results: Bundle?) {
                val list = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: emptyList()
                handleRecognized(list, isPartial = false)
                scheduleRestart(350L)
            }

            override fun onError(error: Int) {
                if (!shouldListen) return
                when (error) {
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> {
                        shouldListen = false
                        emitStatus(VoiceStatus(isListening = false, error = getString(R.string.pro_voice_perm_required)))
                        stopSelf()
                    }

                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> {
                        scheduleRestart(600L)
                    }

                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY, SpeechRecognizer.ERROR_NETWORK,
                    SpeechRecognizer.ERROR_NETWORK_TIMEOUT, SpeechRecognizer.ERROR_SERVER,
                    -> {
                        scheduleRestart(2200L)
                    }

                    else -> {
                        scheduleRestart(1400L)
                    }
                }
            }
        })

        val localeTag = resolveSpeechLocale()
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, localeTag)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, localeTag)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 4)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, packageName)
        }
        try {
            sr.startListening(intent)
        } catch (_: Exception) {
            scheduleRestart(1800L)
        }
    }

    private fun scheduleRestart(delayMs: Long) {
        if (!shouldListen) return
        mainHandler.removeCallbacks(restartRunnable)
        mainHandler.postDelayed(restartRunnable, delayMs)
    }

    private fun destroyRecognizer() {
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
    }

    private fun handleRecognized(candidates: List<String>, isPartial: Boolean) {
        val top = candidates.firstOrNull { it.isNotBlank() }?.trim() ?: return
        val scrollConfig = ProAutomationStorage.loadVoiceScrollConfig(this)
        val commands = ProAutomationStorage.loadVoiceCommands(this)
        val fgPkg = ProAccessibilityService.currentForegroundPackage

        val match = VoiceCommandMatcher.match(
            spokenCandidates = candidates,
            foregroundPackage = fgPkg,
            scrollConfig = scrollConfig,
            commands = commands,
            isPartial = isPartial,
        )
        if (match == null) {
            if (!isPartial) {
                emitStatus(currentStatus.copy(isListening = true, lastHeard = top, error = ""))
            }
            return
        }

        val triggerKey = when (match) {
            is VoiceMatch.ScrollDown -> "SCROLL_DOWN"
            is VoiceMatch.ScrollUp -> "SCROLL_UP"
            is VoiceMatch.Command -> "CMD:${match.command.id}"
        }
        val now = System.currentTimeMillis()
        if (triggerKey == lastTriggerKey && (now - lastTriggerMs) < TRIGGER_COOLDOWN_MS) {
            return
        }
        lastTriggerKey = triggerKey
        lastTriggerMs = now

        executeMatch(match, top, scrollConfig)
    }

    private fun executeMatch(match: VoiceMatch, heard: String, scrollConfig: VoiceScrollConfig) {
        val svc = ProAccessibilityService.instance
        when (match) {
            is VoiceMatch.ScrollDown -> {
                if (svc != null) {
                    svc.performScrollDown(scrollConfig.swipeDurationMs)
                    emitStatus(VoiceStatus(true, heard, getString(R.string.pro_voice_act_scroll_down), ""))
                } else {
                    emitStatus(VoiceStatus(true, heard, "", getString(R.string.pro_a11y_required_short)))
                }
            }

            is VoiceMatch.ScrollUp -> {
                if (svc != null) {
                    svc.performScrollUp(scrollConfig.swipeDurationMs)
                    emitStatus(VoiceStatus(true, heard, getString(R.string.pro_voice_act_scroll_up), ""))
                } else {
                    emitStatus(VoiceStatus(true, heard, "", getString(R.string.pro_a11y_required_short)))
                }
            }

            is VoiceMatch.Command -> {
                val cmd = match.command
                when (cmd.actionType) {
                    VoiceActionType.SCROLL_DOWN -> {
                        if (svc != null) {
                            svc.performScrollDown(scrollConfig.swipeDurationMs)
                            emitStatus(VoiceStatus(true, heard, cmd.name, ""))
                        } else {
                            emitStatus(VoiceStatus(true, heard, "", getString(R.string.pro_a11y_required_short)))
                        }
                    }

                    VoiceActionType.SCROLL_UP -> {
                        if (svc != null) {
                            svc.performScrollUp(scrollConfig.swipeDurationMs)
                            emitStatus(VoiceStatus(true, heard, cmd.name, ""))
                        } else {
                            emitStatus(VoiceStatus(true, heard, "", getString(R.string.pro_a11y_required_short)))
                        }
                    }

                    VoiceActionType.OPEN_APP -> {
                        val ok = ProAccessibilityService.openApp(this, cmd.targetPackage)
                        emitStatus(
                            VoiceStatus(
                                true,
                                heard,
                                if (ok) cmd.name else "",
                                if (ok) "" else getString(R.string.pro_err_open_app),
                            ),
                        )
                    }

                    VoiceActionType.RUN_LOCAL_MACRO -> {
                        val macro = ProAutomationStorage.getGestureMacroById(this, cmd.localMacroId)
                        if (macro != null && svc != null) {
                            ProAccessibilityService.playMacro(this, macro)
                            emitStatus(VoiceStatus(true, heard, cmd.name, ""))
                        } else {
                            emitStatus(VoiceStatus(true, heard, "", getString(R.string.pro_a11y_required_short)))
                        }
                    }

                    VoiceActionType.WHATSAPP_SEND -> {
                        if (svc == null) {
                            emitStatus(VoiceStatus(true, heard, "", getString(R.string.pro_a11y_required_short)))
                            return
                        }
                        emitStatus(VoiceStatus(true, heard, cmd.name, ""))
                        serviceScope.launch {
                            val (ok, err) = svc.sendWhatsAppMessageSuspend(
                                phone = cmd.contactPhone,
                                contactName = cmd.contactName,
                                exactMessageText = cmd.messageText,
                            )
                            if (!ok) {
                                emitStatus(currentStatus.copy(error = err ?: getString(R.string.pro_err_whatsapp)))
                            }
                        }
                    }
                }
            }
        }
    }
}
