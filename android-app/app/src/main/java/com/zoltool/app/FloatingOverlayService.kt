package com.zoltool.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.text.TextUtils
import android.util.DisplayMetrics
import android.util.TypedValue
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import java.util.concurrent.CopyOnWriteArraySet
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.min
import kotlin.math.roundToInt

class FloatingOverlayService : Service(), BluetoothBridgeClient.Listener {

    companion object {
        const val ACTION_START = "com.zoltool.app.action.OVERLAY_START"
        const val ACTION_STOP = "com.zoltool.app.action.OVERLAY_STOP"
        const val ACTION_REFRESH_UI = "com.zoltool.app.action.OVERLAY_REFRESH_UI"

        private const val CHANNEL_ID = "zoltool_overlay_channel"
        private const val NOTIFICATION_ID = 2401
        private const val TOUCHPAD_FLUSH_MS = 10L // ~100 Hz high-responsiveness pacing
        private const val DOUBLE_TAP_WINDOW_MS = 190L

        @Volatile
        var isRunning: Boolean = false
            private set

        private val stateListeners = CopyOnWriteArraySet<(Boolean) -> Unit>()
        private val companionHandler = Handler(Looper.getMainLooper())

        fun addStateListener(listener: (Boolean) -> Unit) {
            stateListeners.add(listener)
        }

        fun removeStateListener(listener: (Boolean) -> Unit) {
            stateListeners.remove(listener)
        }

        private fun notifyRunningState(running: Boolean) {
            isRunning = running
            companionHandler.post {
                stateListeners.forEach { it.invoke(running) }
            }
        }

        fun start(context: Context) {
            val intent = Intent(context, FloatingOverlayService::class.java).setAction(ACTION_START)
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (_: Exception) {
                // Ignore background FGS start restriction on API 31+.
            }
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, FloatingOverlayService::class.java))
            } catch (_: Exception) {
            }
        }

        fun refreshIfRunning(context: Context) {
            if (!isRunning) return
            val intent = Intent(context, FloatingOverlayService::class.java).setAction(ACTION_REFRESH_UI)
            try {
                context.startService(intent)
            } catch (_: Exception) {
            }
        }
    }

    private lateinit var windowManager: WindowManager
    private lateinit var overlayContext: Context
    private lateinit var layoutParams: WindowManager.LayoutParams

    private val mainHandler = Handler(Looper.getMainLooper())
    private var rootView: View? = null

    private var overlayBubble: View? = null
    private var overlayPanel: View? = null
    private var fullWindowTouchpad: View? = null
    private val hideFullTouchpadRunnable = Runnable { hideFullTouchpad() }
    private var viewBubbleStatusDot: View? = null
    private var viewOverlayStatusDot: View? = null
    private var scrollCustomButtons: View? = null
    private var containerCustomButtons: LinearLayout? = null
    private var layoutTabMain: View? = null
    private var layoutTabMacros: View? = null
    private var layoutTabInput: View? = null
    private var tabOverlayMain: TextView? = null
    private var tabOverlayMacros: TextView? = null
    private var tabOverlayInput: TextView? = null
    private var tabOverlaySuper: TextView? = null
    private var tabOverlayVoice: TextView? = null
    private var superPromptId: String? = null
    private var tvMacrosEmpty: TextView? = null
    private var btnCoreAutoWrap: TextView? = null
    private var layoutPhoneCandidates: View? = null
    private var containerPhoneCandidates: LinearLayout? = null
    private var layoutMacroProgress: View? = null
    private var tvMacroProgress: TextView? = null
    private var tvFeedback: TextView? = null

    private var latestPhoneCandidates: List<BluetoothBridgeClient.CopiedPhoneCandidate> = emptyList()
    private var selectedPhoneCandidate: String = ""
    private val hideCandidatesRunnable = Runnable { clearPhoneCandidates() }

    private var isMinimized: Boolean = false
    private var keyboardMode: Boolean = false
    private var preKeyboardY: Int? = null
    // 0 = main, 1 = macros, 2 = mouse/keyboard.
    private var activeTab: Int = 0
    private var pendingAutoWrapFeedback: Boolean = false
    private var pendingSilentHotkeyCount: Int = 0
    private var copyInFlight: Boolean = false
    private val resetCopyInFlightRunnable = Runnable { copyInFlight = false }

    // Touchpad pacing & sub-pixel accumulation state (~100 Hz, paired with BT writer coalescing)
    private var pendingMoveX = 0f
    private var pendingMoveY = 0f
    private var pendingScrollX = 0f
    private var pendingScrollY = 0f
    private var flushScheduled = false
    private var lastFlushMs = 0L
    private var pendingLeftClickRunnable: Runnable? = null
    private var lastTapUpTime = 0L
    private var focusAttemptGeneration = 0L
    private var focusProbeId: String? = null
    private var focusProbeAt: Long = 0L

    private val hideFeedbackRunnable = Runnable {
        tvFeedback?.visibility = View.GONE
    }

    private val flushTouchpadRunnable = Runnable {
        flushTouchpadNow()
    }

    private fun flushTouchpadNow() {
        flushScheduled = false
        mainHandler.removeCallbacks(flushTouchpadRunnable)
        lastFlushMs = SystemClock.uptimeMillis()
        val mx = pendingMoveX.roundToInt()
        val my = pendingMoveY.roundToInt()
        if (mx != 0 || my != 0) {
            pendingMoveX -= mx
            pendingMoveY -= my
            BluetoothBridgeClient.sendMouseMove(mx, my)
        }
        val sx = pendingScrollX.roundToInt()
        val sy = pendingScrollY.roundToInt()
        if (sx != 0 || sy != 0) {
            pendingScrollX -= sx
            pendingScrollY -= sy
            BluetoothBridgeClient.sendScroll(sx, sy)
        }
    }

    private var refreshKeyboardShortcuts: (() -> Unit)? = null
    private var resetLiveText: (() -> Unit)? = null
    private val shortcutsPreferenceListener = android.content.SharedPreferences.OnSharedPreferenceChangeListener { _, key ->
        if (key == KeyboardShortcuts.KEY) mainHandler.post { refreshKeyboardShortcuts?.invoke() }
    }

    private val macroStorageListener: () -> Unit = {
        mainHandler.post { populateCustomButtons() }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        isMinimized = ZolToolPrefs.isOverlayMinimized(this)
        overlayContext = ThemeAndLocaleHelper.createOverlayContext(this)
        layoutParams = createLayoutParams()

        createNotificationChannel()
        try {
            startInForeground()
        } catch (_: Exception) {
            stopSelf()
            return
        }

        BluetoothBridgeClient.addListener(this)
        MacroStorage.addListener(macroStorageListener)
        ZolToolPrefs.prefs(this).registerOnSharedPreferenceChangeListener(shortcutsPreferenceListener)
        notifyRunningState(true)

        if (!Settings.canDrawOverlays(this)) {
            stopSelf()
            return
        }

        if (!BluetoothBridgeClient.lastStatus.isConnected) {
            MacroStorage.clearSession(this)
        }
        if (!BluetoothBridgeClient.lastStatus.isActive) {
            BluetoothBridgeClient.connectWithSavedSettings(this)
        }

        rebuildOverlayView()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_REFRESH_UI -> {
                overlayContext = ThemeAndLocaleHelper.createOverlayContext(this)
                rebuildOverlayView()
                updateNotification()
            }
            else -> {
                if (rootView == null && Settings.canDrawOverlays(this)) {
                    rebuildOverlayView()
                }
            }
        }
        return START_STICKY
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (ThemeAndLocaleHelper.getSavedTheme(this) == ThemeMode.SYSTEM) {
            overlayContext = ThemeAndLocaleHelper.createOverlayContext(this)
            rebuildOverlayView()
        } else {
            rootView?.post { clampAndUpdatePosition() }
        }
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        BluetoothBridgeClient.removeListener(this)
        MacroStorage.removeListener(macroStorageListener)
        ZolToolPrefs.prefs(this).unregisterOnSharedPreferenceChangeListener(shortcutsPreferenceListener)
        removeOverlayView()
        notifyRunningState(false)
        super.onDestroy()
    }

    @SuppressLint("RtlHardcoded")
    private fun createLayoutParams(): WindowManager.LayoutParams {
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        )
        // Gravity.LEFT keeps drag coordinates rightward even in Arabic RTL; internal views mirror normally.
        params.softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN
        params.gravity = Gravity.TOP or Gravity.LEFT
        if (isMinimized && ZolToolPrefs.hasBubblePosition(this)) {
            params.x = ZolToolPrefs.getBubbleX(this)
            params.y = ZolToolPrefs.getBubbleY(this)
        } else {
            params.x = ZolToolPrefs.getOverlayX(this)
            params.y = ZolToolPrefs.getOverlayY(this)
        }
        return params
    }

    private fun startInForeground() {
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun createNotificationChannel() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            overlayContext.getString(R.string.notif_channel_name),
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = overlayContext.getString(R.string.notif_channel_desc)
            setShowBadge(false)
        }
        manager.createNotificationChannel(channel)
    }

    private fun buildNotification(): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        val openPending = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val stopIntent = Intent(this, FloatingOverlayService::class.java).setAction(ACTION_STOP)
        val stopPending = PendingIntent.getService(
            this,
            1,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val contentText = if (BluetoothBridgeClient.lastStatus.isConnected) {
            overlayContext.getString(R.string.notif_text_connected)
        } else {
            overlayContext.getString(R.string.notif_text_disconnected)
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_zoltool_notification)
            .setContentTitle(overlayContext.getString(R.string.notif_title))
            .setContentText(contentText)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(openPending)
            .addAction(0, overlayContext.getString(R.string.notif_action_stop), stopPending)
            .build()
    }

    private fun updateNotification() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        manager.notify(NOTIFICATION_ID, buildNotification())
    }

    private fun removeOverlayView() {
        mainHandler.removeCallbacks(hideFullTouchpadRunnable)
        fullWindowTouchpad = null
        focusProbeId = null
        setKeyboardFocusable(false)
        keyboardMode = false
        preKeyboardY?.let { layoutParams.y = it }
        preKeyboardY = null
        mainHandler.removeCallbacks(hideCandidatesRunnable)
        rootView?.let { view ->
            try {
                windowManager.removeView(view)
            } catch (_: IllegalArgumentException) {
                // Already detached.
            }
        }
        rootView = null
        refreshKeyboardShortcuts = null
        resetLiveText = null
        layoutPhoneCandidates = null
        containerPhoneCandidates = null
    }

    @SuppressLint("InflateParams")
    private fun rebuildOverlayView() {
        if (!Settings.canDrawOverlays(this)) {
            stopSelf()
            return
        }
        removeOverlayView()

        val inflater = LayoutInflater.from(overlayContext)
        val view = inflater.inflate(R.layout.overlay_control_pad, null, false)
        (view as RemoteOverlayRoot).onUserTouch = { focusProbeId = null; focusAttemptGeneration++ }
        view.layoutDirection = if (ThemeAndLocaleHelper.isRtl(this)) {
            View.LAYOUT_DIRECTION_RTL
        } else {
            View.LAYOUT_DIRECTION_LTR
        }

        overlayBubble = view.findViewById(R.id.overlayBubble)
        overlayPanel = view.findViewById(R.id.overlayPanel)
        fullWindowTouchpad = view.findViewById(R.id.fullWindowTouchpad)
        overlayPanel?.let { panel ->
            val dm = overlayContext.resources.displayMetrics
            val screenWidthDp = dm.widthPixels / dm.density
            val clampedWidthDp = min(ZolToolPrefs.getOverlayWidthDp(this).toFloat(), (screenWidthDp - 20f).coerceAtLeast(1f))
            panel.layoutParams = panel.layoutParams.apply {
                width = (clampedWidthDp * dm.density).roundToInt()
            }
        }
        viewBubbleStatusDot = view.findViewById(R.id.viewBubbleStatusDot)
        viewOverlayStatusDot = view.findViewById(R.id.viewOverlayStatusDot)
        scrollCustomButtons = view.findViewById(R.id.scrollCustomButtons)
        containerCustomButtons = view.findViewById(R.id.containerCustomButtons)
        layoutTabMain = view.findViewById(R.id.scrollOverlayMain)
        layoutTabMacros = view.findViewById(R.id.layoutTabMacros)
        layoutTabInput = view.findViewById(R.id.scrollOverlayInput)
        tabOverlayMain = view.findViewById(R.id.tabOverlayMain)
        tabOverlayMacros = view.findViewById(R.id.tabOverlayMacros)
        tabOverlayInput = view.findViewById(R.id.tabOverlayInput)
        tabOverlaySuper = view.findViewById(R.id.tabOverlaySuper)
        tabOverlayVoice = view.findViewById(R.id.tabOverlayVoice)
        tvMacrosEmpty = view.findViewById(R.id.tvMacrosEmpty)
        btnCoreAutoWrap = view.findViewById(R.id.btnCoreAutoWrap)
        val btnCoreSilentCall = view.findViewById<View>(R.id.btnCoreSilentCall)
        val btnCoreTabPrev = view.findViewById<View>(R.id.btnCoreTabPrev)
        val btnCoreTabNext = view.findViewById<View>(R.id.btnCoreTabNext)
        layoutPhoneCandidates = view.findViewById(R.id.layoutPhoneCandidates)
        containerPhoneCandidates = view.findViewById(R.id.containerPhoneCandidates)
        val btnDismissPhoneCandidates = view.findViewById<View>(R.id.btnDismissPhoneCandidates)
        layoutMacroProgress = view.findViewById(R.id.layoutOverlayMacroProgress)
        tvMacroProgress = view.findViewById(R.id.tvOverlayMacroProgress)
        tvFeedback = view.findViewById(R.id.tvOverlayFeedback)

        val grabPill = view.findViewById<View>(R.id.viewOverlayGrabPill)
        val header = view.findViewById<View>(R.id.overlayHeader)
        val title = view.findViewById<View>(R.id.tvOverlayTitle)
        val btnTheme = view.findViewById<ImageButton>(R.id.btnOverlayTheme)
        val btnMinimize = view.findViewById<ImageButton>(R.id.btnOverlayMinimize)
        val btnClose = view.findViewById<ImageButton>(R.id.btnOverlayClose)

        val btnCopy = view.findViewById<View>(R.id.btnCoreCopy)
        val btnPaste = view.findViewById<View>(R.id.btnCorePaste)
        val btnSwitchWin = view.findViewById<View>(R.id.btnCoreSwitchWindow)
        val btnStopMacro = view.findViewById<View>(R.id.btnOverlayStopMacro)

        val openMainApp = {
            val intent = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(intent)
        }

        // Attach drag handling across the entire header bar (including title & header buttons)
        // so dragging works from anywhere on the top bar while short taps still click buttons
        // and long-pressing the title opens the main app.
        attachDragBehavior(grabPill, isBubbleTarget = false)
        attachDragBehavior(header, isBubbleTarget = false)
        attachDragBehavior(title, isBubbleTarget = false, onLongPress = openMainApp)
        val btnArrange = view.findViewById<View>(R.id.btnArrangeFixed)
        attachDragBehavior(btnArrange, showPressedState = true, onTap = { btnArrange.performClick() })
        attachDragBehavior(btnTheme, showPressedState = true, onTap = { btnTheme.performClick() })
        attachDragBehavior(btnMinimize, showPressedState = true, onTap = { btnMinimize.performClick() })
        attachDragBehavior(btnClose, showPressedState = true, onTap = { btnClose.performClick() })

        overlayBubble?.let { bubble ->
            attachDragBehavior(bubble, isBubbleTarget = true, onTap = {
                isMinimized = false
                ZolToolPrefs.setOverlayMinimized(this, false)
                applyExpandedState(restorePosition = true)
            })
        }

        btnMinimize.setOnClickListener {
            focusProbeId = null
            keyboardMode = false
            preKeyboardY?.let { layoutParams.y = it }
            preKeyboardY = null
            setKeyboardFocusable(false)
            isMinimized = true
            ZolToolPrefs.setOverlayMinimized(this, true)
            applyExpandedState(restorePosition = true)
        }

        btnClose.setOnClickListener {
            stopSelf()
        }

        fun selectSection(section: Int) {
            focusProbeId = null
            if (activeTab == section) return
            if (keyboardMode) {
                preKeyboardY?.let { layoutParams.y = it }
                preKeyboardY = null
            }
            activeTab = section
            keyboardMode = section == 2
            if (keyboardMode) {
                preKeyboardY = layoutParams.y
                layoutParams.y = 0
            }
            setKeyboardFocusable(keyboardMode)
            applyActiveTab()
            rootView?.post { clampAndUpdatePosition() }
            if (activeTab == 1) populateCustomButtons()
        }
        tabOverlayMain?.setOnClickListener { selectSection(0) }
        tabOverlayMacros?.setOnClickListener { selectSection(1) }
        tabOverlayInput?.setOnClickListener { selectSection(2) }
        tabOverlaySuper?.setOnClickListener { selectSection(3); populateSuperButtons() }
        tabOverlayVoice?.setOnClickListener {
            selectSection(4)
            populateVoiceClips()
            renderVoiceState()
            if (BluetoothBridgeClient.lastStatus.isConnected) BluetoothBridgeClient.requestVoiceClips()
        }
        view.findViewById<View>(R.id.btnVoicePause).setOnClickListener { sendOrWarn { BluetoothBridgeClient.sendVoiceCommand("pause") } }
        view.findViewById<View>(R.id.btnVoiceResume).setOnClickListener { sendOrWarn { BluetoothBridgeClient.sendVoiceCommand("resume") } }
        view.findViewById<View>(R.id.btnVoiceStop).setOnClickListener { sendOrWarn { BluetoothBridgeClient.sendVoiceCommand("stop") } }

        btnTheme.setOnClickListener {
            val next = ThemeAndLocaleHelper.cycleTheme(this)
            overlayContext = ThemeAndLocaleHelper.createOverlayContext(this)
            rebuildOverlayView()
            Toast.makeText(overlayContext, ThemeAndLocaleHelper.getThemeToastRes(next), Toast.LENGTH_SHORT).show()
        }

        btnDismissPhoneCandidates.setOnClickListener {
            if (superPromptId != null) {
                superPromptId = null
                BluetoothBridgeClient.sendStopMacro()
            }
            clearPhoneCandidates()
        }

        btnCopy.setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            clearPhoneCandidates()
            if (copyInFlight) {
                showFeedback(overlayContext.getString(R.string.overlay_copy_scanning))
                return@setOnClickListener
            }
            sendOrWarn {
                val ok = BluetoothBridgeClient.sendCopySelection(autoDetect = true)
                if (ok) {
                    copyInFlight = true
                    mainHandler.removeCallbacks(resetCopyInFlightRunnable)
                    mainHandler.postDelayed(resetCopyInFlightRunnable, 8_500L)
                    showFeedback(overlayContext.getString(R.string.overlay_copy_scanning))
                }
                ok
            }
        }
        btnPaste.setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            clearPhoneCandidates()
            sendOrWarn { BluetoothBridgeClient.sendPasteText() }
        }
        btnSwitchWin.setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            sendOrWarn { BluetoothBridgeClient.sendHotkey(listOf("alt", "tab")) }
        }
        btnCoreAutoWrap?.setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            val targetEnabled = !BluetoothBridgeClient.lastAutoWrapEnabled
            sendOrWarn {
                val ok = BluetoothBridgeClient.sendSetAutoWrap(targetEnabled)
                if (ok) {
                    pendingAutoWrapFeedback = true
                    renderAutoWrapState(targetEnabled)
                }
                ok
            }
        }
        view.findViewById<View>(R.id.btnCoreDisconnectedCall).setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            sendOrWarn {
                val ok = BluetoothBridgeClient.sendRunWrapUp("disconnected")
                if (ok) showFeedback(overlayContext.getString(R.string.overlay_wrap_running))
                ok
            }
        }
        btnCoreSilentCall.setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            sendOrWarn {
                val ok = BluetoothBridgeClient.sendRunWrapUp("silent")
                if (ok) {
                    showFeedback(overlayContext.getString(R.string.overlay_silent_call_running))
                }
                ok
            }
        }
        btnCoreTabPrev.setOnClickListener {
            resetLiveText?.invoke()
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            sendOrWarn {
                val ok = BluetoothBridgeClient.sendHotkey(listOf("ctrl", "shift", "tab"))
                if (ok) pendingSilentHotkeyCount++
                ok
            }
        }
        btnCoreTabNext.setOnClickListener {
            resetLiveText?.invoke()
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            sendOrWarn {
                val ok = BluetoothBridgeClient.sendHotkey(listOf("ctrl", "tab"))
                if (ok) pendingSilentHotkeyCount++
                ok
            }
        }
        btnStopMacro.setOnClickListener {
            it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            BluetoothBridgeClient.sendStopMacro()
        }
        attachKeyboardControls(view)
        attachTouchpadBehavior(view.findViewById(R.id.viewMiniTouchpad), onSingleTap = { showFullTouchpad() })
        attachTouchpadBehavior(view.findViewById(R.id.fullWindowTouchpad), trackIdle = true)
        view.findViewById<View>(R.id.btnFixedPaste).setOnClickListener {
            resetLiveText?.invoke()
            clearPhoneCandidates()
            sendOrWarn { BluetoothBridgeClient.sendPasteText() }
        }
        attachScrollStrip(view.findViewById(R.id.viewScrollStrip))
        setupFixedControls(view)

        rootView = view
        clampPositionToScreen()
        try {
            windowManager.addView(view, layoutParams)
        } catch (_: Exception) {
            rootView = null
            stopSelf()
            return
        }

        applyActiveTab(reclamp = false)
        applyExpandedState()
        renderConnectionStatus(BluetoothBridgeClient.lastStatus)
        renderAutoWrapState(BluetoothBridgeClient.lastAutoWrapEnabled)
        populateCustomButtons()
        populateSuperButtons()
        renderMacroStatus(BluetoothBridgeClient.lastMacroStatus)
    }

    private fun applyActiveTab(reclamp: Boolean = true) {
        layoutTabMain?.visibility = if (activeTab == 0) View.VISIBLE else View.GONE
        layoutTabMacros?.visibility = if (activeTab == 1) View.VISIBLE else View.GONE
        layoutTabInput?.visibility = if (activeTab == 2) View.VISIBLE else View.GONE
        rootView?.findViewById<View>(R.id.scrollOverlaySuper)?.visibility = if (activeTab == 3) View.VISIBLE else View.GONE
        rootView?.findViewById<View>(R.id.layoutOverlayVoice)?.visibility = if (activeTab == 4) View.VISIBLE else View.GONE
        renderSharedMouse()
        val onAccent = ContextCompat.getColor(overlayContext, R.color.overlay_btn_on_accent)
        val muted = ContextCompat.getColor(overlayContext, R.color.overlay_text_muted)
        listOf(tabOverlayMain, tabOverlayMacros, tabOverlayInput, tabOverlaySuper, tabOverlayVoice).forEachIndexed { index, tab ->
            tab?.setBackgroundResource(if (activeTab == index) R.drawable.bg_overlay_tab_active else android.R.color.transparent)
            tab?.setTextColor(if (activeTab == index) onAccent else muted)
        }
        if (reclamp) {
            clampAndUpdatePosition()
            rootView?.post { clampAndUpdatePosition() }
        }
    }

    private fun renderSharedMouse() {
        val height = ZolToolPrefs.getOverlayHeightDp(this)
        val density = resources.displayMetrics.density
        val availableHeight = (getSafeScreenBounds().height() - (250 * density).roundToInt()).coerceAtLeast((70 * density).roundToInt())
        listOf(R.id.scrollOverlayMain, R.id.scrollOverlayInput).forEach { id ->
            rootView?.findViewById<View>(id)?.let { scroll ->
                scroll.layoutParams = scroll.layoutParams.apply {
                    this.height = if (height == 0) ViewGroup.LayoutParams.WRAP_CONTENT else min((height * density).roundToInt(), availableHeight)
                }
            }
        }
    }

    private fun renderAutoWrapState(enabled: Boolean) {
        val btn = btnCoreAutoWrap ?: return
        val active = enabled && BluetoothBridgeClient.lastStatus.isConnected
        btn.setBackgroundResource(
            if (active) R.drawable.bg_overlay_btn_wrap_on else R.drawable.bg_overlay_btn_wrap_off,
        )
        btn.text = overlayContext.getString(
            if (active) R.string.overlay_auto_wrap_on else R.string.overlay_auto_wrap_off,
        )
    }

    private fun applyExpandedState(restorePosition: Boolean = false) {
        if (isMinimized) setKeyboardFocusable(false)
        val bubble = overlayBubble
        val panel = overlayPanel
        bubble?.visibility = if (isMinimized) View.VISIBLE else View.GONE
        panel?.visibility = if (isMinimized) View.GONE else View.VISIBLE
        if (restorePosition) {
            if (!isMinimized && panel != null) {
                panel.animate().cancel()
                panel.alpha = 0.86f
                panel.animate().alpha(1f).setDuration(110L).start()
            }
            if (isMinimized) {
                if (ZolToolPrefs.hasBubblePosition(this)) {
                    layoutParams.x = ZolToolPrefs.getBubbleX(this)
                    layoutParams.y = ZolToolPrefs.getBubbleY(this)
                }
            } else {
                layoutParams.x = ZolToolPrefs.getOverlayX(this)
                layoutParams.y = ZolToolPrefs.getOverlayY(this)
            }
        }
        if (!isMinimized && activeTab == 2) {
            keyboardMode = true
            if (preKeyboardY == null) preKeyboardY = layoutParams.y
            layoutParams.y = 0
            setKeyboardFocusable(true)
        }
        clampAndUpdatePosition()
        rootView?.post { clampAndUpdatePosition() }
    }

    private fun setKeyboardFocusable(focusable: Boolean) {
        val view = rootView
        if (!focusable && view != null) {
            val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
            imm?.hideSoftInputFromWindow(view.windowToken, 0)
            view.clearFocus()
        }
        layoutParams.flags = if (focusable) {
            (layoutParams.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE.inv()) or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
        } else {
            (layoutParams.flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE) and
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL.inv()
        }
        if (view != null) {
            try { windowManager.updateViewLayout(view, layoutParams) } catch (_: IllegalArgumentException) { }
        }
    }

    private fun attachKeyboardControls(view: View) {
        val text = view.findViewById<LiveRemoteEditText>(R.id.editRemoteText)
        val shortcutText = view.findViewById<EditText>(R.id.editShortcutText)
        val label = view.findViewById<EditText>(R.id.editShortcutLabel)
        val container = view.findViewById<LinearLayout>(R.id.containerKeyboardShortcuts)

        val sharedText = view.findViewById<LiveRemoteEditText>(R.id.editRemoteTextShared)
        val liveInputs = listOf(text, sharedText)
        val previous = mutableMapOf<LiveRemoteEditText, String>()
        var suppressLiveText = false
        val resetBuffer = {
            suppressLiveText = true
            liveInputs.forEach { input -> input.text?.clear(); previous[input] = "" }
            suppressLiveText = false
        }
        resetLiveText = resetBuffer
        liveInputs.forEach { input ->
            previous[input] = ""
            input.addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
                override fun afterTextChanged(s: android.text.Editable?) {
                    if (suppressLiveText) return
                    val current = s?.toString().orEmpty()
                    val old = previous[input].orEmpty()
                    if (current == old) return
                    val edit = LiveTextDiff.compute(old, current)
                    if (BluetoothBridgeClient.sendLiveTextEdit(edit.backspaces, edit.text)) {
                        previous[input] = current
                        if (current.length >= 450) input.post {
                            if (previous[input] == current && input.text?.toString() == current) resetBuffer()
                        }
                    } else {
                        resetBuffer()
                        showFeedback(overlayContext.getString(R.string.err_not_connected), isError = true)
                    }
                }
            })
            input.setOnFocusChangeListener { _, hasFocus -> if (!hasFocus) resetBuffer() }
            input.onEmptyBackspace = { sendOrWarn { BluetoothBridgeClient.sendHotkey(listOf("backspace")) } }
            input.setOnEditorActionListener { _, _, _ ->
                sendOrWarn { BluetoothBridgeClient.sendHotkey(listOf("enter")) }
                resetBuffer()
                true
            }
        }

        lateinit var renderShortcuts: () -> Unit
        renderShortcuts = {
            container.removeAllViews()
            KeyboardShortcuts.load(this).forEachIndexed { index, item ->
                val button = TextView(overlayContext).apply {
                    this.text = item.label
                    gravity = Gravity.CENTER
                    setTextColor(ContextCompat.getColor(overlayContext, R.color.overlay_text))
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
                    setPadding(16, 6, 16, 6)
                    setBackgroundResource(R.drawable.bg_overlay_button)
                    contentDescription = item.label
                    setOnClickListener {
                        resetBuffer()
                        sendOrWarn { BluetoothBridgeClient.sendTypeText(item.text) }
                    }
                    setOnLongClickListener {
                        val entries = KeyboardShortcuts.load(this@FloatingOverlayService).toMutableList()
                        if (index < entries.size && entries[index] == item) {
                            entries.removeAt(index)
                            KeyboardShortcuts.save(this@FloatingOverlayService, entries)
                            // Rebuild the row after removing this exact item.
                            renderShortcuts()
                            showFeedback(overlayContext.getString(R.string.overlay_shortcut_deleted))
                        }
                        true
                    }
                }
                val params = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, (36 * resources.displayMetrics.density).roundToInt())
                params.marginEnd = (5 * resources.displayMetrics.density).roundToInt()
                container.addView(button, params)
            }
        }
        refreshKeyboardShortcuts = renderShortcuts
        view.findViewById<View>(R.id.btnKeyboardBackspace).setOnClickListener {
            resetBuffer()
            sendOrWarn { BluetoothBridgeClient.sendHotkey(listOf("backspace")) }
        }
        view.findViewById<View>(R.id.btnKeyboardEnter).setOnClickListener {
            resetBuffer()
            sendOrWarn { BluetoothBridgeClient.sendHotkey(listOf("enter")) }
        }
        val saveShortcut = view.findViewById<View>(R.id.btnSaveShortcut)
        saveShortcut.setOnLongClickListener {
            label.visibility = if (label.visibility == View.VISIBLE) View.GONE else View.VISIBLE
            if (label.visibility == View.VISIBLE) label.requestFocus()
            true
        }
        saveShortcut.setOnClickListener {
            val value = shortcutText.text.toString()
            val key = label.text.toString().trim().ifBlank { value.trim().take(KeyboardShortcuts.MAX_LABEL) }
            val entries = KeyboardShortcuts.load(this).toMutableList()
            if (!KeyboardShortcuts.valid(key, value)) {
                showFeedback(overlayContext.getString(R.string.overlay_shortcut_invalid), isError = true)
            } else if (entries.size >= KeyboardShortcuts.MAX_ITEMS) {
                showFeedback(overlayContext.getString(R.string.overlay_shortcut_limit), isError = true)
            } else {
                entries.add(KeyboardShortcut(key, value))
                KeyboardShortcuts.save(this, entries)
                shortcutText.text.clear()
                label.text.clear()
                label.visibility = View.GONE
                renderShortcuts()
                showFeedback(overlayContext.getString(R.string.overlay_shortcut_saved))
            }
        }
        renderShortcuts()
    }

    private fun setupFixedControls(view: View) {
        val row = view.findViewById<LinearLayout>(R.id.layoutTabSwitchRow)
        val controls = mapOf(
            "prev" to view.findViewById<View>(R.id.btnCoreTabPrev),
            "paste" to view.findViewById<View>(R.id.btnFixedPaste),
            "enter" to view.findViewById<View>(R.id.btnKeyboardEnter),
            "mouse" to view.findViewById<View>(R.id.viewMiniTouchpad),
            "scroll" to view.findViewById<View>(R.id.viewScrollStrip),
            "backspace" to view.findViewById<View>(R.id.btnKeyboardBackspace),
            "next" to view.findViewById<View>(R.id.btnCoreTabNext),
        )
        fun applyOrder() {
            controls.values.forEach { row.removeView(it) }
            ZolToolPrefs.getControlOrder(this).forEachIndexed { index, key -> row.addView(controls.getValue(key), index) }
        }
        fun label(key: String) = overlayContext.getString(when (key) {
            "prev" -> R.string.overlay_prev
            "next" -> R.string.overlay_next
            "paste" -> R.string.overlay_fixed_paste
            "enter" -> R.string.overlay_fixed_enter
            "mouse" -> R.string.overlay_mouse
            "scroll" -> R.string.overlay_scroll
            else -> R.string.overlay_fixed_backspace
        })
        applyOrder()
        fun showDialog(dialog: android.app.AlertDialog) {
            dialog.window?.setType(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY)
            dialog.show()
        }
        fun arrange() {
            val order = ZolToolPrefs.getControlOrder(this)
            showDialog(android.app.AlertDialog.Builder(overlayContext)
                .setTitle(R.string.overlay_arrange)
                .setItems(order.map { label(it) }.toTypedArray()) { _, index ->
                    val key = order[index]
                    showDialog(android.app.AlertDialog.Builder(overlayContext)
                        .setTitle(label(key))
                        .setItems(arrayOf(overlayContext.getString(R.string.overlay_left), overlayContext.getString(R.string.overlay_right))) { _, choice ->
                            ZolToolPrefs.setControlOrder(this, OverlayControlOrder.move(order, key, if (choice == 0) -1 else 1))
                            applyOrder()
                        }.create())
                }.create())
        }
        fun resize() {
            val density = resources.displayMetrics.density
            val maxWidth = ((getSafeScreenBounds().width() / density).toInt() - 20).coerceIn(270, 600)
            val maxHeight = ((getSafeScreenBounds().height() / density).toInt() - 250).coerceIn(70, 500)
            val layout = LinearLayout(overlayContext).apply {
                orientation = LinearLayout.VERTICAL
                setPadding((20 * density).roundToInt(), 0, (20 * density).roundToInt(), 0)
            }
            fun addSlider(label: Int, minimum: Int, maximum: Int, initial: Int): android.widget.SeekBar {
                val text = TextView(overlayContext)
                val slider = android.widget.SeekBar(overlayContext).apply { max = (maximum - minimum).coerceAtLeast(0) }
                fun show(value: Int) { text.text = "${overlayContext.getString(label)}: $value dp" }
                slider.progress = initial.coerceIn(minimum, maximum) - minimum
                show(slider.progress + minimum)
                slider.setOnSeekBarChangeListener(object : android.widget.SeekBar.OnSeekBarChangeListener {
                    override fun onProgressChanged(bar: android.widget.SeekBar?, value: Int, fromUser: Boolean) { show(value + minimum) }
                    override fun onStartTrackingTouch(bar: android.widget.SeekBar?) = Unit
                    override fun onStopTrackingTouch(bar: android.widget.SeekBar?) = Unit
                })
                layout.addView(text); layout.addView(slider)
                return slider
            }
            val width = addSlider(R.string.overlay_width, 270, maxWidth, ZolToolPrefs.getOverlayWidthDp(this))
            val height = addSlider(R.string.overlay_height, 70, maxHeight, ZolToolPrefs.getOverlayHeightDp(this).takeIf { it > 0 } ?: 220)
            showDialog(android.app.AlertDialog.Builder(overlayContext).setTitle(R.string.overlay_size_title).setView(layout)
                .setNeutralButton(R.string.overlay_reset_size) { _, _ -> applyOverlaySize(view, 270, 220) }
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(R.string.overlay_done) { _, _ -> applyOverlaySize(view, width.progress + 270, height.progress + 70) }
                .create())
        }
        view.findViewById<View>(R.id.btnArrangeFixed).setOnClickListener {
            showDialog(android.app.AlertDialog.Builder(overlayContext).setTitle(R.string.overlay_controls_settings)
                .setItems(arrayOf(overlayContext.getString(R.string.overlay_arrange), overlayContext.getString(R.string.overlay_size_title))) { _, choice ->
                    if (choice == 0) arrange() else resize()
                }.create())
        }
    }

    private fun applyOverlaySize(view: View, width: Int, height: Int) {
        val density = resources.displayMetrics.density
        ZolToolPrefs.setOverlaySize(this, width, height)
        val available = (getSafeScreenBounds().width() - (12 * density).roundToInt()).coerceAtLeast(1)
        overlayPanel?.let { panel -> panel.layoutParams = panel.layoutParams.apply { this.width = min((width * density).roundToInt(), available) } }
        renderSharedMouse()
        populateCustomButtons()
        view.post { clampAndUpdatePosition() }
    }

    private fun scheduleFullTouchpadHide() {
        mainHandler.removeCallbacks(hideFullTouchpadRunnable)
        if (fullWindowTouchpad?.visibility == View.VISIBLE) mainHandler.postDelayed(hideFullTouchpadRunnable, 3_000L)
    }

    private fun showFullTouchpad() {
        val panel = overlayPanel ?: return
        val touchpad = fullWindowTouchpad ?: return
        if (isMinimized || panel.width <= 0 || panel.height <= 0) return
        pendingLeftClickRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingLeftClickRunnable = null
        lastTapUpTime = 0L
        touchpad.layoutParams = touchpad.layoutParams.apply { width = panel.width; height = panel.height }
        panel.visibility = View.INVISIBLE
        touchpad.visibility = View.VISIBLE
        scheduleFullTouchpadHide()
    }

    private fun hideFullTouchpad() {
        mainHandler.removeCallbacks(hideFullTouchpadRunnable)
        fullWindowTouchpad?.visibility = View.GONE
        if (!isMinimized) overlayPanel?.visibility = View.VISIBLE
        rootView?.post { clampAndUpdatePosition() }
    }

    private fun sendRemoteLeftClick() {
        val id = java.util.UUID.randomUUID().toString()
        focusProbeId = id
        focusProbeAt = SystemClock.uptimeMillis()
        if (!BluetoothBridgeClient.sendMouseClickWithFocusProbe(id)) focusProbeId = null
    }

    private fun sendOrWarn(action: () -> Boolean) {
        if (!BluetoothBridgeClient.lastStatus.isConnected) {
            showFeedback(overlayContext.getString(R.string.err_not_connected), isError = true)
            return
        }
        if (!action()) {
            showFeedback(overlayContext.getString(R.string.err_not_connected), isError = true)
        }
    }

    private fun showFeedback(text: String, isError: Boolean = false) {
        val tv = tvFeedback ?: return
        tv.text = text
        tv.setTextColor(
            ContextCompat.getColor(
                overlayContext,
                if (isError) R.color.status_error else R.color.color_accent,
            ),
        )
        tv.backgroundTintList = ColorStateList.valueOf(
            ContextCompat.getColor(
                overlayContext,
                if (isError) R.color.overlay_feedback_error_bg else R.color.overlay_feedback_bg,
            ),
        )
        tv.visibility = View.VISIBLE
        mainHandler.removeCallbacks(hideFeedbackRunnable)
        mainHandler.postDelayed(hideFeedbackRunnable, if (isError) 4800L else 2400L)
    }

    private fun populateCustomButtons() {
        val container = containerCustomButtons ?: return
        val scroller = scrollCustomButtons ?: return
        val emptyView = tvMacrosEmpty
        container.removeAllViews()

        val connected = BluetoothBridgeClient.lastStatus.isConnected
        val macros = if (connected) {
            MacroStorage.loadMacros(this).filter { it.showOnOverlay }
        } else {
            emptyList()
        }
        tabOverlayMacros?.text = if (macros.isNotEmpty()) {
            overlayContext.getString(R.string.overlay_tab_macros_count, macros.size)
        } else {
            overlayContext.getString(R.string.overlay_tab_macros)
        }

        if (macros.isEmpty()) {
            scroller.visibility = View.GONE
            emptyView?.visibility = View.VISIBLE
            emptyView?.text = overlayContext.getString(
                if (connected) R.string.overlay_macros_empty else R.string.overlay_macros_disconnected,
            )
            return
        }
        scroller.visibility = View.VISIBLE
        emptyView?.visibility = View.GONE

        val dm = overlayContext.resources.displayMetrics
        val density = dm.density
        val panelWidthDp = min(296f, (dm.widthPixels / density) - 20f).coerceAtLeast(248f)
        val fallbackInnerWidth = ((panelWidthDp - 24f) * density).roundToInt().coerceAtLeast(180)
        val availableWidth = if (scroller.width > 0) {
            (scroller.width - scroller.paddingLeft - scroller.paddingRight).coerceAtLeast(120)
        } else {
            fallbackInnerWidth
        }

        val padH = (9 * density).roundToInt()
        val heightPx = (30 * density).roundToInt()
        val gapH = (5 * density).roundToInt()
        val gapV = (5 * density).roundToInt()
        val cornerPx = 9f * density
        val maxChipWidthSpec = View.MeasureSpec.makeMeasureSpec(availableWidth, View.MeasureSpec.AT_MOST)
        val exactHeightSpec = View.MeasureSpec.makeMeasureSpec(heightPx, View.MeasureSpec.EXACTLY)

        var currentRow: LinearLayout? = null
        var currentRowWidth = 0
        var rowCount = 0

        fun startNewRow(): LinearLayout {
            val row = LinearLayout(overlayContext).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply {
                    if (rowCount > 0) {
                        topMargin = gapV
                    }
                }
            }
            container.addView(row)
            rowCount++
            currentRow = row
            currentRowWidth = 0
            return row
        }

        for (macro in macros) {
            val chip = TextView(overlayContext).apply {
                val suffix = if (macro.steps.size > 1) " · ${macro.steps.size}" else ""
                text = "${macro.name}$suffix"
                setTextColor(Color.WHITE)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 10f)
                typeface = Typeface.DEFAULT_BOLD
                includeFontPadding = false
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                minWidth = 0
                minimumWidth = 0
                setPadding(padH, 0, padH, 0)
                isClickable = true
                isFocusable = false
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = cornerPx
                    setColor(macro.parsedColor())
                }
                setOnClickListener {
                    it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                    sendOrWarn { BluetoothBridgeClient.sendRunMacro(macro) }
                }
            }
            chip.measure(maxChipWidthSpec, exactHeightSpec)
            val chipW = chip.measuredWidth.coerceAtMost(availableWidth)

            val targetRow = currentRow?.takeIf {
                it.childCount == 0 || (currentRowWidth + gapH + chipW) <= availableWidth
            } ?: startNewRow()
            val isFirstInRow = targetRow.childCount == 0
            chip.layoutParams = LinearLayout.LayoutParams(
                if (chipW >= availableWidth) availableWidth else LinearLayout.LayoutParams.WRAP_CONTENT,
                heightPx,
            ).apply {
                if (!isFirstInRow) {
                    marginStart = gapH
                }
            }
            targetRow.addView(chip)
            currentRowWidth += (if (isFirstInRow) 0 else gapH) + chipW
        }

        val available = (getSafeScreenBounds().height() - (300 * density).roundToInt())
            .coerceAtLeast((72 * density).roundToInt())
        val maxScrollPx = min((ZolToolPrefs.getOverlayHeightDp(this).takeIf { it > 0 } ?: 220) * density, available.toFloat()).roundToInt()
        val estimatedPx = rowCount * heightPx + (rowCount - 1).coerceAtLeast(0) * gapV
        scroller.layoutParams = scroller.layoutParams.apply {
            height = if (estimatedPx > maxScrollPx) maxScrollPx else ViewGroup.LayoutParams.WRAP_CONTENT
        }
    }

    private fun renderConnectionStatus(snapshot: BluetoothBridgeClient.StatusSnapshot) {
        val colorRes = when (snapshot.state) {
            BluetoothBridgeClient.ConnectionState.CONNECTED -> R.color.status_connected
            BluetoothBridgeClient.ConnectionState.CONNECTING,
            BluetoothBridgeClient.ConnectionState.AUTHENTICATING -> R.color.status_connecting
            BluetoothBridgeClient.ConnectionState.AUTH_ERROR,
            BluetoothBridgeClient.ConnectionState.ERROR -> R.color.status_error
            BluetoothBridgeClient.ConnectionState.DISCONNECTED -> R.color.status_disconnected
        }
        val tint = ColorStateList.valueOf(ContextCompat.getColor(overlayContext, colorRes))
        viewOverlayStatusDot?.backgroundTintList = tint
        viewBubbleStatusDot?.backgroundTintList = tint
    }

    private fun renderMacroStatus(status: MacroExecutionStatus?) {
        val bar = layoutMacroProgress ?: return
        if (status != null && status.isRunning) {
            bar.visibility = View.VISIBLE
            tvMacroProgress?.text = if (status.nextDelayMs >= 500L) {
                overlayContext.getString(
                    R.string.overlay_macro_countdown,
                    status.name,
                    status.stepIndex,
                    status.totalSteps,
                    formatDurationShort(status.nextDelayMs, overlayContext),
                )
            } else {
                overlayContext.getString(
                    R.string.overlay_macro_running,
                    status.name,
                    status.stepIndex,
                    status.totalSteps,
                )
            }
        } else {
            bar.visibility = View.GONE
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun attachDragBehavior(
        target: View,
        isBubbleTarget: Boolean = false,
        showPressedState: Boolean = false,
        onTap: (() -> Unit)? = null,
        onLongPress: (() -> Unit)? = null,
    ) {
        val touchSlop = ViewConfiguration.get(overlayContext).scaledTouchSlop
        val longPressTimeout = ViewConfiguration.getLongPressTimeout().toLong()
        var startX = 0
        var startY = 0
        var downRawX = 0f
        var downRawY = 0f
        var dragging = false
        var longPressed = false
        var longPressRunnable: Runnable? = null

        fun cancelPendingLongPress() {
            longPressRunnable?.let { mainHandler.removeCallbacks(it) }
            longPressRunnable = null
        }

        fun persistCurrentPosition() {
            if (isBubbleTarget) {
                ZolToolPrefs.setBubblePosition(this, layoutParams.x, layoutParams.y)
            } else {
                ZolToolPrefs.setOverlayPosition(this, layoutParams.x, layoutParams.y)
            }
        }

        target.setOnTouchListener { v, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    startX = layoutParams.x
                    startY = layoutParams.y
                    downRawX = event.rawX
                    downRawY = event.rawY
                    dragging = false
                    longPressed = false
                    if (showPressedState) {
                        v.drawableHotspotChanged(event.x, event.y)
                        v.isPressed = true
                    }
                    cancelPendingLongPress()
                    if (onLongPress != null) {
                        val runnable = Runnable {
                            if (!dragging) {
                                longPressed = true
                                if (showPressedState) v.isPressed = false
                                onLongPress.invoke()
                            }
                        }
                        longPressRunnable = runnable
                        mainHandler.postDelayed(runnable, longPressTimeout)
                    }
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (event.rawX - downRawX).roundToInt()
                    val dy = (event.rawY - downRawY).roundToInt()
                    if (!dragging && !longPressed && (abs(dx) > touchSlop || abs(dy) > touchSlop)) {
                        dragging = true
                        cancelPendingLongPress()
                        if (showPressedState) {
                            v.isPressed = false
                        }
                    }
                    if (dragging) {
                        layoutParams.x = startX + dx
                        layoutParams.y = startY + dy
                        clampAndUpdatePosition()
                    } else if (showPressedState) {
                        v.drawableHotspotChanged(event.x, event.y)
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    cancelPendingLongPress()
                    if (showPressedState) {
                        v.isPressed = false
                    }
                    if (dragging) {
                        persistCurrentPosition()
                    } else if (!longPressed && onTap != null) {
                        val inside = !showPressedState ||
                            (event.x >= 0f && event.x <= v.width && event.y >= 0f && event.y <= v.height)
                        if (inside) {
                            onTap.invoke()
                        }
                    }
                    dragging = false
                    true
                }
                MotionEvent.ACTION_CANCEL -> {
                    cancelPendingLongPress()
                    if (showPressedState) {
                        v.isPressed = false
                    }
                    if (dragging) {
                        persistCurrentPosition()
                    }
                    dragging = false
                    true
                }
                else -> false
            }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    // Dedicated one-finger scroll strip; dragging down moves the page down.
    private fun attachScrollStrip(strip: View) {
        var lastY = 0f
        var pointerId = MotionEvent.INVALID_POINTER_ID
        strip.setOnTouchListener { v, event ->
            v.parent?.requestDisallowInterceptTouchEvent(true)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    pointerId = event.getPointerId(0)
                    lastY = event.y
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val index = event.findPointerIndex(pointerId)
                    if (index >= 0) {
                        val y = event.getY(index)
                        val density = v.resources.displayMetrics.density.coerceIn(1.25f, 4.5f)
                        val gain = ZolToolPrefs.getSensitivity(this) * (2.6f / density).coerceIn(0.65f, 1.55f) * 2.2f
                        pendingScrollY += (y - lastY) * gain
                        lastY = y
                        if (!flushScheduled) {
                            flushScheduled = true
                            mainHandler.postDelayed(flushTouchpadRunnable, TOUCHPAD_FLUSH_MS)
                        }
                    }
                    true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    pointerId = MotionEvent.INVALID_POINTER_ID
                    flushTouchpadNow()
                    true
                }
                MotionEvent.ACTION_POINTER_UP -> {
                    if (event.getPointerId(event.actionIndex) == pointerId) {
                        pointerId = MotionEvent.INVALID_POINTER_ID
                    }
                    true
                }
                else -> true
            }
        }
    }

    private fun attachTouchpadBehavior(pad: View, onSingleTap: (() -> Unit)? = null, trackIdle: Boolean = false) {
        val density = pad.resources.displayMetrics.density.coerceIn(1.25f, 4.5f)
        val dpiNorm = (2.6f / density).coerceIn(0.65f, 1.55f)
        val touchSlop = (ViewConfiguration.get(overlayContext).scaledTouchSlop * 0.55f).coerceAtLeast(4f)
        var activePointerId = MotionEvent.INVALID_POINTER_ID
        var cachedSensitivity = 1.8f
        var lastX = 0f
        var lastY = 0f
        var downX = 0f
        var downY = 0f
        var downTime = 0L
        var lastEventTime = 0L
        var smoothDx = 0f
        var smoothDy = 0f
        var moved = false
        var multiTouch = false
        var lastMidX = 0f
        var lastMidY = 0f
        var longPressed = false
        val longPress = Runnable {
            if (!moved && !multiTouch && activePointerId != MotionEvent.INVALID_POINTER_ID) {
                longPressed = true
                focusProbeId = null
                BluetoothBridgeClient.sendMouseClick("right")
                pad.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            }
        }
        fun center(event: MotionEvent, skip: Int = -1): Pair<Float, Float> {
            var x = 0f; var y = 0f; var count = 0
            for (i in 0 until event.pointerCount) if (i != skip) { x += event.getX(i); y += event.getY(i); count++ }
            return if (count > 0) Pair(x / count, y / count) else Pair(0f, 0f)
        }

        fun scheduleFlush() {
            val elapsed = SystemClock.uptimeMillis() - lastFlushMs
            if (!flushScheduled && elapsed >= TOUCHPAD_FLUSH_MS) {
                flushTouchpadNow()
            } else if (!flushScheduled) {
                flushScheduled = true
                val wait = (TOUCHPAD_FLUSH_MS - elapsed).coerceIn(1L, TOUCHPAD_FLUSH_MS)
                mainHandler.postDelayed(flushTouchpadRunnable, wait)
            }
        }

        fun resetSmoothing() {
            smoothDx = 0f
            smoothDy = 0f
        }

        fun processPointerSample(x: Float, y: Float, eventTime: Long) {
            val rawDx = x - lastX
            val rawDy = y - lastY
            lastX = x
            lastY = y
            val dtMs = (eventTime - lastEventTime).coerceIn(1L, 60L).toFloat()
            lastEventTime = eventTime

            if (!moved) {
                if (hypot(x - downX, y - downY) > touchSlop) {
                    moved = true
                    mainHandler.removeCallbacks(longPress)
                    resetSmoothing()
                }
                return
            }

            val distDp = hypot(rawDx, rawDy) / density
            if (distDp < 0.04f) return

            // Velocity-adaptive curve: high precision for slow targeting, effortless glide for quick flicks.
            val speed = distDp / dtMs
            val t = ((speed - 0.12f) / 1.08f).coerceIn(0f, 1f)
            val smoothT = t * t * (3f - 2f * t)
            val fastBoost = ((speed - 1.2f) * 0.55f).coerceIn(0f, 0.90f)
            val accel = 0.72f + smoothT * 0.78f + fastBoost
            val gain = cachedSensitivity * dpiNorm * accel

            val scaledDx = rawDx * gain
            val scaledDy = rawDy * gain

            // Time-step-aware smoothing: filters micro-tremor at low speed, stays crisp at high speed.
            val tauMs = 10f * (1f - 0.78f * smoothT)
            val alpha = (dtMs / (tauMs + dtMs)).coerceIn(0.45f, 0.95f)
            smoothDx += alpha * (scaledDx - smoothDx)
            smoothDy += alpha * (scaledDy - smoothDy)

            pendingMoveX += smoothDx
            pendingMoveY += smoothDy
        }

        pad.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v: View) = Unit
            override fun onViewDetachedFromWindow(v: View) { mainHandler.removeCallbacks(longPress) }
        })

        pad.setOnTouchListener { v, event ->
            v.parent?.requestDisallowInterceptTouchEvent(true)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    if (trackIdle) mainHandler.removeCallbacks(hideFullTouchpadRunnable)
                    focusProbeId = null
                    resetLiveText?.invoke()
                    activePointerId = event.getPointerId(0)
                    cachedSensitivity = ZolToolPrefs.getSensitivity(this)
                    downX = event.x
                    downY = event.y
                    lastX = event.x
                    lastY = event.y
                    downTime = event.eventTime
                    lastEventTime = event.eventTime
                    moved = false
                    multiTouch = false
                    longPressed = false
                    mainHandler.removeCallbacks(longPress)
                    mainHandler.postDelayed(longPress, ViewConfiguration.getLongPressTimeout().toLong())
                    resetSmoothing()
                    pendingMoveX = 0f
                    pendingMoveY = 0f
                    true
                }
                MotionEvent.ACTION_POINTER_DOWN -> {
                    if (event.pointerCount >= 2) {
                        multiTouch = true
                        moved = true
                        mainHandler.removeCallbacks(longPress)
                        resetSmoothing()
                        val midpoint = center(event)
                        lastMidX = midpoint.first
                        lastMidY = midpoint.second
                        lastEventTime = event.eventTime
                    }
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    if (event.pointerCount >= 2) {
                        val midpoint = center(event)
                        val midX = midpoint.first
                        val midY = midpoint.second
                        val dx = midX - lastMidX
                        val dy = midY - lastMidY
                        lastMidX = midX
                        lastMidY = midY
                        lastEventTime = event.eventTime
                        val scrollGain = cachedSensitivity * dpiNorm * 2.2f
                        pendingScrollX += -dx * scrollGain
                        pendingScrollY += -dy * scrollGain
                        multiTouch = true
                        moved = true
                        scheduleFlush()
                    } else if (!multiTouch && event.pointerCount == 1) {
                        val ptrIdx = event.findPointerIndex(activePointerId)
                        if (ptrIdx >= 0) {
                            val history = event.historySize
                            for (h in 0 until history) {
                                processPointerSample(
                                    event.getHistoricalX(ptrIdx, h),
                                    event.getHistoricalY(ptrIdx, h),
                                    event.getHistoricalEventTime(h),
                                )
                            }
                            processPointerSample(event.getX(ptrIdx), event.getY(ptrIdx), event.eventTime)
                            if (moved && (pendingMoveX != 0f || pendingMoveY != 0f)) {
                                scheduleFlush()
                            }
                        }
                    }
                    true
                }
                MotionEvent.ACTION_POINTER_UP -> {
                    val liftedIdx = event.actionIndex
                    val midpoint = center(event, liftedIdx)
                    lastMidX = midpoint.first
                    lastMidY = midpoint.second
                    val liftedId = event.getPointerId(liftedIdx)
                    if (liftedId == activePointerId) {
                        val newIdx = if (liftedIdx == 0) 1 else 0
                        if (newIdx < event.pointerCount) {
                            activePointerId = event.getPointerId(newIdx)
                            lastX = event.getX(newIdx)
                            lastY = event.getY(newIdx)
                        } else {
                            activePointerId = MotionEvent.INVALID_POINTER_ID
                        }
                    } else {
                        val idx = event.findPointerIndex(activePointerId)
                        if (idx >= 0) {
                            lastX = event.getX(idx)
                            lastY = event.getY(idx)
                        }
                    }
                    lastEventTime = event.eventTime
                    resetSmoothing()
                    true
                }
                MotionEvent.ACTION_UP -> {
                    mainHandler.removeCallbacks(longPress)
                    if (moved) {
                        flushTouchpadNow()
                    }
                    val duration = event.eventTime - downTime
                    if (!moved && !multiTouch && !longPressed && duration < ViewConfiguration.getLongPressTimeout().toLong() && onSingleTap != null) {
                        onSingleTap()
                    } else if (!moved && !multiTouch && !longPressed && duration < ViewConfiguration.getLongPressTimeout().toLong()) {
                        val now = event.eventTime
                        val pending = pendingLeftClickRunnable
                        if (pending != null && (now - lastTapUpTime) <= DOUBLE_TAP_WINDOW_MS) {
                            mainHandler.removeCallbacks(pending)
                            pendingLeftClickRunnable = null
                            lastTapUpTime = 0L
                            BluetoothBridgeClient.sendMouseClick("left", doubleClick = true)
                        } else {
                            lastTapUpTime = now
                            val clickRunnable = Runnable {
                                pendingLeftClickRunnable = null
                                sendRemoteLeftClick()
                            }
                            pendingLeftClickRunnable = clickRunnable
                            mainHandler.postDelayed(clickRunnable, DOUBLE_TAP_WINDOW_MS)
                        }
                    }
                    activePointerId = MotionEvent.INVALID_POINTER_ID
                    multiTouch = false
                    resetSmoothing()
                    pendingMoveX = 0f
                    pendingMoveY = 0f
                    pendingScrollX = 0f
                    pendingScrollY = 0f
                    if (trackIdle) scheduleFullTouchpadHide()
                    true
                }
                MotionEvent.ACTION_CANCEL -> {
                    mainHandler.removeCallbacks(longPress)
                    activePointerId = MotionEvent.INVALID_POINTER_ID
                    multiTouch = false
                    resetSmoothing()
                    pendingMoveX = 0f
                    pendingMoveY = 0f
                    pendingScrollX = 0f
                    pendingScrollY = 0f
                    if (trackIdle) scheduleFullTouchpadHide()
                    true
                }
                else -> false
            }
        }
    }

    private fun getSafeScreenBounds(): Rect {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val metrics = windowManager.currentWindowMetrics
            val bounds = metrics.bounds
            val insets = metrics.windowInsets.getInsetsIgnoringVisibility(
                WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout(),
            )
            val left = bounds.left + insets.left
            val top = bounds.top + insets.top
            val right = (bounds.right - insets.right).coerceAtLeast(left)
            val bottom = (bounds.bottom - insets.bottom).coerceAtLeast(top)
            Rect(left, top, right, bottom)
        } else {
            @Suppress("DEPRECATION")
            val display = windowManager.defaultDisplay
            val usable = DisplayMetrics().also {
                @Suppress("DEPRECATION")
                display.getMetrics(it)
            }
            val statusBarH = getSystemDimenPx("status_bar_height")
            Rect(
                0,
                statusBarH,
                usable.widthPixels.coerceAtLeast(0),
                usable.heightPixels.coerceAtLeast(statusBarH),
            )
        }
    }

    @SuppressLint("DiscouragedApi", "InternalInsetResource")
    private fun getSystemDimenPx(name: String): Int {
        val id = resources.getIdentifier(name, "dimen", "android")
        return if (id > 0) resources.getDimensionPixelSize(id) else 0
    }

    private fun estimateActiveOverlaySize(): Pair<Int, Int> {
        val density = overlayContext.resources.displayMetrics.density
        val padX = rootView?.let { it.paddingLeft + it.paddingRight } ?: (8 * density).roundToInt()
        val padY = rootView?.let { it.paddingTop + it.paddingBottom } ?: (8 * density).roundToInt()
        val activeChild = if (isMinimized) overlayBubble else overlayPanel
        if (activeChild != null && activeChild.visibility == View.VISIBLE) {
            if (activeChild.width > 0 && activeChild.height > 0) {
                return (activeChild.width + padX) to (activeChild.height + padY)
            }
            val lpWidth = activeChild.layoutParams?.width ?: 0
            val lpHeight = activeChild.layoutParams?.height ?: 0
            val wSpec = if (lpWidth > 0) {
                View.MeasureSpec.makeMeasureSpec(lpWidth, View.MeasureSpec.EXACTLY)
            } else {
                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
            }
            val hSpec = if (lpHeight > 0) {
                View.MeasureSpec.makeMeasureSpec(lpHeight, View.MeasureSpec.EXACTLY)
            } else {
                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
            }
            activeChild.measure(wSpec, hSpec)
            if (activeChild.measuredWidth > 0 && activeChild.measuredHeight > 0) {
                return (activeChild.measuredWidth + padX) to (activeChild.measuredHeight + padY)
            }
        }
        val fallbackW = ((if (isMinimized) 52 else 270) * density).roundToInt() + padX
        val fallbackH = ((if (isMinimized) 52 else 236) * density).roundToInt() + padY
        return fallbackW to fallbackH
    }

    private fun clampPositionToScreen() {
        val safe = getSafeScreenBounds()
        val (estWidth, estHeight) = estimateActiveOverlaySize()
        val minX = safe.left
        val minY = safe.top
        val maxX = (safe.right - estWidth).coerceAtLeast(minX)
        val maxY = (safe.bottom - estHeight).coerceAtLeast(minY)
        layoutParams.x = layoutParams.x.coerceIn(minX, maxX)
        layoutParams.y = layoutParams.y.coerceIn(minY, maxY)
    }

    private fun clampAndUpdatePosition() {
        val view = rootView ?: return
        clampPositionToScreen()
        try {
            windowManager.updateViewLayout(view, layoutParams)
        } catch (_: IllegalArgumentException) {
            // View not attached.
        }
    }

    private fun clearPhoneCandidates() {
        if (superPromptId != null) {
            superPromptId = null
            BluetoothBridgeClient.sendStopMacro()
        }
        mainHandler.removeCallbacks(hideCandidatesRunnable)
        latestPhoneCandidates = emptyList()
        selectedPhoneCandidate = ""
        containerPhoneCandidates?.removeAllViews()
        layoutPhoneCandidates?.visibility = View.GONE
    }

    private fun renderPhoneCandidates() {
        val bar = layoutPhoneCandidates ?: return
        val container = containerPhoneCandidates ?: return
        container.removeAllViews()
        if (latestPhoneCandidates.size < 2) {
            bar.visibility = View.GONE
            return
        }
        bar.visibility = View.VISIBLE
        val density = overlayContext.resources.displayMetrics.density
        val padH = (10 * density).roundToInt()
        val heightPx = (28 * density).roundToInt()
        val gapPx = (5 * density).roundToInt()
        val cornerPx = 9f * density
        val defaultTextColor = overlayContext.getColor(R.color.overlay_text)

        for ((index, candidate) in latestPhoneCandidates.withIndex()) {
            val isSelected = candidate.phone == selectedPhoneCandidate
            val chip = TextView(overlayContext).apply {
                text = if (isSelected) "✓ ${candidate.phone}" else candidate.phone
                textDirection = View.TEXT_DIRECTION_LTR
                setTextColor(if (isSelected) Color.WHITE else defaultTextColor)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
                typeface = if (isSelected) Typeface.DEFAULT_BOLD else Typeface.MONOSPACE
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                setPadding(padH, 0, padH, 0)
                isClickable = true
                isFocusable = false
                if (isSelected) {
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.RECTANGLE
                        cornerRadius = cornerPx
                        setColor(Color.parseColor("#10B981"))
                    }
                } else {
                    setBackgroundResource(R.drawable.bg_overlay_button)
                }
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    heightPx,
                ).apply {
                    if (index < latestPhoneCandidates.lastIndex) {
                        marginEnd = gapPx
                    }
                }
                setOnClickListener {
                    it.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                    selectedPhoneCandidate = candidate.phone
                    renderPhoneCandidates()
                    mainHandler.removeCallbacks(hideCandidatesRunnable)
                    mainHandler.postDelayed(hideCandidatesRunnable, 12_000L)
                    val prompt = superPromptId
                    if (prompt != null) {
                        superPromptId = null
                        clearPhoneCandidates()
                        sendOrWarn { BluetoothBridgeClient.sendSuperChoice(prompt, index) }
                    } else sendOrWarn { BluetoothBridgeClient.sendSelectCopiedPhone(candidate) }
                }
            }
            container.addView(chip)
        }
        mainHandler.removeCallbacks(hideCandidatesRunnable)
        if (superPromptId == null) mainHandler.postDelayed(hideCandidatesRunnable, 12_000L)
        rootView?.post { clampAndUpdatePosition() }
    }

    // BluetoothBridgeClient.Listener
    override fun onRemoteEditFocus(requestId: String) {
        if (requestId != focusProbeId || SystemClock.uptimeMillis() - focusProbeAt > 800L || isMinimized) return
        focusProbeId = null
        val view = rootView ?: return
        if (fullWindowTouchpad?.visibility == View.VISIBLE) hideFullTouchpad()
        setKeyboardFocusable(true)
        val input = view.findViewById<LiveRemoteEditText>(R.id.editRemoteTextShared)
        val generation = ++focusAttemptGeneration
        listOf(0L, 140L, 280L).forEach { delay ->
            input.postDelayed({
                if (rootView === view && !isMinimized && generation == focusAttemptGeneration && input.requestFocus()) {
                    (getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager)
                        ?.showSoftInput(input, InputMethodManager.SHOW_IMPLICIT)
                }
            }, delay)
        }
    }

    override fun onStatusChanged(snapshot: BluetoothBridgeClient.StatusSnapshot) {
        if (!snapshot.isConnected) {
            focusProbeId = null
            resetLiveText?.invoke()
            clearPhoneCandidates()
            pendingAutoWrapFeedback = false
            pendingSilentHotkeyCount = 0
            copyInFlight = false
            mainHandler.removeCallbacks(resetCopyInFlightRunnable)
        }
        renderConnectionStatus(snapshot)
        renderAutoWrapState(BluetoothBridgeClient.lastAutoWrapEnabled)
        populateCustomButtons()
        updateNotification()
    }

    override fun onMacroStatus(status: MacroExecutionStatus) {
        if (status.status != "running" && superPromptId != null) {
            superPromptId = null
            clearPhoneCandidates()
        }
        renderMacroStatus(status)
        when (status.status) {
            "completed" -> showFeedback(overlayContext.getString(R.string.overlay_macro_done, status.name))
            "stopped" -> showFeedback(overlayContext.getString(R.string.overlay_macro_stopped))
            "error" -> showFeedback(
                overlayContext.getString(R.string.overlay_macro_error, status.message),
                isError = true,
            )
        }
    }

    override fun onSelectionCopied(text: String, normalized: Boolean) {
        copyInFlight = false
        mainHandler.removeCallbacks(resetCopyInFlightRunnable)
        runCatching {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            val existing = cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.text?.toString()
            if (cm != null && existing != text) {
                cm.setPrimaryClip(ClipData.newPlainText("ZolTools", text))
            }
        }
        showFeedback(overlayContext.getString(R.string.toast_phone_copied, text))
    }

    override fun onPhoneCandidatesDetected(
        selected: String,
        candidates: List<BluetoothBridgeClient.CopiedPhoneCandidate>,
        source: String,
    ) {
        if (source == "picker" && latestPhoneCandidates.size >= 2) {
            selectedPhoneCandidate = selected
            renderPhoneCandidates()
            return
        }
        if (candidates.size >= 2) {
            latestPhoneCandidates = candidates
            selectedPhoneCandidate = selected
            renderPhoneCandidates()
            showFeedback(overlayContext.getString(R.string.toast_phone_copied_multi, selected, candidates.size))
        } else {
            clearPhoneCandidates()
        }
    }

    private fun populateSuperButtons() {
        val container = rootView?.findViewById<LinearLayout>(R.id.containerSuperButtons) ?: return
        container.removeAllViews()
        val buttons = if (BluetoothBridgeClient.lastStatus.isConnected) BluetoothBridgeClient.superButtons else emptyList()
        if (buttons.isEmpty()) {
            container.addView(TextView(overlayContext).apply {
                text = "Super — " + overlayContext.getString(R.string.overlay_macros_empty)
                setTextColor(ContextCompat.getColor(overlayContext, R.color.overlay_text_muted))
                setPadding(8, 8, 8, 8)
            })
        }
        buttons.forEach { button ->
            val chip = TextView(overlayContext).apply {
                text = button.name
                setTextColor(ContextCompat.getColor(overlayContext, R.color.overlay_text))
                setBackgroundResource(R.drawable.bg_overlay_button)
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                setPadding(8, 8, 8, 8)
                setOnClickListener { sendOrWarn { BluetoothBridgeClient.sendRunSuper(button.id) } }
            }
            container.addView(chip, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
                (36 * resources.displayMetrics.density).roundToInt()).apply { bottomMargin = (4 * resources.displayMetrics.density).roundToInt() })
        }
    }

    private fun populateVoiceClips() {
        val container = rootView?.findViewById<LinearLayout>(R.id.containerVoiceClips) ?: return
        container.removeAllViews()
        val clips = if (BluetoothBridgeClient.lastStatus.isConnected) BluetoothBridgeClient.voiceClips else emptyList()
        if (clips.isEmpty()) container.addView(TextView(overlayContext).apply {
            text = overlayContext.getString(R.string.voice_empty)
            setTextColor(ContextCompat.getColor(overlayContext, R.color.overlay_text_muted))
            setPadding(8, 8, 8, 8)
        })
        clips.forEach { clip ->
            val chip = TextView(overlayContext).apply {
                text = "▶ " + clip.name
                setTextColor(ContextCompat.getColor(overlayContext, R.color.overlay_text))
                setBackgroundResource(R.drawable.bg_overlay_button)
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                setPadding(8, 8, 8, 8)
                setOnClickListener { sendOrWarn { BluetoothBridgeClient.sendVoiceCommand("play", clip.id) } }
            }
            container.addView(chip, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
                (36 * resources.displayMetrics.density).roundToInt()).apply { bottomMargin = (4 * resources.displayMetrics.density).roundToInt() })
        }
    }

    private fun renderVoiceState() {
        val label = rootView?.findViewById<TextView>(R.id.tvVoiceState) ?: return
        val state = BluetoothBridgeClient.voiceState
        val routeText = overlayContext.getString(when (state.route) {
            "off" -> R.string.voice_route_off
            "active" -> R.string.voice_route_active
            "error" -> R.string.voice_route_error
            else -> R.string.voice_route_unknown
        })
        val playbackText = overlayContext.getString(when {
            state.recording -> R.string.voice_recording
            state.playback == "playing" -> R.string.voice_playing
            state.playback == "paused" || state.playback == "pausing" -> R.string.voice_paused
            else -> R.string.voice_stopped
        })
        label.text = when {
            state.route == "error" && state.error.isNotBlank() -> "$routeText · $playbackText: ${state.error}"
            state.route == "active" && state.microphone.isNotBlank() -> "$routeText · $playbackText\n🎙 ${state.microphone}"
            else -> "$routeText · $playbackText"
        }
    }
    override fun onVoiceStateChanged() { renderVoiceState() }
    override fun onVoiceClipsChanged() { populateVoiceClips() }
    override fun onVoiceResult(ok: Boolean, message: String) {
        if (!ok) showFeedback(message.ifBlank { "Voice error" }, isError = true)
    }

    override fun onSuperButtonsChanged() { populateSuperButtons() }
    override fun onSuperCandidates(promptId: String, candidates: List<BluetoothBridgeClient.CopiedPhoneCandidate>) {
        superPromptId = promptId
        latestPhoneCandidates = candidates
        selectedPhoneCandidate = ""
        renderPhoneCandidates()
        showFeedback(if (resources.configuration.locales[0].language == "ar") "اختر رقماً للمتابعة" else "Select a number to continue")
    }

    override fun onMacrosSyncedFromDesktop(count: Int) {
        populateCustomButtons()
        if (activeTab == 1) {
            rootView?.post { clampAndUpdatePosition() }
        }
        showFeedback(overlayContext.getString(R.string.toast_macros_synced_count, count))
    }

    override fun onAutoWrapStateChanged(enabled: Boolean, state: String, dryRun: Boolean) {
        renderAutoWrapState(enabled)
        if (pendingAutoWrapFeedback && BluetoothBridgeClient.lastStatus.isConnected) {
            pendingAutoWrapFeedback = false
            showFeedback(
                overlayContext.getString(
                    if (enabled) R.string.overlay_auto_wrap_enabled else R.string.overlay_auto_wrap_disabled,
                ),
            )
        }
    }

    override fun onAutoWrapResult(ok: Boolean, dryRun: Boolean, message: String) {
        val summary = overlayContext.getString(
            when {
                !ok -> R.string.overlay_auto_result_failed
                dryRun -> R.string.overlay_auto_result_dry_run
                else -> R.string.overlay_auto_result_sent
            },
        )
        showFeedback(if (!ok && message.isNotBlank()) "$summary: $message" else summary, isError = !ok)
    }

    override fun onCommandResult(command: String, ok: Boolean, message: String?) {
        if (command == "COPY_SELECTION") {
            copyInFlight = false
            mainHandler.removeCallbacks(resetCopyInFlightRunnable)
            if (!ok) {
                clearPhoneCandidates()
            }
        }
        if (!ok && command == "SET_AUTO_WRAP") {
            pendingAutoWrapFeedback = false
            renderAutoWrapState(BluetoothBridgeClient.lastAutoWrapEnabled)
        }
        if (!ok && command == "HOTKEY" && pendingSilentHotkeyCount > 0) {
            pendingSilentHotkeyCount--
        }
        if (!ok && !message.isNullOrBlank()) {
            showFeedback(message, isError = true)
        } else if (ok && command == "RUN_WRAP_UP") {
            val text = if (!message.isNullOrBlank() && message.contains("Dry-run", ignoreCase = true)) {
                message
            } else {
                overlayContext.getString(R.string.overlay_wrap_done)
            }
            showFeedback(text)
        } else if (ok && command == "HOTKEY" && pendingSilentHotkeyCount > 0) {
            pendingSilentHotkeyCount--
        } else if (ok && command != "RUN_MACRO" && command != "COPY_SELECTION" && command != "SET_AUTO_WRAP") {
            showFeedback(overlayContext.getString(R.string.overlay_sent))
        }
    }

    override fun onError(code: String, message: String) {
        showFeedback(message, isError = true)
    }
}
