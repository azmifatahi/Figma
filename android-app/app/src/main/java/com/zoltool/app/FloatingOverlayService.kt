package com.zoltool.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Point
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import java.util.concurrent.CopyOnWriteArraySet
import kotlin.math.abs
import kotlin.math.roundToInt

class FloatingOverlayService : Service(), BluetoothBridgeClient.Listener {

    companion object {
        const val ACTION_START = "com.zoltool.app.action.OVERLAY_START"
        const val ACTION_STOP = "com.zoltool.app.action.OVERLAY_STOP"
        const val ACTION_REFRESH_UI = "com.zoltool.app.action.OVERLAY_REFRESH_UI"

        private const val CHANNEL_ID = "zoltool_overlay_channel"
        private const val NOTIFICATION_ID = 2401
        private const val TOUCHPAD_FLUSH_MS = 33L // ~30 fps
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
            ContextCompat.startForegroundService(context, intent)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, FloatingOverlayService::class.java))
        }

        fun refreshIfRunning(context: Context) {
            if (!isRunning) return
            val intent = Intent(context, FloatingOverlayService::class.java).setAction(ACTION_REFRESH_UI)
            context.startService(intent)
        }
    }

    private lateinit var windowManager: WindowManager
    private lateinit var overlayContext: Context
    private lateinit var layoutParams: WindowManager.LayoutParams

    private val mainHandler = Handler(Looper.getMainLooper())
    private var rootView: View? = null

    private var overlayBubble: View? = null
    private var overlayPanel: View? = null
    private var viewBubbleStatusDot: View? = null
    private var viewOverlayStatusDot: View? = null
    private var scrollCustomButtons: View? = null
    private var containerCustomButtons: LinearLayout? = null
    private var layoutMacroProgress: View? = null
    private var tvMacroProgress: TextView? = null
    private var layoutTouchpadContainer: View? = null
    private var tvFeedback: TextView? = null

    private var isMinimized: Boolean = false
    private var isTouchpadVisible: Boolean = true

    // Touchpad throttling state (~30 fps)
    private var pendingMoveX = 0f
    private var pendingMoveY = 0f
    private var pendingScrollX = 0f
    private var pendingScrollY = 0f
    private var flushScheduled = false
    private var pendingLeftClickRunnable: Runnable? = null
    private var lastTapUpTime = 0L

    private val hideFeedbackRunnable = Runnable {
        tvFeedback?.visibility = View.GONE
    }

    private val flushTouchpadRunnable = Runnable {
        flushScheduled = false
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

    private val macroStorageListener: () -> Unit = {
        mainHandler.post { populateCustomButtons() }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        isMinimized = ZolToolPrefs.isOverlayMinimized(this)
        isTouchpadVisible = ZolToolPrefs.isOverlayTouchpadVisible(this)
        overlayContext = ThemeAndLocaleHelper.createOverlayContext(this)
        layoutParams = createLayoutParams()

        createNotificationChannel()
        startInForeground()

        BluetoothBridgeClient.addListener(this)
        MacroStorage.addListener(macroStorageListener)
        notifyRunningState(true)

        if (!Settings.canDrawOverlays(this)) {
            stopSelf()
            return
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
        }
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        BluetoothBridgeClient.removeListener(this)
        MacroStorage.removeListener(macroStorageListener)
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
        params.gravity = Gravity.TOP or Gravity.LEFT
        params.x = ZolToolPrefs.getOverlayX(this)
        params.y = ZolToolPrefs.getOverlayY(this)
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
        rootView?.let { view ->
            try {
                windowManager.removeView(view)
            } catch (_: IllegalArgumentException) {
                // Already detached.
            }
        }
        rootView = null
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
        view.layoutDirection = if (ThemeAndLocaleHelper.isRtl(this)) {
            View.LAYOUT_DIRECTION_RTL
        } else {
            View.LAYOUT_DIRECTION_LTR
        }

        overlayBubble = view.findViewById(R.id.overlayBubble)
        overlayPanel = view.findViewById(R.id.overlayPanel)
        viewBubbleStatusDot = view.findViewById(R.id.viewBubbleStatusDot)
        viewOverlayStatusDot = view.findViewById(R.id.viewOverlayStatusDot)
        scrollCustomButtons = view.findViewById(R.id.scrollCustomButtons)
        containerCustomButtons = view.findViewById(R.id.containerCustomButtons)
        layoutMacroProgress = view.findViewById(R.id.layoutOverlayMacroProgress)
        tvMacroProgress = view.findViewById(R.id.tvOverlayMacroProgress)
        layoutTouchpadContainer = view.findViewById(R.id.layoutTouchpadContainer)
        tvFeedback = view.findViewById(R.id.tvOverlayFeedback)

        val header = view.findViewById<View>(R.id.overlayHeader)
        val title = view.findViewById<View>(R.id.tvOverlayTitle)
        val btnToggleTouchpad = view.findViewById<ImageButton>(R.id.btnOverlayToggleTouchpad)
        val btnTheme = view.findViewById<ImageButton>(R.id.btnOverlayTheme)
        val btnMinimize = view.findViewById<ImageButton>(R.id.btnOverlayMinimize)
        val btnClose = view.findViewById<ImageButton>(R.id.btnOverlayClose)

        val btnCopy = view.findViewById<View>(R.id.btnCoreCopy)
        val btnPaste = view.findViewById<View>(R.id.btnCorePaste)
        val btnSwitchWin = view.findViewById<View>(R.id.btnCoreSwitchWindow)
        val btnStopMacro = view.findViewById<View>(R.id.btnOverlayStopMacro)
        val touchpad = view.findViewById<View>(R.id.viewTouchpad)
        val btnLeft = view.findViewById<View>(R.id.btnTouchpadLeft)
        val btnRight = view.findViewById<View>(R.id.btnTouchpadRight)

        attachDragBehavior(header, onTap = null)
        overlayBubble?.let { bubble ->
            attachDragBehavior(bubble) {
                isMinimized = false
                ZolToolPrefs.setOverlayMinimized(this, false)
                applyExpandedState()
            }
        }

        title.setOnLongClickListener {
            val intent = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(intent)
            true
        }

        btnMinimize.setOnClickListener {
            isMinimized = true
            ZolToolPrefs.setOverlayMinimized(this, true)
            applyExpandedState()
        }

        btnClose.setOnClickListener {
            stopSelf()
        }

        btnToggleTouchpad.setOnClickListener {
            isTouchpadVisible = !isTouchpadVisible
            ZolToolPrefs.setOverlayTouchpadVisible(this, isTouchpadVisible)
            layoutTouchpadContainer?.visibility = if (isTouchpadVisible) View.VISIBLE else View.GONE
            clampAndUpdatePosition()
        }

        btnTheme.setOnClickListener {
            val next = ThemeAndLocaleHelper.cycleTheme(this)
            overlayContext = ThemeAndLocaleHelper.createOverlayContext(this)
            rebuildOverlayView()
            Toast.makeText(overlayContext, ThemeAndLocaleHelper.getThemeToastRes(next), Toast.LENGTH_SHORT).show()
        }

        btnCopy.setOnClickListener {
            sendOrWarn { BluetoothBridgeClient.sendCopySelection() }
        }
        btnPaste.setOnClickListener {
            sendOrWarn { BluetoothBridgeClient.sendPasteText() }
        }
        btnSwitchWin.setOnClickListener {
            sendOrWarn { BluetoothBridgeClient.sendHotkey(listOf("alt", "tab")) }
        }
        btnStopMacro.setOnClickListener {
            BluetoothBridgeClient.sendStopMacro()
        }
        btnLeft.setOnClickListener {
            sendOrWarn { BluetoothBridgeClient.sendMouseClick("left") }
        }
        btnRight.setOnClickListener {
            sendOrWarn { BluetoothBridgeClient.sendMouseClick("right") }
        }

        attachTouchpadBehavior(touchpad)

        rootView = view
        clampPositionToScreen()
        windowManager.addView(view, layoutParams)

        layoutTouchpadContainer?.visibility = if (isTouchpadVisible) View.VISIBLE else View.GONE
        applyExpandedState()
        renderConnectionStatus(BluetoothBridgeClient.lastStatus)
        populateCustomButtons()
        renderMacroStatus(BluetoothBridgeClient.lastMacroStatus)
    }

    private fun applyExpandedState() {
        overlayBubble?.visibility = if (isMinimized) View.VISIBLE else View.GONE
        overlayPanel?.visibility = if (isMinimized) View.GONE else View.VISIBLE
        clampAndUpdatePosition()
        rootView?.post { clampAndUpdatePosition() }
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
        tv.visibility = View.VISIBLE
        mainHandler.removeCallbacks(hideFeedbackRunnable)
        mainHandler.postDelayed(hideFeedbackRunnable, 2400L)
    }

    private fun populateCustomButtons() {
        val container = containerCustomButtons ?: return
        val scroller = scrollCustomButtons ?: return
        container.removeAllViews()

        val macros = MacroStorage.loadMacros(this).filter { it.showOnOverlay }
        if (macros.isEmpty()) {
            scroller.visibility = View.GONE
            return
        }
        scroller.visibility = View.VISIBLE

        val density = overlayContext.resources.displayMetrics.density
        val padH = (10 * density).roundToInt()
        val heightPx = (30 * density).roundToInt()
        val gapPx = (5 * density).roundToInt()
        val cornerPx = 8f * density

        for ((index, macro) in macros.withIndex()) {
            val chip = TextView(overlayContext).apply {
                val suffix = if (macro.steps.size > 1) " · ${macro.steps.size}" else ""
                text = "${macro.name}$suffix"
                setTextColor(Color.WHITE)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
                typeface = Typeface.DEFAULT_BOLD
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                maxWidth = (132 * density).roundToInt()
                setPadding(padH, 0, padH, 0)
                isClickable = true
                isFocusable = false
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = cornerPx
                    setColor(macro.parsedColor())
                }
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    heightPx,
                ).apply {
                    if (index < macros.lastIndex) {
                        marginEnd = gapPx
                    }
                }
                setOnClickListener {
                    sendOrWarn { BluetoothBridgeClient.sendRunMacro(macro) }
                }
            }
            container.addView(chip)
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
    private fun attachDragBehavior(target: View, onTap: (() -> Unit)?) {
        val touchSlop = ViewConfiguration.get(overlayContext).scaledTouchSlop
        var startX = 0
        var startY = 0
        var downRawX = 0f
        var downRawY = 0f
        var dragging = false

        target.setOnTouchListener { _, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    startX = layoutParams.x
                    startY = layoutParams.y
                    downRawX = event.rawX
                    downRawY = event.rawY
                    dragging = false
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (event.rawX - downRawX).roundToInt()
                    val dy = (event.rawY - downRawY).roundToInt()
                    if (!dragging && (abs(dx) > touchSlop || abs(dy) > touchSlop)) {
                        dragging = true
                    }
                    if (dragging) {
                        layoutParams.x = startX + dx
                        layoutParams.y = startY + dy
                        clampAndUpdatePosition()
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    if (dragging) {
                        ZolToolPrefs.setOverlayPosition(this, layoutParams.x, layoutParams.y)
                    } else {
                        onTap?.invoke()
                    }
                    true
                }
                MotionEvent.ACTION_CANCEL -> {
                    if (dragging) {
                        ZolToolPrefs.setOverlayPosition(this, layoutParams.x, layoutParams.y)
                    }
                    true
                }
                else -> false
            }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun attachTouchpadBehavior(pad: View) {
        val touchSlop = (ViewConfiguration.get(overlayContext).scaledTouchSlop * 0.75f).coerceAtLeast(6f)
        var lastX = 0f
        var lastY = 0f
        var downX = 0f
        var downY = 0f
        var downTime = 0L
        var moved = false
        var multiTouch = false
        var lastMidX = 0f
        var lastMidY = 0f

        fun scheduleFlush() {
            if (!flushScheduled) {
                flushScheduled = true
                mainHandler.postDelayed(flushTouchpadRunnable, TOUCHPAD_FLUSH_MS)
            }
        }

        pad.setOnTouchListener { v, event ->
            v.parent?.requestDisallowInterceptTouchEvent(true)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.x
                    downY = event.y
                    lastX = event.x
                    lastY = event.y
                    downTime = event.eventTime
                    moved = false
                    multiTouch = false
                    true
                }
                MotionEvent.ACTION_POINTER_DOWN -> {
                    if (event.pointerCount >= 2) {
                        multiTouch = true
                        moved = true
                        lastMidX = (event.getX(0) + event.getX(1)) / 2f
                        lastMidY = (event.getY(0) + event.getY(1)) / 2f
                    }
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val sensitivity = ZolToolPrefs.getSensitivity(this)
                    if (event.pointerCount >= 2) {
                        val midX = (event.getX(0) + event.getX(1)) / 2f
                        val midY = (event.getY(0) + event.getY(1)) / 2f
                        val dx = midX - lastMidX
                        val dy = midY - lastMidY
                        lastMidX = midX
                        lastMidY = midY
                        pendingScrollX += -dx * sensitivity * 2.2f
                        pendingScrollY += -dy * sensitivity * 2.2f
                        multiTouch = true
                        moved = true
                        scheduleFlush()
                    } else if (!multiTouch && event.pointerCount == 1) {
                        val dx = event.x - lastX
                        val dy = event.y - lastY
                        lastX = event.x
                        lastY = event.y
                        if (!moved && (abs(event.x - downX) > touchSlop || abs(event.y - downY) > touchSlop)) {
                            moved = true
                        }
                        if (moved) {
                            pendingMoveX += dx * sensitivity
                            pendingMoveY += dy * sensitivity
                            scheduleFlush()
                        }
                    }
                    true
                }
                MotionEvent.ACTION_POINTER_UP -> {
                    if (event.pointerCount <= 2) {
                        val remainingIndex = if (event.actionIndex == 0) 1 else 0
                        if (remainingIndex < event.pointerCount) {
                            lastX = event.getX(remainingIndex)
                            lastY = event.getY(remainingIndex)
                        }
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    val duration = event.eventTime - downTime
                    if (!moved && !multiTouch && duration < 260L) {
                        val now = event.eventTime
                        val pending = pendingLeftClickRunnable
                        if (pending != null && (now - lastTapUpTime) <= DOUBLE_TAP_WINDOW_MS) {
                            mainHandler.removeCallbacks(pending)
                            pendingLeftClickRunnable = null
                            lastTapUpTime = 0L
                            BluetoothBridgeClient.sendMouseClick("right")
                        } else {
                            lastTapUpTime = now
                            val clickRunnable = Runnable {
                                pendingLeftClickRunnable = null
                                BluetoothBridgeClient.sendMouseClick("left")
                            }
                            pendingLeftClickRunnable = clickRunnable
                            mainHandler.postDelayed(clickRunnable, DOUBLE_TAP_WINDOW_MS)
                        }
                    }
                    multiTouch = false
                    true
                }
                MotionEvent.ACTION_CANCEL -> {
                    multiTouch = false
                    true
                }
                else -> false
            }
        }
    }

    private fun getScreenSize(): Point {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = windowManager.currentWindowMetrics.bounds
            Point(bounds.width(), bounds.height())
        } else {
            val dm = resources.displayMetrics
            Point(dm.widthPixels, dm.heightPixels)
        }
    }

    private fun clampPositionToScreen() {
        val screen = getScreenSize()
        val view = rootView
        val estWidth = if (view != null && view.width > 0) view.width else (if (isMinimized) 140 else 650)
        val estHeight = if (view != null && view.height > 0) view.height else 240
        val maxX = (screen.x - estWidth).coerceAtLeast(0)
        val maxY = (screen.y - estHeight).coerceAtLeast(0)
        layoutParams.x = layoutParams.x.coerceIn(0, maxX)
        layoutParams.y = layoutParams.y.coerceIn(0, maxY)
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

    // BluetoothBridgeClient.Listener
    override fun onStatusChanged(snapshot: BluetoothBridgeClient.StatusSnapshot) {
        renderConnectionStatus(snapshot)
        updateNotification()
    }

    override fun onMacroStatus(status: MacroExecutionStatus) {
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
        showFeedback(overlayContext.getString(R.string.toast_phone_copied, text))
    }

    override fun onMacrosSyncedFromDesktop(count: Int) {
        populateCustomButtons()
        showFeedback(overlayContext.getString(R.string.toast_macros_synced_count, count))
    }

    override fun onCommandResult(command: String, ok: Boolean, message: String?) {
        if (!ok && !message.isNullOrBlank()) {
            showFeedback(message, isError = true)
        } else if (ok && command != "RUN_MACRO" && command != "COPY_SELECTION") {
            showFeedback(overlayContext.getString(R.string.overlay_sent))
        }
    }

    override fun onError(code: String, message: String) {
        showFeedback(message, isError = true)
    }
}
