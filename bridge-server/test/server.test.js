'use strict';

const { describe, it, before, after } = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { PassThrough } = require('node:stream');
const { WebSocket } = require('ws');
const { createBridgeServer } = require('../server');
const { createLineFramer, isLikelyBluetoothPort, createBluetoothBridge } = require('../bluetooth-bridge');

const silentLogger = { log() {}, warn() {}, error() {} };

function connectClient(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    const queue = [];
    const waiters = [];

    ws.on('message', (data) => {
      const parsed = JSON.parse(data.toString('utf8'));
      if (waiters.length > 0) {
        const next = waiters.shift();
        next.resolve(parsed);
      } else {
        queue.push(parsed);
      }
    });

    ws.nextMessage = (timeoutMs = 2000) => new Promise((res, rej) => {
      if (queue.length > 0) {
        res(queue.shift());
        return;
      }
      const timer = setTimeout(() => {
        const idx = waiters.findIndex((w) => w.resolve === wrappedResolve);
        if (idx >= 0) waiters.splice(idx, 1);
        rej(new Error('Timed out waiting for WebSocket message'));
      }, timeoutMs);
      const wrappedResolve = (val) => {
        clearTimeout(timer);
        res(val);
      };
      waiters.push({ resolve: wrappedResolve });
    });

    ws.sendJson = (obj) => ws.send(JSON.stringify(obj));

    ws.once('open', () => resolve(ws));
    ws.once('error', reject);
  });
}

function createFakeBluetoothStream() {
  const toServer = new PassThrough();
  const fromServer = new PassThrough();
  const stream = {
    destroyed: false,
    writableEnded: false,
    isOpen: true,
    on: (...args) => toServer.on(...args),
    off: (...args) => toServer.off(...args),
    write: (chunk) => fromServer.write(chunk),
    end: () => {
      stream.writableEnded = true;
      fromServer.end();
      toServer.end();
    },
    close: () => {
      stream.isOpen = false;
      stream.end();
    },
    destroy: () => {
      stream.destroyed = true;
      toServer.destroy();
      fromServer.destroy();
    },
  };

  const queue = [];
  const waiters = [];
  const framer = createLineFramer((line) => {
    const parsed = JSON.parse(line);
    if (waiters.length > 0) {
      waiters.shift().resolve(parsed);
    } else {
      queue.push(parsed);
    }
  });
  fromServer.on('data', (chunk) => framer.push(chunk));

  return {
    stream,
    sendRaw: (str) => toServer.write(str),
    sendJson: (obj) => toServer.write(`${JSON.stringify(obj)}\n`),
    nextMessage: (timeoutMs = 2000) => new Promise((res, rej) => {
      if (queue.length > 0) {
        res(queue.shift());
        return;
      }
      const timer = setTimeout(() => {
        const idx = waiters.findIndex((w) => w.resolve === wrapped);
        if (idx >= 0) waiters.splice(idx, 1);
        rej(new Error('Timed out waiting for Bluetooth message'));
      }, timeoutMs);
      const wrapped = (val) => {
        clearTimeout(timer);
        res(val);
      };
      waiters.push({ resolve: wrapped });
    }),
  };
}

function waitForClose(ws) {
  return new Promise((resolve) => {
    if (ws.readyState === WebSocket.CLOSED) {
      resolve();
      return;
    }
    ws.once('close', (code) => resolve(code));
  });
}

function httpGet(url) {
  return new Promise((resolve, reject) => {
    http.get(url, (res) => {
      let body = '';
      res.on('data', (chunk) => { body += chunk; });
      res.on('end', () => resolve({ status: res.statusCode, body, headers: res.headers }));
    }).on('error', reject);
  });
}

