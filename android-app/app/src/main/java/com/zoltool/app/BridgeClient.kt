package com.zoltool.app

import android.content.Context
import android.os.Handler
import android.os.Looper
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.TimeUnit

object BridgeClient : TransportClient {
    override val mode: ConnectionMode = ConnectionMode.WIFI

    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<TransportClient.Listener>()
    private val socketLock = Any()
    private val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .writeTimeout(10, TimeUnit.SECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    @Volatile
    private var appContext: Context? = null

    @Volatile
    private var socket: WebSocket? = null

    @Volatile
    private var currentUrl: String = ""

    @Volatile
    private var currentPin: String = ""

    @Volatile
    private var shouldReconnect: Boolean = false

    @Volatile
    private var reconnectAttempt: Int = 0

    @Volatile
    override var lastStatus: TransportClient.StatusSnapshot = TransportClient.StatusSnapshot(mode = ConnectionMode.WIFI)
        private set

    @Volatile
    override var lastMacroStatus: MacroExecutionStatus? = null
        private set

    private var reconnectRunnable: Runnable? = null

    private val incomingCallbacks = object : TransportProtocol.IncomingCallbacks {
        override fun onAuthOk(extensionCount: Int, phoneCount: Int) {
            reconnectAttempt = 0
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.CONNECTED,
                    extensionCount = extensionCount,
                    phoneCount = phoneCount,
                    mode = ConnectionMode.WIFI,
                    peerLabel = currentUrl,
                ),
            )
            appContext?.let { ctx ->
                sendSyncMacros(MacroStorage.loadMacros(ctx))
            }
        }

