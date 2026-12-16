package com.zoltool.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Size
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.widget.ImageButton
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.NotFoundException
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.common.HybridBinarizer
import java.util.EnumMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.min

/**
 * Full-screen offline CameraX + ZXing QR code scanner for instant Bluetooth Classic pairing
 * with ZolTool Desktop. Requires zero Google Play Services.
 */
class QrScannerActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_MAC = "extra_qr_mac"
        const val EXTRA_PIN = "extra_qr_pin"
        const val EXTRA_NAME = "extra_qr_name"
    }

    private lateinit var previewView: PreviewView
    private lateinit var overlayView: QrScannerOverlayView
    private lateinit var btnTorch: ImageButton
    private lateinit var tvFeedback: TextView

    private val mainHandler = Handler(Looper.getMainLooper())
    private val handled = AtomicBoolean(false)
    private lateinit var cameraExecutor: ExecutorService
    private var boundCamera: Camera? = null
    private var torchEnabled = false
    private var lastInvalidToastAtMs = 0L
    private var frameCounter = 0
    private var yBuffer = ByteArray(0)

    private val qrReader: MultiFormatReader by lazy {
        MultiFormatReader().apply {
            val hints = EnumMap<DecodeHintType, Any>(DecodeHintType::class.java)
            hints[DecodeHintType.POSSIBLE_FORMATS] = listOf(BarcodeFormat.QR_CODE)
            hints[DecodeHintType.TRY_HARDER] = true
            setHints(hints)
        }
    }

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(ThemeAndLocaleHelper.wrapActivityContext(newBase))
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContentView(R.layout.activity_qr_scanner)

        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.isAppearanceLightStatusBars = false
        controller.isAppearanceLightNavigationBars = false

        previewView = findViewById(R.id.previewView)
        overlayView = findViewById(R.id.scannerOverlay)
        btnTorch = findViewById(R.id.btnScannerTorch)
        tvFeedback = findViewById(R.id.tvScannerFeedback)

        val topBar = findViewById<View>(R.id.topBar)
        val bottomContainer = findViewById<View>(R.id.bottomContainer)
        val baseTop = topBar.paddingTop
        val baseBottom = bottomContainer.paddingBottom
        ViewCompat.setOnApplyWindowInsetsListener(topBar) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            view.setPadding(view.paddingLeft, baseTop + bars.top, view.paddingRight, view.paddingBottom)
            insets
        }
        ViewCompat.setOnApplyWindowInsetsListener(bottomContainer) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            view.setPadding(view.paddingLeft, view.paddingTop, view.paddingRight, baseBottom + bars.bottom)
            insets
        }

        findViewById<View>(R.id.btnScannerBack).setOnClickListener { finish() }
        findViewById<View>(R.id.btnScannerManual).setOnClickListener { finish() }
        btnTorch.setOnClickListener { toggleTorch() }

        // Tap anywhere on the preview to trigger auto-focus.
        previewView.setOnTouchListener { _, event ->
            if (event.action == MotionEvent.ACTION_UP) {
                val cam = boundCamera ?: return@setOnTouchListener false
                val point = previewView.meteringPointFactory.createPoint(event.x, event.y)
                val action = FocusMeteringAction.Builder(point, FocusMeteringAction.FLAG_AF)
                    .setAutoCancelDuration(3, TimeUnit.SECONDS)
                    .build()
                runCatching { cam.cameraControl.startFocusAndMetering(action) }
            }
            true
        }

        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this, R.string.qr_err_camera_permission, Toast.LENGTH_LONG).show()
            finish()
            return
        }

        cameraExecutor = Executors.newSingleThreadExecutor()
        startCamera()
    }

    private fun startCamera() {
        val providerFuture = ProcessCameraProvider.getInstance(this)
        providerFuture.addListener(
            {
                if (isFinishing || isDestroyed) return@addListener
                try {
                    val provider = providerFuture.get()
                    val selector = if (provider.hasCamera(CameraSelector.DEFAULT_BACK_CAMERA)) {
                        CameraSelector.DEFAULT_BACK_CAMERA
                    } else {
                        CameraSelector.DEFAULT_FRONT_CAMERA
                    }

                    val preview = Preview.Builder()
                        .build()
                        .also { it.setSurfaceProvider(previewView.surfaceProvider) }

                    val resolutionSelector = ResolutionSelector.Builder()
                        .setResolutionStrategy(
                            ResolutionStrategy(
                                Size(1280, 720),
                                ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER,
                            ),
                        )
                        .build()

                    val analysis = ImageAnalysis.Builder()
                        .setResolutionSelector(resolutionSelector)
                        .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                        .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_YUV_420_888)
                        .build()
                        .also { it.setAnalyzer(cameraExecutor, ::analyzeFrame) }

                    provider.unbindAll()
                    val camera = provider.bindToLifecycle(this, selector, preview, analysis)
                    boundCamera = camera
                    btnTorch.visibility = if (camera.cameraInfo.hasFlashUnit()) View.VISIBLE else View.INVISIBLE
                } catch (_: Exception) {
                    Toast.makeText(this, R.string.qr_err_camera_start, Toast.LENGTH_LONG).show()
                    finish()
                }
            },
            ContextCompat.getMainExecutor(this),
        )
    }

    private fun toggleTorch() {
        val camera = boundCamera ?: return
        if (!camera.cameraInfo.hasFlashUnit()) return
        torchEnabled = !torchEnabled
        runCatching { camera.cameraControl.enableTorch(torchEnabled) }
        btnTorch.setImageResource(if (torchEnabled) R.drawable.ic_flash_on else R.drawable.ic_flash_off)
        btnTorch.imageTintList = ColorStateList.valueOf(
            if (torchEnabled) Color.parseColor("#FDE047") else Color.WHITE,
        )
    }

    private fun analyzeFrame(image: ImageProxy) {
        try {
            if (handled.get()) return
            val width = image.width
            val height = image.height
            if (width <= 0 || height <= 0 || image.planes.isEmpty()) return

            val yPlane = image.planes[0]
            val rowStride = yPlane.rowStride
            val pixelStride = yPlane.pixelStride
            val buffer = yPlane.buffer
            val needed = width * height
            if (yBuffer.size < needed) {
                yBuffer = ByteArray(needed)
            }

            buffer.rewind()
            if (pixelStride == 1 && rowStride == width) {
                buffer.get(yBuffer, 0, min(needed, buffer.remaining()))
            } else if (pixelStride == 1) {
                val limit = buffer.limit()
                for (row in 0 until height) {
                    val rowStart = row * rowStride
                    if (rowStart >= limit) break
                    val toRead = min(width, limit - rowStart)
                    buffer.position(rowStart)
                    buffer.get(yBuffer, row * width, toRead)
                }
            } else {
                val limit = buffer.limit()
                var outIdx = 0
                for (row in 0 until height) {
                    val rowStart = row * rowStride
                    for (col in 0 until width) {
                        val pos = rowStart + col * pixelStride
                        yBuffer[outIdx++] = if (pos < limit) buffer.get(pos) else 0
                    }
                }
            }

            // QR codes are orientation-invariant: decode a fast central square first,
            // and fall back to the full frame on every second tick for off-center scans.
            val cropSize = (min(width, height) * 0.78f).toInt().coerceAtLeast(1)
            val cropLeft = ((width - cropSize) / 2).coerceAtLeast(0)
            val cropTop = ((height - cropSize) / 2).coerceAtLeast(0)

            var rawText = decodeRegion(yBuffer, width, height, cropLeft, cropTop, cropSize, cropSize)
            frameCounter++
            if (rawText == null && frameCounter % 2 == 0) {
                rawText = decodeRegion(yBuffer, width, height, 0, 0, width, height)
            }
            if (rawText != null) {
                onQrTextDetected(rawText)
            }
        } catch (_: Throwable) {
            // Keep scanning smoothly even if a transient camera frame is malformed.
        } finally {
            image.close()
        }
    }

    private fun decodeRegion(
        data: ByteArray,
        width: Int,
        height: Int,
        left: Int,
        top: Int,
        rectWidth: Int,
        rectHeight: Int,
    ): String? {
        return try {
            val source = PlanarYUVLuminanceSource(data, width, height, left, top, rectWidth, rectHeight, false)
            val bitmap = BinaryBitmap(HybridBinarizer(source))
            qrReader.decodeWithState(bitmap)?.text
        } catch (_: NotFoundException) {
            null
        } catch (_: Exception) {
            null
        } finally {
            qrReader.reset()
        }
    }

    private fun onQrTextDetected(rawText: String) {
        val parsed = QrPairingParser.parse(rawText)
        if (parsed == null) {
            val now = SystemClock.elapsedRealtime()
            if (now - lastInvalidToastAtMs >= 2000L) {
                lastInvalidToastAtMs = now
                mainHandler.post {
                    if (isFinishing || isDestroyed || handled.get()) return@post
                    overlayView.setFrameState(QrScannerOverlayView.FrameState.INVALID)
                    tvFeedback.setText(R.string.qr_err_invalid_code)
                    tvFeedback.setTextColor(Color.parseColor("#FDE68A"))
                    tvFeedback.visibility = View.VISIBLE
                    mainHandler.postDelayed(
                        {
                            if (!isFinishing && !isDestroyed && !handled.get()) {
                                overlayView.setFrameState(QrScannerOverlayView.FrameState.SCANNING)
                                tvFeedback.visibility = View.GONE
                            }
                        },
                        1300L,
                    )
                }
            }
            return
        }

        if (!handled.compareAndSet(false, true)) return
        mainHandler.post {
            if (isFinishing || isDestroyed) return@post
            val haptic = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                HapticFeedbackConstants.CONFIRM
            } else {
                HapticFeedbackConstants.LONG_PRESS
            }
            overlayView.performHapticFeedback(haptic)
            overlayView.setFrameState(QrScannerOverlayView.FrameState.SUCCESS)
            val label = parsed.name.ifBlank { parsed.mac }
            tvFeedback.text = getString(R.string.qr_scanner_found, label, parsed.pin)
            tvFeedback.setTextColor(Color.parseColor("#86EFAC"))
            tvFeedback.visibility = View.VISIBLE
            mainHandler.postDelayed(
                {
                    if (isFinishing || isDestroyed) return@postDelayed
                    val result = Intent()
                        .putExtra(EXTRA_MAC, parsed.mac)
                        .putExtra(EXTRA_PIN, parsed.pin)
                        .putExtra(EXTRA_NAME, parsed.name)
                    setResult(RESULT_OK, result)
                    finish()
                },
                420L,
            )
        }
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        if (::cameraExecutor.isInitialized) {
            cameraExecutor.shutdownNow()
        }
        super.onDestroy()
    }
}