describe('ZolTool Bridge Server (WebSocket)', () => {
  let server;
  let wsUrl;
  let httpUrl;

  before(async () => {
    server = createBridgeServer({
      host: '127.0.0.1',
      port: 0,
      enableBluetooth: false,
      logger: silentLogger,
      authTimeoutMs: 500,
    });
    const addr = await server.start();
    wsUrl = `ws://127.0.0.1:${addr.port}`;
    httpUrl = `http://127.0.0.1:${addr.port}`;
  });

  after(async () => {
    await server.stop();
  });

  it('serves /health and / status endpoints including bluetooth status', async () => {
    const health = await httpGet(`${httpUrl}/health`);
    assert.equal(health.status, 200);
    const json = JSON.parse(health.body);
    assert.equal(json.status, 'ok');
    assert.equal(json.service, 'zoltool-bridge-server');
    assert.equal(json.bluetooth.enabled, false);

    const home = await httpGet(`${httpUrl}/`);
    assert.equal(home.status, 200);
    assert.match(home.body, /ZolTool Bridge Server/);
    assert.match(home.body, /Bluetooth/);
  });

  it('rejects unauthenticated commands and invalid PINs', async () => {
    const ws1 = await connectClient(wsUrl);
    ws1.sendJson({ type: 'COPY_PHONE' });
    const err1 = await ws1.nextMessage();
    assert.equal(err1.type, 'AUTH_ERROR');
    assert.equal(err1.code, 'AUTH_REQUIRED');
    assert.equal(await waitForClose(ws1), 4002);

    const ws2 = await connectClient(wsUrl);
    ws2.sendJson({ type: 'AUTH', role: 'phone', pin: '12' });
    const err2 = await ws2.nextMessage();
    assert.equal(err2.type, 'AUTH_ERROR');
    assert.equal(err2.code, 'INVALID_PIN');
    assert.equal(await waitForClose(ws2), 4003);
  });

  it('pairs phone and extension with matching PIN and isolates different PINs', async () => {
    const ext = await connectClient(wsUrl);
    ext.sendJson({ type: 'AUTH', role: 'extension', pin: '482910' });
    const extAuth = await ext.nextMessage();
    assert.equal(extAuth.type, 'AUTH_OK');
    assert.deepEqual(extAuth.peers, { phones: 0, extensions: 1 });
    await ext.nextMessage(); // PEER_STATUS

    const phone = await connectClient(wsUrl);
    phone.sendJson({ type: 'AUTH', role: 'phone', pin: '482910' });
    const phoneAuth = await phone.nextMessage();
    assert.equal(phoneAuth.type, 'AUTH_OK');
    assert.deepEqual(phoneAuth.peers, { phones: 1, extensions: 1 });
    await phone.nextMessage(); // PEER_STATUS
    const extPeer = await ext.nextMessage();
    assert.equal(extPeer.type, 'PEER_STATUS');
    assert.equal(extPeer.phones, 1);

    // Separate room must not receive commands
    const otherPhone = await connectClient(wsUrl);
    otherPhone.sendJson({ type: 'AUTH', role: 'phone', pin: '9999' });
    await otherPhone.nextMessage(); // AUTH_OK
    await otherPhone.nextMessage(); // PEER_STATUS
    otherPhone.sendJson({ type: 'COPY_PHONE', requestId: 'r-other' });
    const noExt = await otherPhone.nextMessage();
    assert.equal(noExt.type, 'ERROR');
    assert.equal(noExt.code, 'NO_EXTENSION');

    // Relay command phone -> extension
    phone.sendJson({ type: 'COPY_PHONE', requestId: 'r1' });
    const relayed = await ext.nextMessage();
    assert.equal(relayed.type, 'COPY_PHONE');
    assert.equal(relayed.requestId, 'r1');

    // Relay response extension -> phone
    ext.sendJson({ type: 'PHONE_COPIED', phone: '0912345678', requestId: 'r1' });
    const reply = await phone.nextMessage();
    assert.equal(reply.type, 'PHONE_COPIED');
    assert.equal(reply.phone, '0912345678');

    // Sync macros and verify cached delivery on reconnect
    const macros = [{ id: 'm1', name: 'Save & Close', steps: [{ type: 'CLICK', x: 120, y: 240, delayMs: 500 }] }];
    phone.sendJson({ type: 'SYNC_MACROS', macros, updatedAt: 1700000000000 });
    const synced = await ext.nextMessage();
    assert.equal(synced.type, 'SYNC_MACROS');
    assert.deepEqual(synced.macros, macros);

    ext.close();
    await waitForClose(ext);
    await phone.nextMessage(); // PEER_STATUS phones=1 extensions=0

    const extReconnected = await connectClient(wsUrl);
    extReconnected.sendJson({ type: 'AUTH', role: 'extension', pin: '482910' });
    await extReconnected.nextMessage(); // AUTH_OK
    await extReconnected.nextMessage(); // PEER_STATUS
    const cachedSync = await extReconnected.nextMessage();
    assert.equal(cachedSync.type, 'SYNC_MACROS');
    assert.deepEqual(cachedSync.macros, macros);

    phone.close();
    otherPhone.close();
    extReconnected.close();
    await Promise.all([waitForClose(phone), waitForClose(otherPhone), waitForClose(extReconnected)]);
  });
});

