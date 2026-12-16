package com.zoltool.app

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.RectF
import android.graphics.Shader
import android.util.AttributeSet
import android.view.View
import android.view.animation.AccelerateDecelerateInterpolator
import kotlin.math.min

/**
 * Modern translucent viewfinder overlay with a rounded cutout, rounded glowing corner brackets,
 * and a smooth animated scan beam.
 */
class QrScannerOverlayView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    enum class FrameState {
        SCANNING,
        SUCCESS,
        INVALID,
    }

    private val density = resources.displayMetrics.density
    private val cutoutRect = RectF()
    private val cutoutRadius = 26f * density
    private val bracketLength = 34f * density

    private var frameState = FrameState.SCANNING
    private var scanFraction = 0.08f
    private var scanAnimator: ValueAnimator? = null

    private val scrimPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#AD070B14")
        style = Paint.Style.FILL
    }

    private val clearPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        xfermode = PorterDuffXfermode(PorterDuff.Mode.CLEAR)
    }

    private val subtleBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#38FFFFFF")
        style = Paint.Style.STROKE
        strokeWidth = 1.25f * density
    }

    private val bracketGlowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 8f * density
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }

    private val bracketPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 4f * density
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }

    private val beamLinePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }

    private val beamHaloPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }

    private val bracketPath = Path()
    private val clipPath = Path()

    init {
        setLayerType(LAYER_TYPE_HARDWARE, null)
        applyStateColors()
    }

    fun getCutoutBottomPx(): Float = cutoutRect.bottom

    fun setFrameState(state: FrameState) {
        if (frameState == state) return
        frameState = state
        applyStateColors()
        if (state == FrameState.SUCCESS) {
            stopScanAnimation()
        } else if (isAttachedToWindow) {
            startScanAnimation()
        }
        invalidate()
    }

    private fun applyStateColors() {
        val (stroke, glow) = when (frameState) {
            FrameState.SCANNING -> Color.parseColor("#22D3EE") to Color.parseColor("#3B22D3EE")
            FrameState.SUCCESS -> Color.parseColor("#22C55E") to Color.parseColor("#5522C55E")
            FrameState.INVALID -> Color.parseColor("#F59E0B") to Color.parseColor("#50F59E0B")
        }
        bracketPaint.color = stroke
        bracketGlowPaint.color = glow
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        val boxSize = min(w * 0.70f, 268f * density).coerceIn(180f * density, min(w, h) * 0.80f)
        val cx = w * 0.5f
        val cy = h * 0.43f
        cutoutRect.set(
            cx - boxSize * 0.5f,
            cy - boxSize * 0.5f,
            cx + boxSize * 0.5f,
            cy + boxSize * 0.5f,
        )
        rebuildPaths()
    }

    private fun rebuildPaths() {
        clipPath.reset()
        clipPath.addRoundRect(cutoutRect, cutoutRadius, cutoutRadius, Path.Direction.CW)

        val l = cutoutRect.left
        val t = cutoutRect.top
        val r = cutoutRect.right
        val b = cutoutRect.bottom
        val rad = cutoutRadius
        val ext = bracketLength

        bracketPath.reset()
        // Top-left
        bracketPath.moveTo(l, t + rad + ext * 0.45f)
        bracketPath.lineTo(l, t + rad)
        bracketPath.quadTo(l, t, l + rad, t)
        bracketPath.lineTo(l + rad + ext * 0.45f, t)
        // Top-right
        bracketPath.moveTo(r - rad - ext * 0.45f, t)
        bracketPath.lineTo(r - rad, t)
        bracketPath.quadTo(r, t, r, t + rad)
        bracketPath.lineTo(r, t + rad + ext * 0.45f)
        // Bottom-right
        bracketPath.moveTo(r, b - rad - ext * 0.45f)
        bracketPath.lineTo(r, b - rad)
        bracketPath.quadTo(r, b, r - rad, b)
        bracketPath.lineTo(r - rad - ext * 0.45f, b)
        // Bottom-left
        bracketPath.moveTo(l + rad + ext * 0.45f, b)
        bracketPath.lineTo(l + rad, b)
        bracketPath.quadTo(l, b, l, b - rad)
        bracketPath.lineTo(l, b - rad - ext * 0.45f)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (cutoutRect.isEmpty) return

        val saved = canvas.saveLayer(0f, 0f, width.toFloat(), height.toFloat(), null)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), scrimPaint)
        canvas.drawRoundRect(cutoutRect, cutoutRadius, cutoutRadius, clearPaint)
        canvas.restoreToCount(saved)

        // Subtle glass frame outline
        canvas.drawRoundRect(cutoutRect, cutoutRadius, cutoutRadius, subtleBorderPaint)

        // Animated scan beam clipped inside cutout
        if (frameState != FrameState.SUCCESS) {
            val padY = 14f * density
            val y = cutoutRect.top + padY + (cutoutRect.height() - padY * 2f) * scanFraction
            val padX = 12f * density
            val left = cutoutRect.left + padX
            val right = cutoutRect.right - padX
            val haloH = 26f * density
            val accent = if (frameState == FrameState.INVALID) "#F59E0B" else "#22D3EE"
            val accentColor = Color.parseColor(accent)
            val transparent = Color.argb(0, Color.red(accentColor), Color.green(accentColor), Color.blue(accentColor))
            val softHalo = Color.argb(58, Color.red(accentColor), Color.green(accentColor), Color.blue(accentColor))

            canvas.save()
            canvas.clipPath(clipPath)
            beamHaloPaint.shader = LinearGradient(
                0f,
                y - haloH,
                0f,
                y + haloH,
                intArrayOf(transparent, softHalo, transparent),
                floatArrayOf(0f, 0.5f, 1f),
                Shader.TileMode.CLAMP,
            )
            canvas.drawRect(left, y - haloH, right, y + haloH, beamHaloPaint)

            beamLinePaint.shader = LinearGradient(
                left,
                0f,
                right,
                0f,
                intArrayOf(transparent, accentColor, Color.WHITE, accentColor, transparent),
                floatArrayOf(0f, 0.2f, 0.5f, 0.8f, 1f),
                Shader.TileMode.CLAMP,
            )
            val lineHalf = 1.4f * density
            canvas.drawRoundRect(left, y - lineHalf, right, y + lineHalf, lineHalf, lineHalf, beamLinePaint)
            canvas.restore()
        }

        // Glowing rounded corner brackets
        canvas.drawPath(bracketPath, bracketGlowPaint)
        canvas.drawPath(bracketPath, bracketPaint)
    }

    fun startScanAnimation() {
        if (frameState == FrameState.SUCCESS) return
        if (scanAnimator?.isRunning == true) return
        scanAnimator?.cancel()
        scanAnimator = ValueAnimator.ofFloat(0f, 1f).apply {
            duration = 2100L
            repeatMode = ValueAnimator.REVERSE
            repeatCount = ValueAnimator.INFINITE
            interpolator = AccelerateDecelerateInterpolator()
            addUpdateListener { anim ->
                scanFraction = anim.animatedValue as Float
                invalidate()
            }
            start()
        }
    }

    fun stopScanAnimation() {
        scanAnimator?.cancel()
        scanAnimator = null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        startScanAnimation()
    }

    override fun onDetachedFromWindow() {
        stopScanAnimation()
        super.onDetachedFromWindow()
    }
}
