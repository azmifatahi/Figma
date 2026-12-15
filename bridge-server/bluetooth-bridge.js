'use strict';

const DEFAULT_MAX_LINE_BYTES = 256 * 1024;
const DEFAULT_BAUD_RATE = 115200;
const DEFAULT_SCAN_INTERVAL_MS = 5000;

/**
 * Creates a newline-delimited frame parser for Bluetooth RFCOMM/SPP serial streams.
 * Handles arbitrary TCP/RFCOMM chunk boundaries, CRLF/LF endings, and caps line length
 * to prevent unbounded memory growth from malformed streams.
 */
function createLineFramer(onLine, options = {}) {
  const maxLineBytes = options.maxLineBytes ?? DEFAULT_MAX_LINE_BYTES;
  const onOverflow = options.onOverflow ?? (() => {});
  let buffer = Buffer.alloc(0);
  let discardingUntilNewline = false;

  function push(chunk) {
    if (chunk == null) return;
    const incoming = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk), 'utf8');
    if (incoming.length === 0) return;

    let offset = 0;
    while (offset < incoming.length) {
      const nlIndex = incoming.indexOf(0x0a, offset); // '\n'

      if (discardingUntilNewline) {
        if (nlIndex === -1) {
          return;
        }
        discardingUntilNewline = false;
        offset = nlIndex + 1;
        continue;
      }

      if (nlIndex === -1) {
        const remaining = incoming.subarray(offset);
        if (buffer.length + remaining.length > maxLineBytes) {
          buffer = Buffer.alloc(0);
          discardingUntilNewline = true;
          onOverflow(maxLineBytes);
          return;
        }
        buffer = buffer.length === 0 ? Buffer.from(remaining) : Buffer.concat([buffer, remaining]);
        return;
      }

      const segment = incoming.subarray(offset, nlIndex);
      if (buffer.length + segment.length > maxLineBytes) {
        buffer = Buffer.alloc(0);
        onOverflow(maxLineBytes);
        offset = nlIndex + 1;
        continue;
      }

      const full = buffer.length === 0 ? segment : Buffer.concat([buffer, segment]);
      buffer = Buffer.alloc(0);
      offset = nlIndex + 1;

      const line = full.toString('utf8').replace(/\r$/, '').trim();
      if (line.length > 0) {
        onLine(line);
      }
    }
  }

  function reset() {
    buffer = Buffer.alloc(0);
    discardingUntilNewline = false;
  }

  return { push, reset };
}

/**
 * Cross-platform heuristic to detect Bluetooth Classic SPP/RFCOMM serial ports
 * from SerialPort.list() metadata (Windows, Linux, macOS).
 */
