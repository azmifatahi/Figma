package com.zoltool.proautomation

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.zoltool.app.R
import com.zoltool.app.ThemeAndLocaleHelper
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.hypot

/**
 * Isolated overlay service supporting:
 *  1) Live gesture recording (taps & swipes with coordinates, duration, and inter-step delay).
 *  2) Compact floating stop bar while a recorded local macro is playing.
 */
class GestureRecorderOverlayService : Service() {

    companion object {
        private const val CHANNEL_ID = "zoltool_pro_recorder_channel"
        private const val NOTIFICATION_ID = 4101
        private const val ACTION_RECORD = "com.zoltool.proautomation.ACTION_RECORD"
        private const val ACTION_PLAYBACK_BAR = "com.zoltool.proautomation.ACTION_PLAYBACK_BAR"
        private const val ACTION_UPDATE_PLAYBACK = "com.zoltool.proautomation.ACTION_UPDATE_PLAYBACK"
        private const val ACTION_STOP_SERVICE = "com.zoltool.proautomation.ACTION_STOP_RECORDER"
        private const val EXTRA_MACRO_NAME = "extra_macro_name"
        private const val EXTRA_PROGRESS = "extra_progress"

        @Volatile
        var isRecording: Boolean = false
            private set

        @Volatile
        var isRunning: Boolean = false
            private set

        fun startRecording(context: Context): Boolean {
            if (!Settings.canDrawOverlays(context)) return false
            if (!ProAccessManager.isFeatureEnabled(context, ProAccessManager.Feature.LOCAL_AUTOMATION)) return false
            val intent = Intent(context, GestureRecorderOverlayService::class.java).apply {
                action = ACTION_RECORD
            }
            return try {
                ContextCompat.startForegroundService(context, intent)
                true
            } catch (_: Exception) {
                false
            }
        }

        fun startPlaybackStopBar(context: Context, macroName: String, progress: String) {
            if (!Settings.canDrawOverlays(context)) return
            val intent = Intent(context, GestureRecorderOverlayService::class.java).apply {
                action = ACTION_PLAYBACK_BAR
                putExtra(EXTRA_MACRO_NAME, macroName)
                putExtra(EXTRA_PROGRESS, progress)
            }
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (_: Exception) {
                // Non-fatal: macro playback still works and can be stopped from notification/UI.
            }
        }

        fun updatePlaybackLabel(context: Context, macroName: String, progress: String) {
            if (!isRunning) return
            val intent = Intent(context, GestureRecorderOverlayService::class.java).apply {
                action = ACTION_UPDATE_PLAYBACK
                putExtra(EXTRA_MACRO_NAME, macroName)
                putExtra(EXTRA_PROGRESS, progress)
            }
            try {
                context.startService(intent)
            } catch (_: Exception) {
                // Ignore if service already stopped.
            }
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, GestureRecorderOverlayService::class.java))
            } catch (_: Exception) {
                // Ignore.
            }
        }
    }

    private lateinit var windowManager: WindowManager
    private lateinit var overlayCtx: Context
    private val mainHandler = Handler(Looper.getMainLooper())

    private var captureView: GestureMarkerView? = null
    private var captureParams: WindowManager.LayoutParams? = null
    private var barView: View? = null
    private var barParams: WindowManager.LayoutParams? = null
    private var tvBarTitle: TextView? = null

    private val recordedSteps = mutableListOf<GestureStep>()
    private var lastStepEndMs: Long = 0L
    private var isReplayingPassThrough = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        isRunning = true
        windowManager = getSystemService(WindowManager::class.java)
        overlayCtx = ThemeAndLocaleHelper.createOverlayContext(this)
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP_SERVICE -> {
                ProAccessibilityService.stopPlayback()
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_UPDATE_PLAYBACK -> {
                val name = intent.getStringExtra(EXTRA_MACRO_NAME) ?: ""
                val progress = intent.getStringExtra(EXTRA_PROGRESS) ?: ""
                tvBarTitle?.text = overlayCtx.getString(R.string.pro_playing_pill, name, progress)
                return START_NOT_STICKY
            }

            ACTION_PLAYBACK_BAR -> {
                val name = intent.getStringExtra(EXTRA_MACRO_NAME) ?: ""
                val progress = intent.getStringExtra(EXTRA_PROGRESS) ?: ""
                startForegroundCompat(overlayCtx.getString(R.string.pro_playing_pill, name, progress))
                isRecording = false
                removeAllOverlays()
                if (Settings.canDrawOverlays(this)) {
                    showPlaybackBar(name, progress)
                }
                return START_NOT_STICKY
            }

            ACTION_RECORD, null -> {
                if (!Settings.canDrawOverlays(this)) {
                    stopSelf()
                    return START_NOT_STICKY
                }
                startForegroundCompat(overlayCtx.getString(R.string.pro_rec_notif_text))
                isRecording = true
                recordedSteps.clear()
                lastStepEndMs = 0L
                removeAllOverlays()
                showRecordingOverlay()
                return START_NOT_STICKY
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        isRecording = false
        isRunning = false
        mainHandler.removeCallbacksAndMessages(null)
        removeAllOverlays()
        super.onDestroy()
    }

    private fun startForegroundCompat(text: String) {
        val stopIntent = PendingIntent.getService(
            this,
            901,
            Intent(this, GestureRecorderOverlayService::class.java).apply { action = ACTION_STOP_SERVICE },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val notification: Notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_zoltool_notification)
            .setContentTitle(overlayCtx.getString(R.string.pro_title))
            .setContentText(text)
            .setOngoing(true)
            .setSilent(true)
            .addAction(0, overlayCtx.getString(R.string.btn_stop), stopIntent)
            .build()
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
        } catch (_: Exception) {
            stopSelf()
        }
    }

    private fun createNotificationChannel() {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.pro_title),
            NotificationManager.IMPORTANCE_LOW,
        ).apply { setShowBadge(false) }
        nm.createNotificationChannel(channel)
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()

    private fun makePillBg(fillHex: String, strokeHex: String, radiusDp: Int = 18): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            setColor(Color.parseColor(fillHex))
            setStroke(dp(1), Color.parseColor(strokeHex))
            cornerRadius = dp(radiusDp).toFloat()
        }

    private fun makeChipButton(label: String, bgHex: String, textHex: String = "#FFFFFF", onClick: () -> Unit): TextView {
        return TextView(overlayCtx).apply {
            text = label
            setTextColor(Color.parseColor(textHex))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(dp(12), dp(7), dp(12), dp(7))
            background = makePillBg(bgHex, "#33FFFFFF", 14)
            isClickable = true
            isFocusable = true
            setOnClickListener { onClick() }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun showRecordingOverlay() {
        val cView = GestureMarkerView(overlayCtx)
        val cParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        )

        var downX = 0f
        var downY = 0f
        var downTime = 0L

        cView.setOnTouchListener { _, event ->
            if (isReplayingPassThrough) return@setOnTouchListener false
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.rawX
                    downY = event.rawY
                    downTime = System.currentTimeMillis()
                    cView.setLiveDrag(downX, downY, downX, downY)
                    true
                }

                MotionEvent.ACTION_MOVE -> {
                    cView.setLiveDrag(downX, downY, event.rawX, event.rawY)
                    true
                }

                MotionEvent.ACTION_UP -> {
                    val upX = event.rawX
                    val upY = event.rawY
                    val upTime = System.currentTimeMillis()
                    cView.clearLiveDrag()
                    val dist = hypot((upX - downX).toDouble(), (upY - downY).toDouble())
                    val isSwipe = dist >= 18.0
                    val duration = (upTime - downTime).coerceIn(if (isSwipe) 80L else 45L, 5000L)
                    val delayBefore = if (lastStepEndMs == 0L) 0L else (downTime - lastStepEndMs).coerceIn(0L, 60_000L)
                    lastStepEndMs = upTime
                    val step = GestureStep(
                        startX = downX,
                        startY = downY,
                        endX = if (isSwipe) upX else downX,
                        endY = if (isSwipe) upY else downY,
                        durationMs = duration,
                        delayBeforeMs = delayBefore,
                    )
                    recordedSteps.add(step)
                    cView.addMarker(step, recordedSteps.size)
                    tvBarTitle?.text = overlayCtx.getString(R.string.pro_rec_count, recordedSteps.size)

                    // Forward the captured gesture to the underlying app if Accessibility is connected.
                    val svc = ProAccessibilityService.instance
                    if (svc != null) {
                        forwardGesturePassThrough(svc, step)
                    }
                    true
                }

                MotionEvent.ACTION_CANCEL -> {
                    cView.clearLiveDrag()
                    true
                }

                else -> false
            }
        }

        captureView = cView
        captureParams = cParams
        try {
            windowManager.addView(cView, cParams)
        } catch (_: Exception) {
            captureView = null
            captureParams = null
            stopSelf()
            return
        }

        // Floating control bar positioned near the top (draggable, 2 compact rows)
        val bar = LinearLayout(overlayCtx).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(10), dp(7), dp(10), dp(7))
            background = makePillBg("#EE111827", "#66EF4444", 18)
            elevation = dp(10).toFloat()
        }
        val rowTop = LinearLayout(overlayCtx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val title = TextView(overlayCtx).apply {
            text = overlayCtx.getString(R.string.pro_rec_count, 0)
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(dp(4), 0, dp(8), 0)
        }
        tvBarTitle = title
        rowTop.addView(title)

        val btnUndo = makeChipButton(overlayCtx.getString(R.string.pro_btn_undo), "#334155") {
            if (recordedSteps.isNotEmpty()) {
                recordedSteps.removeAt(recordedSteps.lastIndex)
                cView.removeLastMarker()
                tvBarTitle?.text = overlayCtx.getString(R.string.pro_rec_count, recordedSteps.size)
            }
        }
        rowTop.addView(btnUndo, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { marginEnd = dp(5) })

        val btnSave = makeChipButton(overlayCtx.getString(R.string.btn_save), "#16A34A") {
            finishAndSaveRecording()
        }
        rowTop.addView(btnSave, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { marginEnd = dp(5) })

        val btnCancel = makeChipButton(overlayCtx.getString(R.string.btn_cancel), "#DC2626") {
            Toast.makeText(overlayCtx, overlayCtx.getString(R.string.pro_rec_cancelled), Toast.LENGTH_SHORT).show()
            stopSelf()
        }
        rowTop.addView(btnCancel)
        bar.addView(rowTop)

        fun appendSemanticStep(actionType: GestureActionType, toastRes: Int) {
            if (isReplayingPassThrough) return
            val now = System.currentTimeMillis()
            val delayBefore = if (recordedSteps.isEmpty()) 0L else (now - lastStepEndMs).coerceIn(0L, 60_000L)
            val step = GestureStep(
                durationMs = 50L,
                delayBeforeMs = delayBefore,
                actionType = actionType,
            )
            recordedSteps.add(step)
            cView.addMarker(step, recordedSteps.size)
            lastStepEndMs = now
            tvBarTitle?.text = overlayCtx.getString(R.string.pro_rec_count, recordedSteps.size)
            val svc = ProAccessibilityService.instance
            if (svc != null) {
                svc.dispatchStepAsync(step) { ok ->
                    mainHandler.post {
                        if (!ok) {
                            Toast.makeText(overlayCtx, overlayCtx.getString(toastRes), Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
        }

        val rowActions = LinearLayout(overlayCtx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            setPadding(0, dp(6), 0, 0)
        }
        val btnCopy = makeChipButton(overlayCtx.getString(R.string.pro_btn_rec_copy), "#0284C7") {
            appendSemanticStep(GestureActionType.COPY_SELECTION, R.string.pro_toast_copy_no_field)
        }
        rowActions.addView(btnCopy, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { marginEnd = dp(6) })

        val btnPaste = makeChipButton(overlayCtx.getString(R.string.pro_btn_rec_paste), "#4F46E5") {
            appendSemanticStep(GestureActionType.PASTE_CLIPBOARD, R.string.pro_toast_paste_no_field)
        }
        rowActions.addView(btnPaste)
        bar.addView(rowActions)

        val bParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = dp(48)
        }
        attachDrag(title, bar, bParams)
        barView = bar
        barParams = bParams
        try {
            windowManager.addView(bar, bParams)
        } catch (_: Exception) {
            removeAllOverlays()
            stopSelf()
        }
    }

    private fun forwardGesturePassThrough(svc: ProAccessibilityService, step: GestureStep) {
        val cView = captureView ?: return
        val cParams = captureParams ?: return
        isReplayingPassThrough = true
        cParams.flags = cParams.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
        try {
            windowManager.updateViewLayout(cView, cParams)
        } catch (_: Exception) {
            isReplayingPassThrough = false
            return
        }
        mainHandler.postDelayed({
            svc.dispatchStepAsync(step) {
                mainHandler.postDelayed({
                    lastStepEndMs = System.currentTimeMillis()
                    isReplayingPassThrough = false
                    val v = captureView ?: return@postDelayed
                    val p = captureParams ?: return@postDelayed
                    p.flags = p.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()
                    try {
                        windowManager.updateViewLayout(v, p)
                    } catch (_: Exception) {
                        // Overlay removed while replaying.
                    }
                }, 80L)
            }
        }, 40L)
    }

    private fun finishAndSaveRecording() {
        if (recordedSteps.isEmpty()) {
            Toast.makeText(overlayCtx, overlayCtx.getString(R.string.pro_rec_empty), Toast.LENGTH_SHORT).show()
            stopSelf()
            return
        }
        val stamp = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
        val macro = LocalGestureMacro(
            name = overlayCtx.getString(R.string.pro_rec_default_name, stamp),
            repeatCount = 1,
            steps = recordedSteps.toList(),
        )
        ProAutomationStorage.upsertGestureMacro(this, macro)
        Toast.makeText(
            overlayCtx,
            overlayCtx.getString(R.string.pro_rec_saved, macro.steps.size),
            Toast.LENGTH_SHORT,
        ).show()
        val open = Intent(this, ProAutomationActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            putExtra(ProAutomationActivity.EXTRA_INITIAL_TAB, 0)
            putExtra(ProAutomationActivity.EXTRA_EDIT_MACRO_ID, macro.id)
        }
        try {
            startActivity(open)
        } catch (_: Exception) {
            // Saved safely regardless.
        }
        stopSelf()
    }

    private fun showPlaybackBar(macroName: String, progress: String) {
        val bar = LinearLayout(overlayCtx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), dp(7), dp(8), dp(7))
            background = makePillBg("#EE111827", "#884F46E5", 22)
            elevation = dp(10).toFloat()
        }
        val title = TextView(overlayCtx).apply {
            text = overlayCtx.getString(R.string.pro_playing_pill, macroName, progress)
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(dp(4), 0, dp(10), 0)
        }
        tvBarTitle = title
        bar.addView(title)

        val btnStop = makeChipButton(overlayCtx.getString(R.string.btn_stop), "#DC2626") {
            ProAccessibilityService.stopPlayback()
            stopSelf()
        }
        bar.addView(btnStop)

        val bParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = dp(48)
        }
        attachDrag(title, bar, bParams)
        barView = bar
        barParams = bParams
        try {
            windowManager.addView(bar, bParams)
        } catch (_: Exception) {
            removeAllOverlays()
            stopSelf()
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun attachDrag(handle: View, root: View, params: WindowManager.LayoutParams) {
        var initX = 0
        var initY = 0
        var startX = 0f
        var startY = 0f
        handle.setOnTouchListener { _, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    initX = params.x
                    initY = params.y
                    startX = ev.rawX
                    startY = ev.rawY
                    true
                }

                MotionEvent.ACTION_MOVE -> {
                    val dx = (ev.rawX - startX).toInt()
                    val dy = (ev.rawY - startY).toInt()
                    if (abs(dx) > 2 || abs(dy) > 2) {
                        params.x = initX + dx
                        params.y = initY + dy
                        try {
                            windowManager.updateViewLayout(root, params)
                        } catch (_: Exception) {
                            // Ignore.
                        }
                    }
                    true
                }

                else -> false
            }
        }
    }

    private fun removeAllOverlays() {
        captureView?.let { v ->
            try {
                windowManager.removeView(v)
            } catch (_: Exception) {
            }
        }
        captureView = null
        captureParams = null
        barView?.let { v ->
            try {
                windowManager.removeView(v)
            } catch (_: Exception) {
            }
        }
        barView = null
        barParams = null
        tvBarTitle = null
    }

    private class GestureMarkerView(context: Context) : View(context) {
        private val density = context.resources.displayMetrics.density
        private val markers = mutableListOf<Pair<GestureStep, Int>>()
        private var liveStartX = -1f
        private var liveStartY = -1f
        private var liveEndX = -1f
        private var liveEndY = -1f
        private val locOnScreen = IntArray(2)

        private val tintPaint = Paint().apply {
            color = Color.argb(28, 79, 70, 229)
        }
        private val circleFill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(190, 79, 70, 229)
            style = Paint.Style.FILL
        }
        private val circleStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            style = Paint.Style.STROKE
            strokeWidth = 2f * density
        }
        private val linePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(220, 6, 182, 212)
            style = Paint.Style.STROKE
            strokeWidth = 4f * density
            strokeCap = Paint.Cap.ROUND
        }
        private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 11f * density
            textAlign = Paint.Align.CENTER
            typeface = Typeface.DEFAULT_BOLD
        }

        fun setLiveDrag(sx: Float, sy: Float, ex: Float, ey: Float) {
            liveStartX = sx
            liveStartY = sy
            liveEndX = ex
            liveEndY = ey
            invalidate()
        }

        fun clearLiveDrag() {
            liveStartX = -1f
            invalidate()
        }

        fun addMarker(step: GestureStep, index: Int) {
            markers.add(step to index)
            if (markers.size > 20) markers.removeAt(0)
            invalidate()
        }

        fun removeLastMarker() {
            if (markers.isNotEmpty()) markers.removeAt(markers.lastIndex)
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), tintPaint)
            getLocationOnScreen(locOnScreen)
            val ox = locOnScreen[0].toFloat()
            val oy = locOnScreen[1].toFloat()
            val r = 14f * density
            val textOffset = -(textPaint.descent() + textPaint.ascent()) / 2f

            for ((step, idx) in markers) {
                if (step.actionType != GestureActionType.GESTURE) continue
                val sx = step.startX - ox
                val sy = step.startY - oy
                if (step.isSwipe) {
                    val ex = step.endX - ox
                    val ey = step.endY - oy
                    canvas.drawLine(sx, sy, ex, ey, linePaint)
                    canvas.drawCircle(ex, ey, 6f * density, circleStroke)
                }
                canvas.drawCircle(sx, sy, r, circleFill)
                canvas.drawCircle(sx, sy, r, circleStroke)
                canvas.drawText(idx.toString(), sx, sy + textOffset, textPaint)
            }

            if (liveStartX >= 0f) {
                val sx = liveStartX - ox
                val sy = liveStartY - oy
                val ex = liveEndX - ox
                val ey = liveEndY - oy
                canvas.drawLine(sx, sy, ex, ey, linePaint)
                canvas.drawCircle(sx, sy, 10f * density, circleStroke)
            }
        }
    }
}