        override fun onAuthError(message: String) {
            shouldReconnect = false
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.AUTH_ERROR,
                    errorMessage = message,
                    mode = ConnectionMode.WIFI,
                ),
            )
        }

        override fun onPeerStatus(extensionCount: Int, phoneCount: Int) {
            val cur = lastStatus
            if (cur.state == TransportClient.ConnectionState.CONNECTED) {
                updateStatus(cur.copy(extensionCount = extensionCount, phoneCount = phoneCount))
            }
        }

        override fun onGetMacros() {
            appContext?.let { ctx ->
                sendSyncMacros(MacroStorage.loadMacros(ctx))
            }
        }

        override fun onMacroStatusUpdated(status: MacroExecutionStatus) {
            lastMacroStatus = if (status.isRunning) status else null
        }
    }

    override fun addListener(listener: TransportClient.Listener) {
        listeners.add(listener)
    }

    override fun removeListener(listener: TransportClient.Listener) {
        listeners.remove(listener)
    }

    override fun connect(context: Context, target: String, pin: String): Boolean {
        appContext = context.applicationContext
        val cleanUrl = target.trim()
        val cleanPin = pin.trim()

        if (!TransportProtocol.isValidUrl(cleanUrl)) {
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.ERROR,
                    errorMessage = "INVALID_URL",
                    mode = ConnectionMode.WIFI,
                ),
            )
            return false
        }
        if (!TransportProtocol.isValidPin(cleanPin)) {
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.AUTH_ERROR,
                    errorMessage = "INVALID_PIN",
                    mode = ConnectionMode.WIFI,
                ),
            )
            return false
        }

        currentUrl = cleanUrl
        currentPin = cleanPin
        disconnectInternal(keepIntent = true)
        reconnectAttempt = 0
        openSocket()
        return true
    }

    override fun disconnect() {
        disconnectInternal(keepIntent = false)
    }

    private fun disconnectInternal(keepIntent: Boolean) {
        shouldReconnect = keepIntent
        cancelReconnect()
        val existing = synchronized(socketLock) {
            val prev = socket
            socket = null
            prev
        }
        try {
            existing?.close(1000, "Client disconnect")
        } catch (_: Exception) {
            existing?.cancel()
        }
        if (!keepIntent) {
            lastMacroStatus = null
            updateStatus(TransportClient.StatusSnapshot(mode = ConnectionMode.WIFI))
        }
    }

    private fun cancelReconnect() {
        reconnectRunnable?.let { mainHandler.removeCallbacks(it) }
        reconnectRunnable = null
    }

    private fun scheduleReconnect() {
        if (!shouldReconnect || reconnectRunnable != null) return
        val delay = TransportProtocol.nextBackoffMs(reconnectAttempt)
        reconnectAttempt += 1
        val runnable = Runnable {
            reconnectRunnable = null
            if (shouldReconnect) {
                openSocket()
            }
        }
        reconnectRunnable = runnable
        mainHandler.postDelayed(runnable, delay)
    }

    private fun openSocket() {
        if (!shouldReconnect) return
        val url = currentUrl
        val pin = currentPin
        if (!TransportProtocol.isValidUrl(url) || !TransportProtocol.isValidPin(pin)) return

        updateStatus(
            TransportClient.StatusSnapshot(
                state = TransportClient.ConnectionState.CONNECTING,
                mode = ConnectionMode.WIFI,
                peerLabel = url,
            ),
        )

        val request = try {
            Request.Builder().url(url).build()
        } catch (e: Exception) {
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.ERROR,
                    errorMessage = e.message,
                    mode = ConnectionMode.WIFI,
                ),
            )
            scheduleReconnect()
            return
        }

        synchronized(socketLock) {
            socket = httpClient.newWebSocket(request, object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    if (synchronized(socketLock) { socket !== webSocket }) return
                    updateStatus(
                        TransportClient.StatusSnapshot(
                            state = TransportClient.ConnectionState.AUTHENTICATING,
                            mode = ConnectionMode.WIFI,
                            peerLabel = url,
                        ),
                    )
                    webSocket.send(TransportProtocol.buildAuth(pin).toString())
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (synchronized(socketLock) { socket !== webSocket }) return
                    TransportProtocol.dispatchIncoming(text, mainHandler, listeners, incomingCallbacks)
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(code, reason)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    val wasCurrent = synchronized(socketLock) {
                        if (socket !== webSocket) return@synchronized false
                        socket = null
                        true
                    }
                    if (!wasCurrent) return
                    handleClosed(code, reason)
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    val wasCurrent = synchronized(socketLock) {
                        if (socket !== webSocket) return@synchronized false
                        socket = null
                        true
                    }
                    if (!wasCurrent) return
                    if (lastStatus.state == TransportClient.ConnectionState.AUTH_ERROR) return
                    if (shouldReconnect) {
                        updateStatus(
                            TransportClient.StatusSnapshot(
                                state = TransportClient.ConnectionState.ERROR,
                                errorMessage = t.message,
                                mode = ConnectionMode.WIFI,
                            ),
                        )
                        scheduleReconnect()
                    } else {
                        updateStatus(TransportClient.StatusSnapshot(mode = ConnectionMode.WIFI))
                    }
                }
            })
        }
    }

    private fun handleClosed(code: Int, reason: String) {
        if (code == 4003 || code == 4029) {
            shouldReconnect = false
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.AUTH_ERROR,
                    errorMessage = reason.ifBlank { "INVALID_PIN" },
                    mode = ConnectionMode.WIFI,
                ),
            )
            return
        }
        if (shouldReconnect) {
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.ERROR,
                    errorMessage = reason.ifBlank { null },
                    mode = ConnectionMode.WIFI,
                ),
            )
            scheduleReconnect()
        } else {
            updateStatus(TransportClient.StatusSnapshot(mode = ConnectionMode.WIFI))
        }
    }

    private fun updateStatus(snapshot: TransportClient.StatusSnapshot) {
        lastStatus = snapshot
        mainHandler.post { listeners.forEach { it.onStatusChanged(snapshot) } }
    }

    private fun send(payload: JSONObject): Boolean {
        val ws = socket ?: return false
        if (lastStatus.state != TransportClient.ConnectionState.CONNECTED) return false
        return try {
            ws.send(payload.toString())
        } catch (_: Exception) {
            false
        }
    }

    override fun sendCopyPhone(): Boolean = send(TransportProtocol.buildCopyPhone())
    override fun sendOpenDetails(phone: String?): Boolean = send(TransportProtocol.buildOpenDetails(phone))
    override fun sendBackToCall(): Boolean = send(TransportProtocol.buildBackToCall())
    override fun sendMouseMove(dx: Int, dy: Int): Boolean {
        if (dx == 0 && dy == 0) return true
        return send(TransportProtocol.buildMouseMove(dx, dy))
    }
    override fun sendMouseClick(button: String, doubleClick: Boolean): Boolean =
        send(TransportProtocol.buildMouseClick(button, doubleClick))
    override fun sendScroll(dx: Int, dy: Int): Boolean {
        if (dx == 0 && dy == 0) return true
        return send(TransportProtocol.buildScroll(dx, dy))
    }
    override fun sendRunMacro(macro: CustomMacro): Boolean = send(TransportProtocol.buildRunMacro(macro))
    override fun sendStopMacro(): Boolean = send(TransportProtocol.buildStopMacro())
    override fun sendPickCoordinate(stepIndex: Int): String? {
        val reqId = TransportProtocol.newRequestId()
        return if (send(TransportProtocol.buildPickCoordinate(stepIndex, reqId))) reqId else null
    }
    override fun sendCancelPickCoordinate(): Boolean = send(TransportProtocol.buildCancelPickCoordinate())
    override fun sendSyncMacros(macros: List<CustomMacro>): Boolean = send(TransportProtocol.buildSyncMacros(macros))
}