describe('Bluetooth SPP Bridge & Framing', () => {
  it('parses fragmented, batched, CRLF, and oversized newline-delimited frames', () => {
    const lines = [];
    const overflows = [];
    const framer = createLineFramer((line) => lines.push(line), {
      maxLineBytes: 32,
      onOverflow: (limit) => overflows.push(limit),
    });

    framer.push('{"type":"PI');
    assert.equal(lines.length, 0);
    framer.push('NG"}\n\r\n{"a":1}\r\n{"a":2}\n');
    assert.deepEqual(lines, ['{"type":"PING"}', '{"a":1}', '{"a":2}']);

    // Oversized line is discarded without breaking subsequent valid line
    framer.push('x'.repeat(40));
    framer.push('more-junk\n{"ok":true}\n');
    assert.equal(overflows.length, 1);
    assert.deepEqual(lines, ['{"type":"PING"}', '{"a":1}', '{"a":2}', '{"ok":true}']);
  });

  it('detects likely Bluetooth serial ports across Windows, Linux, and macOS', () => {
    assert.equal(isLikelyBluetoothPort({ path: 'COM5', friendlyName: 'Standard Serial over Bluetooth link (COM5)' }), true);
    assert.equal(isLikelyBluetoothPort({ path: 'COM8', pnpId: 'BTHENUM\\{00001101-0000-1000-8000-00805F9B34FB}' }), true);
    assert.equal(isLikelyBluetoothPort({ path: '/dev/rfcomm0' }), true);
    assert.equal(isLikelyBluetoothPort({ path: '/dev/cu.Bluetooth-Incoming-Port' }), true);
    assert.equal(isLikelyBluetoothPort({ path: '/dev/tty.Bluetooth-Incoming-Port' }), false);
    assert.equal(isLikelyBluetoothPort({ path: '/dev/ttyUSB0', manufacturer: 'FTDI' }), false);
    assert.equal(isLikelyBluetoothPort({ path: 'COM1', friendlyName: 'Communications Port (COM1)' }), false);
  });

  it('degrades gracefully when serialport module is missing', async () => {
    const bt = createBluetoothBridge({
      attachClient: () => ({ onMessage() {}, onClose() {}, onError() {}, getMeta: () => ({}) }),
      serialPortModule: null,
      logger: silentLogger,
    });
    const status = await bt.start();
    assert.equal(status.enabled, true);
    assert.equal(status.available, false);
    assert.equal(status.listening, false);
    await bt.stop();
  });

  it('authenticates Bluetooth phone over PIN and relays commands/acks to WebSocket extension', async () => {
    const server = createBridgeServer({
      host: '127.0.0.1',
      port: 0,
      enableBluetooth: false,
      requiredPin: '5511',
      logger: silentLogger,
    });
    const addr = await server.start();
    const wsUrl = `ws://127.0.0.1:${addr.port}`;

    const ext = await connectClient(wsUrl);
    ext.sendJson({ type: 'AUTH', role: 'extension', pin: '5511' });
    await ext.nextMessage(); // AUTH_OK
    await ext.nextMessage(); // PEER_STATUS

    const fakeBt = createFakeBluetoothStream();
    const session = server.bluetoothBridge.attachStream(fakeBt.stream, 'COM5');

    // Wrong PIN returns AUTH_ERROR but keeps serial port alive for retry
    fakeBt.sendJson({ type: 'AUTH', role: 'phone', pin: '0000', deviceName: 'Pixel' });
    const badAuth = await fakeBt.nextMessage();
    assert.equal(badAuth.type, 'AUTH_ERROR');
    assert.equal(badAuth.code, 'INVALID_PIN');
    assert.equal(fakeBt.stream.isOpen, true);

    // Unauthenticated command rejected
    fakeBt.sendJson({ type: 'COPY_PHONE' });
    const unauth = await fakeBt.nextMessage();
    assert.equal(unauth.type, 'AUTH_ERROR');
    assert.equal(unauth.code, 'AUTH_REQUIRED');

    // Valid PIN in fragmented chunks
    const authStr = JSON.stringify({ type: 'AUTH', role: 'phone', pin: '5511', deviceName: 'Galaxy S24' });
    fakeBt.sendRaw(authStr.slice(0, 15));
    fakeBt.sendRaw(`${authStr.slice(15)}\n`);
    const okAuth = await fakeBt.nextMessage();
    assert.equal(okAuth.type, 'AUTH_OK');
    assert.equal(okAuth.transport, 'bluetooth');
    assert.deepEqual(okAuth.peers, { phones: 1, extensions: 1 });
    await fakeBt.nextMessage(); // PEER_STATUS
    const extPeer = await ext.nextMessage();
    assert.equal(extPeer.phones, 1);

    const stats = server.getStats();
    assert.equal(stats.bluetoothPhones, 1);
    assert.equal(stats.wifiPhones, 0);

    // Relay command BT phone -> WS extension
    fakeBt.sendJson({ type: 'COPY_PHONE', requestId: 'bt-1' });
    const relayed = await ext.nextMessage();
    assert.equal(relayed.type, 'COPY_PHONE');
    assert.equal(relayed._transport, 'bluetooth');
    assert.equal(relayed.requestId, 'bt-1');

    // Relay responses/acks WS extension -> BT phone
    ext.sendJson({ type: 'COPY_SUCCESS', phone: '0912345678', requestId: 'bt-1' });
    assert.equal((await fakeBt.nextMessage()).type, 'COPY_SUCCESS');

    ext.sendJson({ type: 'COORDINATE_PICKED', x: 320, y: 180, stepIndex: 0 });
    const picked = await fakeBt.nextMessage();
    assert.equal(picked.type, 'COORDINATE_PICKED');
    assert.equal(picked.x, 320);

    ext.sendJson({ type: 'MACRO_DONE', macroId: 'm1' });
    assert.equal((await fakeBt.nextMessage()).type, 'MACRO_DONE');

    session.detach(true);
    ext.close();
    await waitForClose(ext);
    await server.stop();
  });
});
