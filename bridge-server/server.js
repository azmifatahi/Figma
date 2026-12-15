'use strict';

const http = require('http');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { WebSocketServer, WebSocket } = require('ws');
const { createBluetoothBridge } = require('./bluetooth-bridge');
const pkg = require('./package.json');

const PIN_REGEX = /^\d{4,6}$/;
const VALID_ROLES = new Set(['phone', 'extension']);

function safeEqualPin(input, expected) {
  const a = Buffer.from(String(input), 'utf8');
  const b = Buffer.from(String(expected), 'utf8');
  if (a.length !== b.length) {
    return false;
  }
  return crypto.timingSafeEqual(a, b);
}

function getLocalIPv4Addresses() {
  const interfaces = os.networkInterfaces();
  const addresses = [];
  for (const name of Object.keys(interfaces)) {
    const entries = interfaces[name] || [];
    for (const iface of entries) {
      if (iface.family === 'IPv4' && !iface.internal) {
        addresses.push({ name, address: iface.address });
      }
    }
  }
  return addresses;
}

function sendJson(client, payload) {
  if (!client || typeof client.send !== 'function') {
    return false;
  }
  try {
    return Boolean(client.send(JSON.stringify(payload)));
  } catch {
    return false;
  }
}

function createBridgeServer(options = {}) {
  const host = options.host ?? process.env.HOST ?? '0.0.0.0';
  const port = Number.isInteger(options.port)
    ? options.port
    : Number.parseInt(process.env.PORT ?? '8765', 10);
  const requiredPin = options.requiredPin ?? process.env.REQUIRED_PIN ?? '';
  const heartbeatIntervalMs = options.heartbeatIntervalMs
    ?? Number.parseInt(process.env.HEARTBEAT_INTERVAL_MS ?? '15000', 10);
  const authTimeoutMs = options.authTimeoutMs
    ?? Number.parseInt(process.env.AUTH_TIMEOUT_MS ?? '10000', 10);
  const maxPayloadBytes = options.maxPayloadBytes
    ?? Number.parseInt(process.env.MAX_PAYLOAD_BYTES ?? String(256 * 1024), 10);
  const maxAuthFailuresPerMin = options.maxAuthFailuresPerMin ?? 15;
  const enableBluetooth = options.enableBluetooth
    ?? (String(process.env.BT_ENABLED ?? 'true').toLowerCase() !== 'false');
  const btPort = options.btPort ?? process.env.BT_PORT ?? '';
  const btBaudRate = options.btBaudRate
    ?? Number.parseInt(process.env.BT_BAUD_RATE ?? '115200', 10);
  const btScanIntervalMs = options.btScanIntervalMs
    ?? Number.parseInt(process.env.BT_SCAN_INTERVAL_MS ?? '5000', 10);
  const logger = options.logger ?? console;
  const startedAt = Date.now();

  if (requiredPin && !PIN_REGEX.test(requiredPin)) {
    throw new Error('REQUIRED_PIN must be 4 to 6 numeric digits.');
  }

  /** @type {Map<string, { extensions: Set<any>, phones: Set<any>, lastMacros: Array<any>|null, lastMacroUpdatedAt: number, lastState: Record<string, any> }>} */
  const rooms = new Map();

  /** @type {Map<string, number[]>} */
  const authFailures = new Map();

  function isRateLimited(ip) {
    const now = Date.now();
    const recent = (authFailures.get(ip) || []).filter((ts) => now - ts < 60_000);
    if (recent.length === 0) {
      authFailures.delete(ip);
      return false;
    }
    authFailures.set(ip, recent);
    return recent.length >= maxAuthFailuresPerMin;
  }

  function recordAuthFailure(ip) {
    const now = Date.now();
    const recent = (authFailures.get(ip) || []).filter((ts) => now - ts < 60_000);
    recent.push(now);
    authFailures.set(ip, recent);
  }

  function getOrCreateRoom(pin) {
    let room = rooms.get(pin);
    if (!room) {
      room = {
        extensions: new Set(),
        phones: new Set(),
        lastMacros: null,
        lastMacroUpdatedAt: 0,
        lastState: {},
      };
      rooms.set(pin, room);
    }
    return room;
  }

  function broadcastPeerStatus(pin) {
    const room = rooms.get(pin);
    if (!room) {
      return;
    }
    const payload = {
      type: 'PEER_STATUS',
      phones: room.phones.size,
      extensions: room.extensions.size,
      serverTime: Date.now(),
    };
    for (const client of room.phones) {
      sendJson(client, payload);
    }
    for (const client of room.extensions) {
      sendJson(client, payload);
    }
  }

  function removeClient(client) {
    const meta = client.meta;
    if (!meta || !meta.authenticated || !meta.pin) {
      return;
    }
    const pin = meta.pin;
    const room = rooms.get(pin);
    meta.authenticated = false;
    meta.pin = null;
    if (!room) {
      return;
    }
    if (meta.role === 'phone') {
      room.phones.delete(client);
    } else if (meta.role === 'extension') {
      room.extensions.delete(client);
    }
    logger.log(`[ZolTool] Disconnected ${meta.role} via ${meta.transportType} (${meta.deviceName || 'unknown'}) — room phones=${room.phones.size} extensions=${room.extensions.size}`);
    broadcastPeerStatus(pin);

    if (room.phones.size === 0 && room.extensions.size === 0 && !room.lastMacros) {
      rooms.delete(pin);
    }
  }

  /**
   * Attaches any client transport (WebSocket or Bluetooth SPP stream) to the shared
   * PIN authentication, rate-limiting, room isolation, and relay pipeline.
   */
  function attachClient(transport) {
    const remoteIp = transport.remoteAddress || 'unknown';
    const transportType = transport.transportType || 'websocket';
    const meta = {
      id: transport.id || crypto.randomUUID(),
      authenticated: false,
      role: null,
      pin: null,
      deviceName: '',
      version: '',
      remoteIp,
      transportType,
      connectedAt: Date.now(),
    };

    const client = {
      meta,
      send: (raw) => transport.send(raw),
      close: (code, reason) => transport.close(code, reason),
    };

    let closed = false;
    let authTimer = null;

    if (!transport.disableIdleAuthTimeout) {
      authTimer = setTimeout(() => {
        if (!closed && !meta.authenticated) {
          sendJson(client, {
            type: 'AUTH_ERROR',
            code: 'AUTH_TIMEOUT',
            message: 'Authentication handshake timed out.',
          });
          client.close(4001, 'Authentication timeout');
        }
      }, authTimeoutMs);
      authTimer.unref?.();
    }

    function clearAuthTimer() {
      if (authTimer) {
        clearTimeout(authTimer);
        authTimer = null;
      }
    }

    function handleAuth(msg) {
      // Allow re-AUTH on a persistent serial stream (e.g. Bluetooth reconnect on same COM port)
      if (meta.authenticated) {
        removeClient(client);
      }

      if (isRateLimited(remoteIp)) {
        sendJson(client, {
          type: 'AUTH_ERROR',
          code: 'RATE_LIMITED',
          message: 'Too many failed PIN attempts. Wait a minute and retry.',
        });
        client.close(4029, 'Rate limited');
        return;
      }

      const role = String(msg.role || '').trim().toLowerCase();
      const pin = String(msg.pin || '').trim();

      if (!VALID_ROLES.has(role)) {
        recordAuthFailure(remoteIp);
        sendJson(client, {
          type: 'AUTH_ERROR',
          code: 'INVALID_ROLE',
          message: 'Role must be "phone" or "extension".',
        });
        client.close(4003, 'Invalid role');
        return;
      }

      if (!PIN_REGEX.test(pin)) {
        recordAuthFailure(remoteIp);
        sendJson(client, {
          type: 'AUTH_ERROR',
          code: 'INVALID_PIN',
          message: 'PIN must be 4 to 6 numeric digits.',
        });
        client.close(4003, 'Invalid PIN');
        return;
      }

      if (requiredPin && !safeEqualPin(pin, requiredPin)) {
        recordAuthFailure(remoteIp);
        sendJson(client, {
          type: 'AUTH_ERROR',
          code: 'INVALID_PIN',
          message: 'Incorrect pairing PIN.',
        });
        client.close(4003, 'Incorrect PIN');
        return;
      }

      clearAuthTimer();
      meta.authenticated = true;
      meta.role = role;
      meta.pin = pin;
      meta.deviceName = typeof msg.deviceName === 'string' ? msg.deviceName.slice(0, 64) : '';
      meta.version = typeof msg.version === 'string' ? msg.version.slice(0, 24) : '';

      const room = getOrCreateRoom(pin);
      if (role === 'phone') {
        room.phones.add(client);
      } else {
        room.extensions.add(client);
      }

      logger.log(`[ZolTool] Authenticated ${role} via ${transportType} (${meta.deviceName || 'unknown'}) — room phones=${room.phones.size} extensions=${room.extensions.size}`);

      sendJson(client, {
        type: 'AUTH_OK',
        clientId: meta.id,
        role,
        transport: transportType,
        peers: {
          phones: room.phones.size,
          extensions: room.extensions.size,
        },
        serverTime: Date.now(),
      });

      broadcastPeerStatus(pin);

      if (role === 'extension' && Array.isArray(room.lastMacros)) {
        sendJson(client, {
          type: 'SYNC_MACROS',
          macros: room.lastMacros,
          updatedAt: room.lastMacroUpdatedAt,
        });
      } else if (role === 'phone' && room.lastState.lastMacroStatus) {
        sendJson(client, room.lastState.lastMacroStatus);
      }
    }

    function onMessage(rawText) {
      if (closed) return;
      const text = typeof rawText === 'string' ? rawText.trim() : String(rawText ?? '').trim();
      if (!text) return;

      let msg;
      try {
        msg = JSON.parse(text);
      } catch {
        sendJson(client, { type: 'ERROR', code: 'INVALID_JSON', message: 'Malformed JSON payload.' });
        return;
      }

      if (!msg || typeof msg !== 'object' || Array.isArray(msg) || typeof msg.type !== 'string') {
        sendJson(client, { type: 'ERROR', code: 'INVALID_MESSAGE', message: 'Message must be an object with a string type.' });
        return;
      }

      if (msg.type === 'PING') {
        sendJson(client, { type: 'PONG', ts: msg.ts ?? Date.now(), serverTime: Date.now() });
        return;
      }

      if (msg.type === 'AUTH') {
        handleAuth(msg);
        return;
      }

      if (!meta.authenticated) {
        sendJson(client, {
          type: 'AUTH_ERROR',
          code: 'AUTH_REQUIRED',
          message: 'Send AUTH with role and 4–6 digit PIN first.',
        });
        client.close(4002, 'Authentication required');
        return;
      }

      const { role, pin } = meta;
      const room = rooms.get(pin);
      if (!room) {
        return;
      }

      if (msg.type === 'SYNC_MACROS') {
        if (!Array.isArray(msg.macros)) {
          sendJson(client, { type: 'ERROR', code: 'INVALID_MACROS', message: 'macros must be an array.' });
          return;
        }
        room.lastMacros = msg.macros;
        room.lastMacroUpdatedAt = Number(msg.updatedAt) || Date.now();
        const outbound = {
          type: 'SYNC_MACROS',
          macros: room.lastMacros,
          updatedAt: room.lastMacroUpdatedAt,
          fromRole: role,
        };
        for (const ext of room.extensions) {
          if (ext !== client) sendJson(ext, outbound);
        }
        for (const phone of room.phones) {
          if (phone !== client) sendJson(phone, outbound);
        }
        return;
      }

      if (msg.type === 'GET_MACROS') {
        if (Array.isArray(room.lastMacros)) {
          sendJson(client, {
            type: 'SYNC_MACROS',
            macros: room.lastMacros,
            updatedAt: room.lastMacroUpdatedAt,
          });
        } else {
          for (const phone of room.phones) {
            sendJson(phone, { type: 'GET_MACROS' });
          }
        }
        return;
      }

      if (role === 'phone') {
        if (room.extensions.size === 0) {
          if (msg.type !== 'MOUSE_MOVE') {
            sendJson(client, {
              type: 'ERROR',
              code: 'NO_EXTENSION',
              message: 'No Chrome extension is connected with this PIN.',
              command: msg.type,
              requestId: msg.requestId ?? null,
            });
          }
          return;
        }
        const relayed = { ...msg, _from: 'phone', _transport: transportType, _ts: Date.now() };
        for (const ext of room.extensions) {
          sendJson(ext, relayed);
        }
      } else if (role === 'extension') {
        if (msg.type === 'MACRO_STATUS') {
          room.lastState.lastMacroStatus = msg.status === 'running' ? msg : null;
        } else if (msg.type === 'MACRO_DONE') {
          room.lastState.lastMacroStatus = null;
        } else if (msg.type === 'PHONE_COPIED' || msg.type === 'COPY_SUCCESS') {
          room.lastState.lastCopiedPhone = msg.phone || '';
        }
        const relayed = { ...msg, _from: 'extension', _ts: Date.now() };
        for (const phone of room.phones) {
          sendJson(phone, relayed);
        }
      }
    }

    function onClose() {
      if (closed) return;
      closed = true;
      clearAuthTimer();
      removeClient(client);
    }

    function onError(err) {
      logger.warn?.(`[ZolTool] Transport error (${transportType}): ${err?.message || err}`);
    }

    function getMeta() {
      return { ...meta };
    }

    return { onMessage, onClose, onError, getMeta };
  }

  const bluetoothBridge = createBluetoothBridge({
    attachClient,
    enabled: enableBluetooth,
    portPath: btPort,
    baudRate: btBaudRate,
    scanIntervalMs: btScanIntervalMs,
    maxLineBytes: maxPayloadBytes,
    serialPortModule: options.serialPortModule,
    logger,
  });

  function getStats() {
    let phones = 0;
    let wifiPhones = 0;
    let bluetoothPhones = 0;
    let extensions = 0;
    let activeRooms = 0;
    for (const room of rooms.values()) {
      for (const phone of room.phones) {
        phones += 1;
        if (phone.meta.transportType === 'bluetooth') {
          bluetoothPhones += 1;
        } else {
          wifiPhones += 1;
        }
      }
      extensions += room.extensions.size;
      if (room.phones.size > 0 || room.extensions.size > 0) {
        activeRooms += 1;
      }
    }
    return {
      status: 'ok',
      service: 'zoltool-bridge-server',
      version: pkg.version,
      uptimeSeconds: Math.floor((Date.now() - startedAt) / 1000),
      activeRooms,
      phones,
      wifiPhones,
      bluetoothPhones,
      extensions,
      pinLocked: Boolean(requiredPin),
      bluetooth: bluetoothBridge.getStatus(),
    };
  }

  function escapeHtml(value) {
    return String(value)
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;');
  }

  function renderStatusPage(reqHost) {
    const stats = getStats();
    const listenPort = httpServer.address()?.port ?? port;
    const addrs = getLocalIPv4Addresses();
    const urls = addrs.length > 0
      ? addrs.map((a) => `<li><code>ws://${escapeHtml(a.address)}:${listenPort}</code> <span class="muted">(${escapeHtml(a.name)})</span></li>`).join('')
      : `<li><code>ws://${escapeHtml(reqHost || `127.0.0.1:${listenPort}`)}</code></li>`;

    const bt = stats.bluetooth;
    const btSummary = !bt.enabled
      ? 'Disabled (<code>BT_ENABLED=false</code>)'
      : !bt.available
        ? 'Unavailable (<code>serialport</code> not loaded)'
        : bt.listening
          ? `Listening on <code>${escapeHtml(bt.port)}</code>${bt.authenticated ? ` — paired with <strong>${escapeHtml(bt.deviceName || 'Phone')}</strong>` : ''}`
          : bt.configuredPort
            ? `Waiting for <code>${escapeHtml(bt.configuredPort)}</code>`
            : 'Scanning — pair phone or set <code>BT_PORT</code> in <code>.env</code>';

    return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>ZolTool Bridge Server</title>
  <style>
    :root { color-scheme: light dark; font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; }
    body { margin: 0; padding: 32px 16px; background: #0f172a; color: #f8fafc; display: flex; justify-content: center; }
    .card { max-width: 580px; width: 100%; background: #1e293b; border: 1px solid #334155; border-radius: 16px; padding: 24px; }
    h1 { margin: 0 0 8px; font-size: 22px; display: flex; align-items: center; gap: 10px; }
    .dot { width: 10px; height: 10px; border-radius: 50%; background: #22c55e; display: inline-block; }
    p, li { color: #cbd5e1; line-height: 1.5; font-size: 14px; }
    .grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 20px 0; }
    .stat { background: #0f172a; border: 1px solid #334155; border-radius: 12px; padding: 10px; text-align: center; }
    .stat strong { display: block; font-size: 20px; color: #38bdf8; }
    .stat span { font-size: 11px; color: #94a3b8; }
    ul { padding-left: 18px; margin: 8px 0 0; }
    code { background: #0f172a; color: #a5f3fc; padding: 2px 7px; border-radius: 6px; font-size: 12.5px; }
    .bt-box { background: #0f172a; border: 1px solid #334155; border-radius: 12px; padding: 12px 14px; margin-top: 14px; font-size: 13px; }
    .muted { color: #94a3b8; font-size: 12px; }
    .ar { direction: rtl; text-align: right; margin-top: 18px; padding-top: 14px; border-top: 1px solid #334155; }
  </style>
</head>
<body>
  <main class="card">
    <h1><span class="dot"></span> ZolTool Bridge Server <span class="muted">v${escapeHtml(stats.version)}</span></h1>
    <p>Dual-mode relay is running (<strong>Wi-Fi WebSocket</strong> + <strong>Bluetooth Classic SPP</strong>). Pair your Android app and Chrome extension using the same 4–6 digit PIN.</p>
    <div class="grid">
      <div class="stat"><strong>${stats.activeRooms}</strong><span>Rooms</span></div>
      <div class="stat"><strong>${stats.extensions}</strong><span>Extensions</span></div>
      <div class="stat"><strong>${stats.wifiPhones}</strong><span>Wi-Fi Phones</span></div>
      <div class="stat"><strong>${stats.bluetoothPhones}</strong><span>BT Phones</span></div>
    </div>
    <p><strong>LAN WebSocket URLs:</strong></p>
    <ul>${urls}</ul>
    <div class="bt-box"><strong>Bluetooth SPP:</strong> ${btSummary}</div>
    <p class="muted" style="margin-top:12px">Chrome extension (same laptop): <code>ws://127.0.0.1:${listenPort}</code> • Health JSON: <code>/health</code></p>
    <p class="ar">خادم جسر <strong>ZolTool</strong> يعمل الآن عبر <strong>Wi-Fi WebSocket</strong> و<strong>البلوتوث (SPP)</strong>. استخدم نفس رمز الاقتران (٤–٦ أرقام) في تطبيق الأندرويد وإضافة كروم.</p>
  </main>
</body>
</html>`;
  }

  const httpServer = http.createServer((req, res) => {
    const urlPath = (req.url || '/').split('?')[0];
    if (req.method === 'GET' && urlPath === '/health') {
      const listenPort = httpServer.address()?.port ?? port;
      const body = JSON.stringify({
        ...getStats(),
        port: listenPort,
        addresses: getLocalIPv4Addresses().map((a) => `ws://${a.address}:${listenPort}`),
      });
      res.writeHead(200, {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(body);
      return;
    }

    if (req.method === 'GET' && urlPath === '/') {
      const html = renderStatusPage(req.headers.host);
      res.writeHead(200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(html);
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
  });

  const wss = new WebSocketServer({
    server: httpServer,
    maxPayload: maxPayloadBytes,
  });

  wss.on('connection', (ws, req) => {
    ws.isAlive = true;
    const handle = attachClient({
      transportType: 'websocket',
      remoteAddress: req.socket?.remoteAddress || 'unknown',
      send(raw) {
        if (ws.readyState !== WebSocket.OPEN) return false;
        try {
          ws.send(raw);
          return true;
        } catch {
          return false;
        }
      },
      close(code, reason) {
        try {
          ws.close(code, reason);
        } catch {
          ws.terminate();
        }
      },
    });

    ws.on('pong', () => {
      ws.isAlive = true;
    });

    ws.on('message', (rawData, isBinary) => {
      ws.isAlive = true;
      if (isBinary) {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'ERROR', code: 'BINARY_UNSUPPORTED', message: 'Binary frames are not supported.' }));
        }
        return;
      }
      handle.onMessage(rawData.toString('utf8'));
    });

    ws.on('close', () => handle.onClose());
    ws.on('error', (err) => handle.onError(err));
  });

  const heartbeatTimer = setInterval(() => {
    for (const ws of wss.clients) {
      if (ws.isAlive === false) {
        ws.terminate();
        continue;
      }
      ws.isAlive = false;
      try {
        ws.ping();
      } catch {
        ws.terminate();
      }
    }
  }, heartbeatIntervalMs);

  heartbeatTimer.unref?.();

  async function start() {
    const addr = await new Promise((resolve, reject) => {
      httpServer.once('error', reject);
      httpServer.listen(port, host, () => {
        httpServer.removeListener('error', reject);
        resolve(httpServer.address());
      });
    });
    if (enableBluetooth) {
      await bluetoothBridge.start();
    }
    return addr;
  }

  async function stop() {
    clearInterval(heartbeatTimer);
    await bluetoothBridge.stop();
    await new Promise((resolve) => {
      for (const ws of wss.clients) {
        try {
          ws.close(1001, 'Server shutting down');
        } catch {
          ws.terminate();
        }
      }
      wss.close(() => {
        httpServer.close(() => resolve());
      });
    });
  }

  return { httpServer, wss, bluetoothBridge, attachClient, start, stop, getStats };
}

function loadEnvFile() {
  try {
    const dotenv = require('dotenv');
    dotenv.config({ path: path.join(__dirname, '.env'), quiet: true });
  } catch {
    // dotenv is optional when running with plain environment variables.
  }
}

if (require.main === module) {
  loadEnvFile();
  const server = createBridgeServer();
  server.start().then((addr) => {
    const listenPort = typeof addr === 'object' && addr ? addr.port : 8765;
    const lan = getLocalIPv4Addresses();
    const bt = server.bluetoothBridge.getStatus();
    console.log('');
    console.log('======================================================');
    console.log(`  ZolTool Bridge Server v${pkg.version} is running`);
    console.log('======================================================');
    console.log(`  Extension (this laptop):  ws://127.0.0.1:${listenPort}`);
    if (lan.length > 0) {
      for (const item of lan) {
        console.log(`  Phone Wi-Fi (${item.name}):    ws://${item.address}:${listenPort}`);
      }
    } else {
      console.log(`  Phone Wi-Fi (LAN):        ws://<YOUR_LAPTOP_IP>:${listenPort}`);
    }
    if (!bt.enabled) {
      console.log('  Phone Bluetooth (SPP):    disabled (BT_ENABLED=false)');
    } else if (bt.listening) {
      console.log(`  Phone Bluetooth (SPP):    listening on ${bt.port}`);
    } else if (bt.configuredPort) {
      console.log(`  Phone Bluetooth (SPP):    waiting for ${bt.configuredPort}`);
    } else if (!bt.available) {
      console.log('  Phone Bluetooth (SPP):    serialport unavailable');
    } else {
      console.log('  Phone Bluetooth (SPP):    auto-scanning (or set BT_PORT in .env)');
    }
    console.log(`  Status page:              http://127.0.0.1:${listenPort}/`);
    console.log(`  Health check:             http://127.0.0.1:${listenPort}/health`);
    if (process.env.REQUIRED_PIN) {
      console.log('  Security:                 Global REQUIRED_PIN enforced');
    } else {
      console.log('  Security:                 Dynamic 4–6 digit PIN room pairing');
    }
    console.log('------------------------------------------------------');
    console.log('  خادم ZolTool يعمل الآن (Wi-Fi WebSocket + بلوتوث SPP).');
    console.log('  استخدم نفس رمز PIN (4-6 أرقام) في الهاتف وإضافة كروم.');
    console.log('======================================================');
    console.log('');
  }).catch((err) => {
    console.error('[ZolTool] Failed to start bridge server:', err.message);
    process.exit(1);
  });

  const shutdown = () => {
    console.log('\n[ZolTool] Shutting down bridge server...');
    server.stop().then(() => process.exit(0));
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

module.exports = { createBridgeServer, safeEqualPin, getLocalIPv4Addresses };