function isLikelyBluetoothPort(portInfo) {
  if (!portInfo || typeof portInfo.path !== 'string') return false;
  const pathStr = portInfo.path.trim();
  const lowerPath = pathStr.toLowerCase();
  const meta = [
    portInfo.friendlyName,
    portInfo.manufacturer,
    portInfo.pnpId,
    portInfo.productId,
    portInfo.vendorId,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();

  // Linux RFCOMM device nodes
  if (/^\/dev\/rfcomm\d+$/.test(lowerPath)) {
    return true;
  }

  // macOS Bluetooth serial devices (prefer cu.* incoming port over tty.*)
  if (lowerPath.startsWith('/dev/cu.') && lowerPath.includes('bluetooth')) {
    return true;
  }

  // Windows & generic Bluetooth SPP identifiers
  if (
    meta.includes('standard serial over bluetooth')
    || meta.includes('bthenum')
    || meta.includes('bluetooth')
  ) {
    return true;
  }

  return false;
}

function loadSerialPortModule(customModule) {
  if (customModule !== undefined) {
    return customModule;
  }
  try {
    return require('serialport');
  } catch {
    return null;
  }
}

/**
 * Creates a resilient Bluetooth Classic SPP (RFCOMM serial) bridge listener
 * that feeds newline-delimited JSON messages into server.js's attachClient pipeline.
 */
function createBluetoothBridge(options) {
  const {
    attachClient,
    enabled = true,
    portPath = '',
    baudRate = DEFAULT_BAUD_RATE,
    scanIntervalMs = DEFAULT_SCAN_INTERVAL_MS,
    maxLineBytes = DEFAULT_MAX_LINE_BYTES,
    serialPortModule,
    logger = console,
  } = options;

  if (typeof attachClient !== 'function') {
    throw new Error('createBluetoothBridge requires an attachClient function.');
  }

  const configuredPort = String(portPath || '').trim();
  const spModule = enabled ? loadSerialPortModule(serialPortModule) : null;
  const SerialPortClass = spModule?.SerialPort ?? null;

  let stopped = true;
  let activePort = null;
  let activePortPath = null;
  let activeSession = null;
  let scanTimer = null;
  let lastLoggedMessage = '';
  let lastError = null;
  let isOpening = false;
  let isListening = false;
  let detectedPorts = [];

  function logOnce(level, message) {
    if (lastLoggedMessage === message) return;
    lastLoggedMessage = message;
    (logger[level] || logger.log || console.log).call(logger, message);
  }

  function clearScanTimer() {
    if (scanTimer) {
      clearTimeout(scanTimer);
      scanTimer = null;
    }
  }

  function scheduleScan() {
    if (stopped || !enabled || !SerialPortClass || activePort || isOpening) return;
    clearScanTimer();
    scanTimer = setTimeout(() => {
      scanTimer = null;
      probeAndOpen().catch((err) => {
        lastError = err?.message || String(err);
        logOnce('warn', `[ZolTool BT] Scan failed: ${lastError}`);
        scheduleScan();
      });
    }, scanIntervalMs);
    scanTimer.unref?.();
  }

  /**
   * Attaches a generic readable/writable stream (SerialPort or Duplex/PassThrough in tests)
   * as a Bluetooth newline-delimited JSON session.
   */
  function attachStream(stream, label = 'stream') {
    let streamClosed = false;
    let clientHandle = null;

    function createSession() {
      const transport = {
        transportType: 'bluetooth',
        remoteAddress: `bt:${label}`,
        disableIdleAuthTimeout: true,
        send(rawJson) {
          if (streamClosed || stream.destroyed || stream.writableEnded) {
            return false;
          }
          try {
            stream.write(`${rawJson}\n`);
            return true;
          } catch {
            return false;
          }
        },
        close(code, _reason) {
          // On server shutdown (1001), close the underlying stream.
          // On auth failure (4002/4003/4029), keep the serial COM port open and
          // immediately cycle back to a fresh unauthenticated session so the user
          // can retry with the correct PIN without restarting the bridge server.
          if (code === 1001) {
            streamClosed = true;
            if (typeof stream.close === 'function') {
              try {
                stream.close();
              } catch {
                stream.destroy?.();
              }
            } else {
              stream.end?.();
            }
            return;
          }
          const prev = clientHandle;
          clientHandle = null;
          prev?.onClose();
          if (!streamClosed) {
            clientHandle = createSession();
          }
        },
      };
      return attachClient(transport);
    }

    clientHandle = createSession();

    const framer = createLineFramer(
      (line) => {
        if (streamClosed || !clientHandle) return;
        clientHandle.onMessage(line);
      },
      {
        maxLineBytes,
        onOverflow(limit) {
          if (!streamClosed && !stream.destroyed && !stream.writableEnded) {
            try {
              stream.write(`${JSON.stringify({
                type: 'ERROR',
                code: 'LINE_TOO_LARGE',
                message: `Bluetooth message exceeded ${limit} bytes.`,
              })}\n`);
            } catch {
              // Ignore write error.
            }
          }
        },
      },
    );

    const onData = (chunk) => framer.push(chunk);
    const onClose = () => {
      if (streamClosed) return;
      streamClosed = true;
      framer.reset();
      const prev = clientHandle;
      clientHandle = null;
      prev?.onClose();
    };
    const onError = (err) => {
      clientHandle?.onError(err);
    };

    stream.on('data', onData);
    stream.on('close', onClose);
    stream.on('end', onClose);
    stream.on('error', onError);

    return {
      detach(closeStream = false) {
        stream.off?.('data', onData);
        stream.off?.('close', onClose);
        stream.off?.('end', onClose);
        stream.off?.('error', onError);
        if (closeStream) {
          streamClosed = true;
        }
        framer.reset();
        const prev = clientHandle;
        clientHandle = null;
        prev?.onClose();
        if (closeStream) {
          if (typeof stream.close === 'function' && stream.isOpen) {
            try {
              stream.close();
            } catch {
              stream.destroy?.();
            }
          } else {
            stream.end?.();
          }
        }
      },
      getMeta() {
        return clientHandle?.getMeta() ?? null;
      },
    };
  }

  function openSerialPort(targetPath) {
    return new Promise((resolve) => {
      if (stopped || activePort || isOpening) {
        resolve(false);
        return;
      }
      isOpening = true;
      let port;
      try {
        port = new SerialPortClass({
          path: targetPath,
          baudRate,
          autoOpen: false,
        });
      } catch (err) {
        isOpening = false;
        lastError = err?.message || String(err);
        logOnce('warn', `[ZolTool BT] Cannot initialize ${targetPath}: ${lastError}`);
        resolve(false);
        return;
      }

      port.open((err) => {
        isOpening = false;
        if (err) {
          lastError = err.message || String(err);
          logOnce(
            'log',
            `[ZolTool BT] Waiting for Bluetooth port ${targetPath} (${lastError}). Retrying every ${Math.round(scanIntervalMs / 1000)}s.`,
          );
          resolve(false);
          return;
        }

        if (stopped) {
          try {
            port.close();
          } catch {
            // Ignore.
          }
          resolve(false);
          return;
        }

        activePort = port;
        activePortPath = targetPath;
        isListening = true;
        lastError = null;
        lastLoggedMessage = '';
        activeSession = attachStream(port, targetPath);

        logger.log?.(`[ZolTool BT] Listening for Bluetooth SPP phone on ${targetPath} (${baudRate} baud)`);

        port.once('close', () => {
          const wasPath = activePortPath;
          if (activePort === port) {
            activePort = null;
            activePortPath = null;
            isListening = false;
            activeSession?.detach(false);
            activeSession = null;
          }
          if (!stopped) {
            logOnce('log', `[ZolTool BT] Port ${wasPath} closed. Waiting to reopen...`);
            scheduleScan();
          }
        });

        port.on('error', (portErr) => {
          lastError = portErr?.message || String(portErr);
          logOnce('warn', `[ZolTool BT] Serial port error on ${targetPath}: ${lastError}`);
        });

        resolve(true);
      });
    });
  }

  async function probeAndOpen() {
    if (stopped || !enabled || !SerialPortClass || activePort || isOpening) {
      return false;
    }

    if (configuredPort) {
      detectedPorts = [configuredPort];
      const opened = await openSerialPort(configuredPort);
      if (!opened) scheduleScan();
      return opened;
    }

    let ports = [];
    try {
      ports = await SerialPortClass.list();
    } catch (err) {
      lastError = err?.message || String(err);
      logOnce('warn', `[ZolTool BT] Could not enumerate serial ports: ${lastError}`);
      scheduleScan();
      return false;
    }

    const candidates = ports.filter(isLikelyBluetoothPort);
    detectedPorts = candidates.map((p) => p.path);

    if (candidates.length === 0) {
      lastError = null;
      logOnce(
        'log',
        '[ZolTool BT] No Bluetooth serial port detected yet (Wi-Fi WebSocket remains active). Pair your phone or set BT_PORT in .env.',
      );
      scheduleScan();
      return false;
    }

    // Prefer incoming COM ports on Windows when multiple Bluetooth ports exist
    candidates.sort((a, b) => {
      const aInc = /incoming/i.test(String(a.friendlyName || a.path)) ? 0 : 1;
      const bInc = /incoming/i.test(String(b.friendlyName || b.path)) ? 0 : 1;
      return aInc - bInc;
    });

    for (const candidate of candidates) {
      const opened = await openSerialPort(candidate.path);
      if (opened) return true;
    }

    scheduleScan();
    return false;
  }

  async function start() {
    stopped = false;
    if (!enabled) {
      return getStatus();
    }
    if (!SerialPortClass) {
      lastError = 'serialport module unavailable';
      logOnce('warn', '[ZolTool BT] Optional serialport module unavailable; Bluetooth mode disabled (Wi-Fi WebSocket still active).');
      return getStatus();
    }
    await probeAndOpen();
    return getStatus();
  }

  async function stop() {
    stopped = true;
    clearScanTimer();
    const session = activeSession;
    const port = activePort;
    activeSession = null;
    activePort = null;
    activePortPath = null;
    isListening = false;

    if (session) {
      session.detach(false);
    }
    if (port && port.isOpen) {
      await new Promise((resolve) => {
        try {
          port.close(() => resolve());
        } catch {
          resolve();
        }
      });
    }
  }

  function getStatus() {
    const meta = activeSession?.getMeta?.() ?? null;
    return {
      enabled: Boolean(enabled),
      available: Boolean(SerialPortClass),
      configuredPort: configuredPort || null,
      listening: isListening,
      port: activePortPath,
      authenticated: Boolean(meta?.authenticated),
      deviceName: meta?.deviceName || null,
      detectedPorts: [...detectedPorts],
      error: lastError,
    };
  }

  return {
    start,
    stop,
    getStatus,
    attachStream,
    probeAndOpen,
  };
}

module.exports = {
  createLineFramer,
  isLikelyBluetoothPort,
  createBluetoothBridge,
};
