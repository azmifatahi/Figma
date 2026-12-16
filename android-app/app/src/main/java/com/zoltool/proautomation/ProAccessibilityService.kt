package com.zoltool.proautomation

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Path
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.net.URLEncoder
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.coroutines.resume

/**
 * Isolated AccessibilityService for Smart Automation (Pro).
 *
 * Used strictly on-device for:
 *  - Playing back user-recorded local tap/swipe macros via [dispatchGesture].
 *  - Detecting the current foreground app package for user-selected voice scrolling.
 *  - Optionally opening WhatsApp and clicking Send for a user-configured fixed message.
 *
 * Never collects, logs, or transmits screen content off-device.
 */
class ProAccessibilityService : AccessibilityService() {

    interface PlaybackListener {
        fun onPlaybackStateChanged(isPlaying: Boolean, macroName: String, progressText: String)
    }

    companion object {
        @Volatile
        var instance: ProAccessibilityService? = null
            private set

        @Volatile
        var currentForegroundPackage: String? = null
            private set

        @Volatile
        var isPlaying: Boolean = false
            private set

        private val mainHandler = Handler(Looper.getMainLooper())
        private val connectionListeners = CopyOnWriteArraySet<(Boolean) -> Unit>()
        private val playbackListeners = CopyOnWriteArraySet<PlaybackListener>()
        private val stopRequested = AtomicBoolean(false)
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

        @Volatile
        private var playbackJob: Job? = null

        private const val MAX_TRAVERSAL_NODES = 600

        private val IGNORED_PACKAGES = setOf(
            "com.android.systemui",
            "android",
            "com.google.android.tts",
            "com.google.android.as",
            "com.google.android.permissioncontroller",
            "com.android.permissioncontroller",
            "com.samsung.android.honeyboard",
            "com.samsung.android.bixby.agent",
            "com.samsung.android.app.cocktailbarservice",
            "com.miui.securitycenter",
        )

        private fun isIgnoredPackage(pkg: String?): Boolean {
            if (pkg.isNullOrBlank()) return true
            if (pkg in IGNORED_PACKAGES) return true
            if (pkg.contains("inputmethod", ignoreCase = true) ||
                pkg.contains("keyboard", ignoreCase = true) ||
                pkg.contains(".ime.", ignoreCase = true) ||
                pkg.endsWith(".ime", ignoreCase = true)
            ) {
                return true
            }
            return false
        }

        fun isConnected(): Boolean = instance != null

        fun isServiceEnabledInSettings(context: Context): Boolean {
            val expectedFull = ComponentName(context, ProAccessibilityService::class.java).flattenToString()
            val expectedShort = ComponentName(context, ProAccessibilityService::class.java).flattenToShortString()
            val enabled = Settings.Secure.getString(
                context.contentResolver,
                Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES,
            ) ?: return false
            return enabled.split(':').any { entry ->
                entry.equals(expectedFull, ignoreCase = true) ||
                    entry.equals(expectedShort, ignoreCase = true)
            }
        }

        fun addConnectionListener(listener: (Boolean) -> Unit) {
            connectionListeners.add(listener)
        }

        fun removeConnectionListener(listener: (Boolean) -> Unit) {
            connectionListeners.remove(listener)
        }

        fun addPlaybackListener(listener: PlaybackListener) {
            playbackListeners.add(listener)
        }

        fun removePlaybackListener(listener: PlaybackListener) {
            playbackListeners.remove(listener)
        }

        private fun notifyConnection(connected: Boolean) {
            mainHandler.post { connectionListeners.forEach { it.invoke(connected) } }
        }

        private fun notifyPlayback(playing: Boolean, name: String, progress: String) {
            isPlaying = playing
            mainHandler.post {
                playbackListeners.forEach { it.onPlaybackStateChanged(playing, name, progress) }
            }
        }

        fun stopPlayback() {
            stopRequested.set(true)
            playbackJob?.cancel()
            playbackJob = null
            if (isPlaying) {
                notifyPlayback(false, "", "")
            }
        }

        fun openApp(context: Context, packageName: String): Boolean {
            if (packageName.isBlank()) return false
            val launch = context.packageManager.getLaunchIntentForPackage(packageName) ?: return false
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
            return try {
                context.startActivity(launch)
                true
            } catch (_: Exception) {
                false
            }
        }

        fun findWhatsAppPackage(context: Context): String? {
            val pm = context.packageManager
            for (pkg in listOf("com.whatsapp", "com.whatsapp.w4b")) {
                if (pm.getLaunchIntentForPackage(pkg) != null) return pkg
            }
            return null
        }

        fun playMacro(
            context: Context,
            macro: LocalGestureMacro,
            onFinished: ((Boolean, String?) -> Unit)? = null,
        ): Boolean {
            if (!ProAccessManager.isFeatureEnabled(context, ProAccessManager.Feature.LOCAL_AUTOMATION)) {
                onFinished?.invoke(false, "Pro automation is locked")
                return false
            }
            val svc = instance ?: run {
                onFinished?.invoke(false, "Accessibility service is not enabled")
                return false
            }
            if (macro.steps.isEmpty()) {
                onFinished?.invoke(false, "Macro has no steps")
                return false
            }
            stopPlayback()
            stopRequested.set(false)
            val repeats = macro.repeatCount.coerceIn(1, 999)
            val totalSteps = macro.steps.size
            val appCtx = context.applicationContext

            GestureRecorderOverlayService.startPlaybackStopBar(appCtx, macro.name, "1/$totalSteps")

            playbackJob = scope.launch {
                try {
                    for (round in 1..repeats) {
                        for ((idx, step) in macro.steps.withIndex()) {
                            if (stopRequested.get()) throw CancellationException("Stopped by user")
                            val progress = if (repeats > 1) {
                                "${idx + 1}/$totalSteps (x$round/$repeats)"
                            } else {
                                "${idx + 1}/$totalSteps"
                            }
                            notifyPlayback(true, macro.name, progress)
                            GestureRecorderOverlayService.updatePlaybackLabel(appCtx, macro.name, progress)

                            if (step.delayBeforeMs > 0L) {
                                delay(step.delayBeforeMs)
                            }
                            if (stopRequested.get()) throw CancellationException("Stopped by user")
                            svc.executeGestureStepSuspend(step)
                            delay(40L)
                        }
                    }
                    notifyPlayback(false, macro.name, "")
                    GestureRecorderOverlayService.stop(appCtx)
                    onFinished?.invoke(true, null)
                } catch (_: CancellationException) {
                    notifyPlayback(false, macro.name, "")
                    GestureRecorderOverlayService.stop(appCtx)
                    onFinished?.invoke(false, "Stopped")
                } catch (e: Exception) {
                    notifyPlayback(false, macro.name, "")
                    GestureRecorderOverlayService.stop(appCtx)
                    onFinished?.invoke(false, e.message ?: "Playback error")
                }
            }
            return true
        }
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        refreshForegroundPackageFromWindows()
        notifyConnection(true)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null) return
        when (event.eventType) {
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,
            AccessibilityEvent.TYPE_WINDOWS_CHANGED,
            -> {
                val resolved = refreshForegroundPackageFromWindows()
                if (resolved == null && event.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
                    val pkg = event.packageName?.toString()?.trim()
                    if (!isIgnoredPackage(pkg) && (event.isFullScreen || currentForegroundPackage.isNullOrBlank())) {
                        currentForegroundPackage = pkg
                    }
                }
            }
        }
    }

    /**
     * Queries live interactive application windows and `rootInActiveWindow` to determine
     * the actual foreground app package (more reliable than relying solely on window events
     * on TikTok, Facebook Reels, Recents, or after floating overlays).
     */
    fun resolveActiveForegroundPackage(): String? {
        return refreshForegroundPackageFromWindows() ?: currentForegroundPackage
    }

    private fun refreshForegroundPackageFromWindows(): String? {
        // 1. Inspect active/focused application windows (highest z-layer first).
        try {
            val winList = windows
            if (!winList.isNullOrEmpty()) {
                val appWindows = winList
                    .filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
                    .sortedWith(
                        compareByDescending<AccessibilityWindowInfo> { it.isActive }
                            .thenByDescending { it.isFocused }
                            .thenByDescending { it.layer },
                    )
                for (win in appWindows) {
                    val pkg = win.root?.packageName?.toString()?.trim()
                    if (!isIgnoredPackage(pkg)) {
                        currentForegroundPackage = pkg
                        return pkg
                    }
                }
            }
        } catch (_: Exception) {
            // Fall through to rootInActiveWindow.
        }

        // 2. Fallback to rootInActiveWindow.
        try {
            val rootPkg = rootInActiveWindow?.packageName?.toString()?.trim()
            if (!isIgnoredPackage(rootPkg)) {
                currentForegroundPackage = rootPkg
                return rootPkg
            }
        } catch (_: Exception) {
            // Keep last known foreground package.
        }
        return null
    }

    override fun onInterrupt() {
        stopPlayback()
    }

    override fun onUnbind(intent: Intent?): Boolean {
        stopPlayback()
        if (instance === this) instance = null
        notifyConnection(false)
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        stopPlayback()
        if (instance === this) instance = null
        notifyConnection(false)
        super.onDestroy()
    }

    private fun screenSize(): Pair<Float, Float> {
        val wm = getSystemService(WindowManager::class.java)
        return if (wm != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.maximumWindowMetrics.bounds
            bounds.width().toFloat().coerceAtLeast(320f) to bounds.height().toFloat().coerceAtLeast(480f)
        } else {
            val dm = resources.displayMetrics
            dm.widthPixels.toFloat().coerceAtLeast(320f) to dm.heightPixels.toFloat().coerceAtLeast(480f)
        }
    }

    suspend fun dispatchStepSuspend(step: GestureStep): Boolean {
        val (w, h) = screenSize()
        val sx = step.startX.coerceIn(1f, w - 1f)
        val sy = step.startY.coerceIn(1f, h - 1f)
        val ex = step.endX.coerceIn(1f, w - 1f)
        val ey = step.endY.coerceIn(1f, h - 1f)
        val path = Path().apply {
            moveTo(sx, sy)
            if (step.isSwipe) lineTo(ex, ey)
        }
        val duration = step.durationMs.coerceIn(if (step.isSwipe) 60L else 30L, 10_000L)
        val stroke = GestureDescription.StrokeDescription(path, 0L, duration)
        val desc = GestureDescription.Builder().addStroke(stroke).build()
        return try {
            withTimeoutOrNull(duration + 2500L) {
                suspendCancellableCoroutine { cont ->
                    val accepted = dispatchGesture(
                        desc,
                        object : GestureResultCallback() {
                            override fun onCompleted(gestureDescription: GestureDescription?) {
                                if (cont.isActive) cont.resume(true)
                            }

                            override fun onCancelled(gestureDescription: GestureDescription?) {
                                if (cont.isActive) cont.resume(false)
                            }
                        },
                        null,
                    )
                    if (!accepted && cont.isActive) cont.resume(false)
                }
            } ?: false
        } catch (_: Exception) {
            false
        }
    }

    suspend fun executeGestureStepSuspend(step: GestureStep): Boolean {
        return when (step.actionType) {
            GestureActionType.GESTURE -> dispatchStepSuspend(step)
            GestureActionType.TYPE_TEXT -> performTypeExactText(step.text)
            GestureActionType.PASTE_CLIPBOARD -> performPasteFromClipboard()
            GestureActionType.COPY_SELECTION -> performCopySelection()
        }
    }

    private fun candidateAppRoots(): List<AccessibilityNodeInfo> {
        val roots = mutableListOf<AccessibilityNodeInfo>()
        try {
            val winList = windows
            if (!winList.isNullOrEmpty()) {
                val appWindows = winList
                    .filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
                    .sortedWith(
                        compareByDescending<AccessibilityWindowInfo> { it.isActive }
                            .thenByDescending { it.isFocused }
                            .thenByDescending { it.layer },
                    )
                for (win in appWindows) {
                    val r = win.root ?: continue
                    val pkg = r.packageName?.toString()?.trim()
                    if (!isIgnoredPackage(pkg)) roots.add(r)
                }
            }
        } catch (_: Exception) {
        }
        if (roots.isEmpty()) {
            try {
                rootInActiveWindow?.let { r ->
                    val pkg = r.packageName?.toString()?.trim()
                    if (!isIgnoredPackage(pkg)) roots.add(r)
                }
            } catch (_: Exception) {
            }
        }
        return roots
    }

    private fun findTargetNode(predicate: (AccessibilityNodeInfo) -> Boolean): AccessibilityNodeInfo? {
        val roots = candidateAppRoots()
        for (root in roots) {
            val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (focused != null && predicate(focused)) return focused
        }
        for (root in roots) {
            val queue = ArrayDeque<AccessibilityNodeInfo>()
            queue.add(root)
            var visited = 0
            while (queue.isNotEmpty() && visited < 400) {
                val node = queue.removeFirst()
                visited++
                if (predicate(node)) return node
                val count = node.childCount.coerceAtMost(40)
                for (i in 0 until count) {
                    node.getChild(i)?.let { queue.add(it) }
                }
            }
        }
        return null
    }

    private suspend fun performTypeExactText(exactText: String): Boolean {
        if (exactText.isEmpty()) return true
        val node = findTargetNode { it.isEditable && it.isVisibleToUser }
            ?: findTargetNode { it.isEditable }
            ?: return false
        node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        val curText = if (node.isShowingHintText) "" else (node.text?.toString() ?: "")
        val rawStart = node.textSelectionStart
        val rawEnd = node.textSelectionEnd
        val updated = if (rawStart in 0..curText.length && rawEnd in 0..curText.length) {
            val lo = minOf(rawStart, rawEnd)
            val hi = maxOf(rawStart, rawEnd)
            curText.substring(0, lo) + exactText + curText.substring(hi)
        } else {
            curText + exactText
        }
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, updated)
        }
        if (node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) {
            return true
        }
        // Fallback for WebView / custom editors that reject ACTION_SET_TEXT: paste and restore prior clip.
        return withContext(Dispatchers.Main) {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return@withContext false
            val prevClip = runCatching { cm.primaryClip }.getOrNull()
            try {
                cm.setPrimaryClip(ClipData.newPlainText("ZolTool", exactText))
                delay(40L)
                val pasted = node.performAction(AccessibilityNodeInfo.ACTION_PASTE)
                if (prevClip != null) {
                    delay(120L)
                    runCatching { cm.setPrimaryClip(prevClip) }
                }
                pasted
            } catch (_: Exception) {
                false
            }
        }
    }

    private fun performPasteFromClipboard(): Boolean {
        val node = findTargetNode { it.isEditable && it.isVisibleToUser }
            ?: findTargetNode { it.isEditable }
            ?: return false
        node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        return node.performAction(AccessibilityNodeInfo.ACTION_PASTE)
    }

    private suspend fun performCopySelection(): Boolean {
        val selectedNode = findTargetNode {
            it.textSelectionStart >= 0 && it.textSelectionEnd >= 0 && it.textSelectionStart != it.textSelectionEnd
        }
        if (selectedNode != null) {
            if (selectedNode.performAction(AccessibilityNodeInfo.ACTION_COPY)) return true
            val txt = if (selectedNode.isShowingHintText) "" else (selectedNode.text?.toString() ?: "")
            val lo = minOf(selectedNode.textSelectionStart, selectedNode.textSelectionEnd).coerceIn(0, txt.length)
            val hi = maxOf(selectedNode.textSelectionStart, selectedNode.textSelectionEnd).coerceIn(0, txt.length)
            val slice = txt.substring(lo, hi)
            if (slice.isNotEmpty()) {
                return withContext(Dispatchers.Main) {
                    runCatching {
                        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                        cm?.setPrimaryClip(ClipData.newPlainText("ZolTool", slice))
                        cm != null
                    }.getOrDefault(false)
                }
            }
        }
        val editable = findTargetNode { it.isEditable && it.isVisibleToUser }
            ?: findTargetNode { it.isEditable }
            ?: return false
        if (editable.performAction(AccessibilityNodeInfo.ACTION_COPY)) return true
        val txt = if (editable.isShowingHintText) "" else (editable.text?.toString() ?: "")
        if (txt.isEmpty()) return false
        val selArgs = Bundle().apply {
            putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, 0)
            putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, txt.length)
        }
        editable.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, selArgs)
        if (editable.performAction(AccessibilityNodeInfo.ACTION_COPY)) return true
        return withContext(Dispatchers.Main) {
            runCatching {
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                cm?.setPrimaryClip(ClipData.newPlainText("ZolTool", txt))
                cm != null
            }.getOrDefault(false)
        }
    }

    fun dispatchStepAsync(step: GestureStep, onDone: ((Boolean) -> Unit)? = null) {
        scope.launch {
            val ok = executeGestureStepSuspend(step)
            onDone?.invoke(ok)
        }
    }

    /** Swipe finger upward to move content down (next reel/video/post). */
    fun performScrollDown(durationMs: Long = 260L, onDone: ((Boolean) -> Unit)? = null) {
        val (w, h) = screenSize()
        // Slightly left of center to avoid TikTok/Reels right-side buttons and system edge-back zones.
        val step = GestureStep(
            startX = w * 0.48f,
            startY = h * 0.74f,
            endX = w * 0.48f,
            endY = h * 0.24f,
            durationMs = durationMs.coerceIn(120L, 900L),
        )
        dispatchStepAsync(step) { ok ->
            if (ok) {
                onDone?.invoke(true)
            } else {
                onDone?.invoke(tryNodeScroll(forward = true))
            }
        }
    }

    /** Swipe finger downward to move content up (previous reel/video/post). */
    fun performScrollUp(durationMs: Long = 260L, onDone: ((Boolean) -> Unit)? = null) {
        val (w, h) = screenSize()
        val step = GestureStep(
            startX = w * 0.48f,
            startY = h * 0.28f,
            endX = w * 0.48f,
            endY = h * 0.76f,
            durationMs = durationMs.coerceIn(120L, 900L),
        )
        dispatchStepAsync(step) { ok ->
            if (ok) {
                onDone?.invoke(true)
            } else {
                onDone?.invoke(tryNodeScroll(forward = false))
            }
        }
    }

    private fun tryNodeScroll(forward: Boolean): Boolean {
        val root = try {
            rootInActiveWindow
        } catch (_: Exception) {
            null
        } ?: return false
        val action = if (forward) {
            AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
        } else {
            AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
        }
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var visited = 0
        while (queue.isNotEmpty() && visited < MAX_TRAVERSAL_NODES) {
            val node = queue.removeFirst()
            visited++
            if (node.isVisibleToUser && node.isScrollable) {
                if (node.performAction(action)) return true
            }
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { queue.addLast(it) }
            }
        }
        return false
    }

    /**
     * Opens WhatsApp and sends [exactMessageText] verbatim (no current time is ever injected).
     * Returns `(true, null)` on success or `(false, errorMessage)` on failure.
     */
    suspend fun sendWhatsAppMessageSuspend(
        phone: String,
        contactName: String,
        exactMessageText: String,
    ): Pair<Boolean, String?> {
        val waPkg = findWhatsAppPackage(this) ?: return false to "WhatsApp is not installed"
        val digits = phone.filter { it.isDigit() }
        val encoded = URLEncoder.encode(exactMessageText, "UTF-8").replace("+", "%20")

        if (digits.isNotEmpty()) {
            val uri = Uri.parse("https://api.whatsapp.com/send?phone=$digits&text=$encoded")
            val intent = Intent(Intent.ACTION_VIEW, uri).apply {
                setPackage(waPkg)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
            try {
                startActivity(intent)
            } catch (e: Exception) {
                return false to (e.message ?: "Failed to open WhatsApp")
            }
        } else if (contactName.isNotBlank()) {
            if (!openApp(this, waPkg)) return false to "Failed to launch WhatsApp"
            delay(1400L)
            val root = rootInActiveWindow ?: return false to "WhatsApp window unavailable (is screen unlocked?)"
            val searchBtn = findFirstByIdOrDesc(
                root,
                listOf("$waPkg:id/menuitem_search", "$waPkg:id/my_search_bar", "$waPkg:id/search_icon"),
                listOf("Search", "بحث"),
            )
            if (searchBtn != null) {
                clickOrParent(searchBtn)
                delay(650L)
            }
            val searchRoot = rootInActiveWindow ?: return false to "WhatsApp search unavailable"
            val searchInput = findFirstByIdOrDesc(
                searchRoot,
                listOf("$waPkg:id/search_input", "$waPkg:id/search_src_text"),
                listOf("Search", "بحث"),
            ) ?: findEditableNode(searchRoot)
            if (searchInput != null) {
                setNodeText(searchInput, contactName)
                delay(1100L)
            }
            val resultsRoot = rootInActiveWindow ?: return false to "Contact list unavailable"
            val matches = resultsRoot.findAccessibilityNodeInfosByText(contactName)
            val contactNode = matches?.firstOrNull { !it.isEditable }
            if (contactNode == null) {
                return false to "Contact not found in WhatsApp: $contactName"
            }
            clickOrParent(contactNode)
            delay(900L)
        } else {
            return false to "Phone number or contact name is required"
        }

        // Wait up to 9 seconds for chat screen, ensure exact fixed message is in entry, and click Send.
        var textInjected = false
        for (attempt in 0 until 22) {
            delay(420L)
            val root = rootInActiveWindow ?: continue
            val rootPkg = root.packageName?.toString() ?: ""
            if (rootPkg != waPkg) continue

            val sendBtn = findFirstByIdOrDesc(
                root,
                listOf("$waPkg:id/send"),
                listOf("Send", "إرسال"),
            )
            val entry = findFirstByIdOrDesc(
                root,
                listOf("$waPkg:id/entry"),
                emptyList(),
            ) ?: findEditableNode(root)

            if (exactMessageText.isNotEmpty() && entry != null && !textInjected) {
                val current = entry.text?.toString() ?: ""
                if (current != exactMessageText) {
                    setNodeText(entry, exactMessageText)
                    textInjected = true
                    delay(300L)
                    continue
                }
                textInjected = true
            }

            if (sendBtn != null && sendBtn.isEnabled && (exactMessageText.isEmpty() || textInjected)) {
                val clicked = clickOrParent(sendBtn)
                if (clicked) return true to null
            }
        }
        return false to "WhatsApp send button not found (ensure screen is unlocked and chat opened)"
    }

    private fun setNodeText(node: AccessibilityNodeInfo, text: String) {
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
    }

    private fun clickOrParent(node: AccessibilityNodeInfo): Boolean {
        var cur: AccessibilityNodeInfo? = node
        var depth = 0
        while (cur != null && depth < 6) {
            if (cur.isClickable) {
                return cur.performAction(AccessibilityNodeInfo.ACTION_CLICK)
            }
            cur = cur.parent
            depth++
        }
        return false
    }

    private fun findFirstByIdOrDesc(
        root: AccessibilityNodeInfo,
        ids: List<String>,
        descriptions: List<String>,
    ): AccessibilityNodeInfo? {
        for (id in ids) {
            val found = root.findAccessibilityNodeInfosByViewId(id)
            val visible = found?.firstOrNull { it.isVisibleToUser }
            if (visible != null) return visible
        }
        if (descriptions.isEmpty()) return null
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var visited = 0
        while (queue.isNotEmpty() && visited < MAX_TRAVERSAL_NODES) {
            val node = queue.removeFirst()
            visited++
            val desc = node.contentDescription?.toString()?.trim() ?: ""
            if (desc.isNotEmpty() && node.isVisibleToUser && descriptions.any { desc.equals(it, ignoreCase = true) }) {
                return node
            }
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { queue.addLast(it) }
            }
        }
        return null
    }

    private fun findEditableNode(root: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var visited = 0
        while (queue.isNotEmpty() && visited < MAX_TRAVERSAL_NODES) {
            val node = queue.removeFirst()
            visited++
            if (node.isEditable && node.isVisibleToUser) return node
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { queue.addLast(it) }
            }
        }
        return null
    }
}
