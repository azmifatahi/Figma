'use strict';

const DEFAULT_UPDATE_URL = 'https://raw.githubusercontent.com/azmifatahi/Figma/main/updates/version.json';
const ALARM_KEEPALIVE = 'zoltool-keepalive';
const ALARM_UPDATE_CHECK = 'zoltool-update-check';
const PIN_REGEX = /^\d{4,6}$/;
const PING_INTERVAL_MS = 15_000;
const PONG_TIMEOUT_MS = 35_000;

function generateRandomPin() {
  const bytes = new Uint32Array(1);
  crypto.getRandomValues(bytes);
  return String(1000 + (bytes[0] % 9000));
}

function detectDefaultLanguage() {
  try {
    const uiLang = chrome.i18n?.getUILanguage?.() || 'en';
    return uiLang.toLowerCase().startsWith('ar') ? 'ar' : 'en';
  } catch {
    return 'en';
  }
}

const DEFAULT_SETTINGS = {
  bridgeUrl: 'ws://127.0.0.1:8765',
  pin: '',
  callTabKeyword: '',
  detailsTabKeyword: '',
  phoneSelector: '',
  searchSelector: '',
  countryCode: '249',
  autoSubmitSearch: true,
  language: detectDefaultLanguage(),
  theme: 'system',
  autoConnect: true,
  updateUrl: DEFAULT_UPDATE_URL,
};

let settings = { ...DEFAULT_SETTINGS };
let ws = null;
let shouldReconnect = false;
let reconnectAttempt = 0;
let reconnectTimer = null;
let pingTimer = null;
let lastPongAt = 0;
let initialized = false;
let initPromise = null;

const runtimeState = {
  connectionState: 'disconnected', // disconnected | connecting | authenticating | connected | auth_error | error
  lastError: null,
  peers: { phones: 0, extensions: 0 },
  lastCopiedPhone: '',
  lastCallTabId: null,
  lastPickedCoordinate: null,
  syncedMacros: [],
  activeMacro: null,
  pickerActive: false,
  pickerRequest: null,
  updateInfo: null,
};

/** @type {{ token: number, aborted: boolean, cancelSleep: (() => void) | null } | null} */
let activeMacroRun = null;
let macroRunCounter = 0;

function getManifestVersion() {
  return chrome.runtime.getManifest()?.version || '1.0.0';
}

function compareVersions(remote, local) {
  const parse = (v) => String(v || '0').replace(/^v/i, '').split('-')[0].split('.').map((n) => Number.parseInt(n, 10) || 0);
  const a = parse(remote);
  const b = parse(local);
  const len = Math.max(a.length, b.length);
  for (let i = 0; i < len; i += 1) {
    const av = a[i] || 0;
    const bv = b[i] || 0;
    if (av !== bv) return av > bv ? 1 : -1;
  }
  return 0;
}

function isValidBridgeUrl(url) {
  if (typeof url !== 'string') return false;
  const trimmed = url.trim();
  return /^wss?:\/\/.+/i.test(trimmed);
}

function isRestrictedUrl(url) {
  if (!url) return true;
  return /^(chrome|chrome-extension|edge|about|devtools|view-source|moz-extension):/i.test(url)
    || url.startsWith('https://chrome.google.com/webstore')
    || url.startsWith('https://chromewebstore.google.com');
}

function getPublicState() {
  return {
    settings: { ...settings },
    state: {
      connectionState: runtimeState.connectionState,
      lastError: runtimeState.lastError,
      peers: { ...runtimeState.peers },
      lastCopiedPhone: runtimeState.lastCopiedPhone,
      lastPickedCoordinate: runtimeState.lastPickedCoordinate,
      syncedMacros: runtimeState.syncedMacros,
      activeMacro: runtimeState.activeMacro,
      pickerActive: runtimeState.pickerActive,
      updateInfo: runtimeState.updateInfo,
      version: getManifestVersion(),
    },
  };
}

function broadcastState() {
  updateBadge();
  chrome.runtime.sendMessage({ type: 'STATE_UPDATED', payload: getPublicState() }).catch(() => {
    // Popup is not open; safe to ignore.
  });
}

function updateBadge() {
  let text = '';
  let color = '#64748b';
  if (runtimeState.connectionState === 'connected' && runtimeState.peers.phones > 0) {
    text = String(runtimeState.peers.phones);
    color = '#16a34a';
  } else if (runtimeState.connectionState === 'connected') {
    text = 'ON';
    color = '#0284c7';
  } else if (runtimeState.connectionState === 'connecting' || runtimeState.connectionState === 'authenticating') {
    text = '...';
    color = '#d97706';
  } else if (runtimeState.connectionState === 'auth_error' || runtimeState.connectionState === 'error') {
    text = '!';
    color = '#dc2626';
  } else if (runtimeState.updateInfo?.available) {
    text = 'NEW';
    color = '#4f46e5';
  }
  chrome.action.setBadgeText({ text }).catch(() => {});
  chrome.action.setBadgeBackgroundColor({ color }).catch(() => {});
}

async function ensureInitialized() {
  if (initialized) return;
  if (initPromise) return initPromise;

  initPromise = (async () => {
    const stored = await chrome.storage.local.get([
      'zoltoolSettings',
      'zoltoolMacros',
      'zoltoolLastPhone',
      'zoltoolUpdateInfo',
    ]);

    settings = {
      ...DEFAULT_SETTINGS,
      ...(stored.zoltoolSettings || {}),
    };

    if (!PIN_REGEX.test(settings.pin)) {
      settings.pin = generateRandomPin();
      await chrome.storage.local.set({ zoltoolSettings: settings });
    }

    if (Array.isArray(stored.zoltoolMacros)) {
      runtimeState.syncedMacros = stored.zoltoolMacros;
    }
    if (typeof stored.zoltoolLastPhone === 'string') {
      runtimeState.lastCopiedPhone = stored.zoltoolLastPhone;
    }
    if (stored.zoltoolUpdateInfo && typeof stored.zoltoolUpdateInfo === 'object') {
      runtimeState.updateInfo = {
        ...stored.zoltoolUpdateInfo,
        currentVersion: getManifestVersion(),
        available: compareVersions(stored.zoltoolUpdateInfo.latestVersion, getManifestVersion()) > 0,
      };
    }

    chrome.alarms.create(ALARM_KEEPALIVE, { periodInMinutes: 1 });
    chrome.alarms.create(ALARM_UPDATE_CHECK, { periodInMinutes: 360 });

    initialized = true;
    updateBadge();

    if (settings.autoConnect && isValidBridgeUrl(settings.bridgeUrl) && PIN_REGEX.test(settings.pin)) {
      connectBridge();
    }
  })();

  return initPromise;
}

function clearTimers() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (pingTimer) {
    clearInterval(pingTimer);
    pingTimer = null;
  }
}

function sendBridge(payload) {
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    return false;
  }
  try {
    ws.send(JSON.stringify(payload));
    return true;
  } catch {
    return false;
  }
}

function scheduleReconnect() {
  if (!shouldReconnect) return;
  if (reconnectTimer) return;
  const baseDelay = Math.min(1000 * Math.pow(1.8, reconnectAttempt), 30_000);
  const jitter = Math.floor(Math.random() * 300);
  const delay = Math.round(baseDelay + jitter);
  reconnectAttempt += 1;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    if (shouldReconnect) {
      openSocket();
    }
  }, delay);
}

function disconnectBridge(keepIntent = false) {
  shouldReconnect = keepIntent;
  clearTimers();
  if (ws) {
    const old = ws;
    ws = null;
    old.onopen = null;
    old.onmessage = null;
    old.onerror = null;
    old.onclose = null;
    try {
      old.close(1000, 'Client disconnect');
    } catch {
      // Ignore close errors.
    }
  }
  runtimeState.connectionState = 'disconnected';
  runtimeState.peers = { phones: 0, extensions: 0 };
  if (!keepIntent) {
    runtimeState.lastError = null;
  }
  broadcastState();
}

function connectBridge() {
  const url = String(settings.bridgeUrl || '').trim();
  const pin = String(settings.pin || '').trim();

  if (!isValidBridgeUrl(url)) {
    runtimeState.connectionState = 'error';
    runtimeState.lastError = 'INVALID_URL';
    broadcastState();
    return { ok: false, error: 'INVALID_URL' };
  }
  if (!PIN_REGEX.test(pin)) {
    runtimeState.connectionState = 'auth_error';
    runtimeState.lastError = 'INVALID_PIN';
    broadcastState();
    return { ok: false, error: 'INVALID_PIN' };
  }

  disconnectBridge(true);
  reconnectAttempt = 0;
  openSocket();
  return { ok: true };
}

function openSocket() {
  if (!shouldReconnect) return;
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }

  const url = settings.bridgeUrl.trim();
  const pin = settings.pin.trim();

  runtimeState.connectionState = 'connecting';
  runtimeState.lastError = null;
  broadcastState();

  let socket;
  try {
    socket = new WebSocket(url);
  } catch (err) {
    runtimeState.connectionState = 'error';
    runtimeState.lastError = err?.message || 'Socket creation failed';
    broadcastState();
    scheduleReconnect();
    return;
  }

  ws = socket;

  socket.onopen = () => {
    if (ws !== socket) return;
    lastPongAt = Date.now();
    runtimeState.connectionState = 'authenticating';
    broadcastState();

    sendBridge({
      type: 'AUTH',
      role: 'extension',
      pin,
      deviceName: 'Chrome Extension',
      version: getManifestVersion(),
    });

    clearInterval(pingTimer);
    pingTimer = setInterval(() => {
      if (ws !== socket || socket.readyState !== WebSocket.OPEN) {
        clearInterval(pingTimer);
        pingTimer = null;
        return;
      }
      if (Date.now() - lastPongAt > PONG_TIMEOUT_MS) {
        try {
          socket.close(4000, 'Heartbeat timeout');
        } catch {
          // Ignore.
        }
        return;
      }
      sendBridge({ type: 'PING', ts: Date.now() });
    }, PING_INTERVAL_MS);
  };

  socket.onmessage = (event) => {
    if (ws !== socket) return;
    lastPongAt = Date.now();
    let msg;
    try {
      msg = JSON.parse(String(event.data));
    } catch {
      return;
    }
    if (!msg || typeof msg.type !== 'string') return;
    handleBridgeMessage(msg).catch((err) => {
      console.warn('[ZolTool] Message handler error:', err);
    });
  };

  socket.onerror = () => {
    if (ws !== socket) return;
    if (runtimeState.connectionState !== 'auth_error') {
      runtimeState.lastError = 'CONNECTION_FAILED';
    }
  };

  socket.onclose = (event) => {
    if (ws !== socket) return;
    ws = null;
    clearInterval(pingTimer);
    pingTimer = null;
    runtimeState.peers = { phones: 0, extensions: 0 };

    if (event.code === 4003 || event.code === 4029) {
      shouldReconnect = false;
      runtimeState.connectionState = 'auth_error';
      runtimeState.lastError = event.code === 4029 ? 'RATE_LIMITED' : 'INVALID_PIN';
      broadcastState();
      return;
    }

    if (shouldReconnect) {
      runtimeState.connectionState = 'error';
      runtimeState.lastError = runtimeState.lastError || 'DISCONNECTED';
      broadcastState();
      scheduleReconnect();
    } else {
      runtimeState.connectionState = 'disconnected';
      broadcastState();
    }
  };
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (tabs.length > 0 && tabs[0].windowId !== chrome.windows.WINDOW_ID_NONE) {
    return tabs[0];
  }
  const fallback = await chrome.tabs.query({ active: true, windowType: 'normal' });
  return fallback[0] || null;
}

async function findTabByKeyword(keyword) {
  const needle = String(keyword || '').trim().toLowerCase();
  if (!needle) return null;
  const allTabs = await chrome.tabs.query({ windowType: 'normal' });
  const terms = needle.split(',').map((s) => s.trim()).filter(Boolean);
  for (const term of terms) {
    const match = allTabs.find((tab) => {
      const url = (tab.url || '').toLowerCase();
      const title = (tab.title || '').toLowerCase();
      return url.includes(term) || title.includes(term);
    });
    if (match) return match;
  }
  return null;
}

async function focusTab(tab) {
  if (!tab) return null;
  if (typeof tab.windowId === 'number') {
    await chrome.windows.update(tab.windowId, { focused: true }).catch(() => {});
  }
  return chrome.tabs.update(tab.id, { active: true });
}

async function waitForTabComplete(tabId, timeoutMs = 4000) {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab || tab.status === 'complete') return;
  await new Promise((resolve) => {
    const timer = setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(listener);
      resolve();
    }, timeoutMs);
    function listener(updatedId, info) {
      if (updatedId === tabId && info.status === 'complete') {
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve();
      }
    }
    chrome.tabs.onUpdated.addListener(listener);
  });
}

async function sendToTab(tab, message) {
  if (!tab || typeof tab.id !== 'number') {
    return { ok: false, error: 'NO_ACTIVE_TAB' };
  }
  if (isRestrictedUrl(tab.url)) {
    return { ok: false, error: 'RESTRICTED_TAB' };
  }
  try {
    const response = await chrome.tabs.sendMessage(tab.id, message);
    return response ?? { ok: true };
  } catch {
    try {
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ['content.js'],
      });
      const response = await chrome.tabs.sendMessage(tab.id, message);
      return response ?? { ok: true };
    } catch (err) {
      return { ok: false, error: err?.message || 'INJECTION_FAILED' };
    }
  }
}

async function handleCopyPhone(requestId) {
  let tab = await findTabByKeyword(settings.callTabKeyword);
  if (!tab && runtimeState.lastCallTabId) {
    tab = await chrome.tabs.get(runtimeState.lastCallTabId).catch(() => null);
  }
  if (!tab) {
    tab = await getActiveTab();
  }
  if (!tab) {
    const res = { ok: false, error: 'Call tab not found' };
    sendBridge({ type: 'COMMAND_RESULT', command: 'COPY_PHONE', ...res, requestId });
    return res;
  }

  runtimeState.lastCallTabId = tab.id;
  const result = await sendToTab(tab, {
    type: 'EXTRACT_AND_COPY_PHONE',
    selector: settings.phoneSelector,
    countryCode: settings.countryCode || '249',
    lang: settings.language,
  });

  if (!result.ok || !result.phone) {
    const payload = {
      ok: false,
      error: result.error || 'No phone number found on Call tab',
    };
    sendBridge({ type: 'COMMAND_RESULT', command: 'COPY_PHONE', ...payload, requestId });
    return payload;
  }

  runtimeState.lastCopiedPhone = result.phone;
  await chrome.storage.local.set({ zoltoolLastPhone: result.phone });
  broadcastState();

  sendBridge({
    type: 'PHONE_COPIED',
    phone: result.phone,
    rawPhone: result.rawPhone || result.phone,
    copied: Boolean(result.copied),
    tabTitle: tab.title || '',
    requestId,
  });
  sendBridge({
    type: 'COMMAND_RESULT',
    command: 'COPY_PHONE',
    ok: true,
    phone: result.phone,
    requestId,
  });
  return { ok: true, phone: result.phone };
}

async function handleOpenDetails(phoneOverride, requestId) {
  const detailsTab = await findTabByKeyword(settings.detailsTabKeyword);
  if (!detailsTab) {
    const err = settings.detailsTabKeyword
      ? `Details/CRM tab matching "${settings.detailsTabKeyword}" not found`
      : 'Configure the Details/CRM tab keyword in the ZolTool extension popup';
    sendBridge({ type: 'COMMAND_RESULT', command: 'OPEN_DETAILS', ok: false, error: err, requestId });
    return { ok: false, error: err };
  }

  const active = await getActiveTab();
  if (active && active.id !== detailsTab.id && !settings.callTabKeyword) {
    runtimeState.lastCallTabId = active.id;
  }

  await focusTab(detailsTab);
  await waitForTabComplete(detailsTab.id);

  const query = String(phoneOverride || runtimeState.lastCopiedPhone || '').trim();
  if (!query) {
    sendBridge({
      type: 'COMMAND_RESULT',
      command: 'OPEN_DETAILS',
      ok: true,
      searched: false,
      message: 'Switched to Details tab (no copied phone number yet)',
      requestId,
    });
    return { ok: true, searched: false };
  }

  const result = await sendToTab(detailsTab, {
    type: 'SEARCH_CRM',
    query,
    selector: settings.searchSelector,
    autoSubmit: settings.autoSubmitSearch !== false,
    lang: settings.language,
  });

  sendBridge({
    type: 'COMMAND_RESULT',
    command: 'OPEN_DETAILS',
    ok: Boolean(result.ok),
    searched: Boolean(result.ok),
    query,
    error: result.ok ? undefined : (result.error || 'Search input not found'),
    requestId,
  });
  return result;
}

async function handleBackToCall(requestId) {
  let tab = await findTabByKeyword(settings.callTabKeyword);
  if (!tab && runtimeState.lastCallTabId) {
    tab = await chrome.tabs.get(runtimeState.lastCallTabId).catch(() => null);
  }
  if (!tab) {
    const err = settings.callTabKeyword
      ? `Call tab matching "${settings.callTabKeyword}" not found`
      : 'Call tab not found';
    sendBridge({ type: 'COMMAND_RESULT', command: 'BACK_TO_CALL', ok: false, error: err, requestId });
    return { ok: false, error: err };
  }

  await focusTab(tab);
  sendBridge({ type: 'COMMAND_RESULT', command: 'BACK_TO_CALL', ok: true, requestId });
  return { ok: true };
}

async function startCoordinatePicker(source, requestId, stepIndex) {
  const tab = await getActiveTab();
  if (!tab || isRestrictedUrl(tab?.url)) {
    const err = 'RESTRICTED_TAB';
    if (source === 'phone') {
      sendBridge({ type: 'PICKER_CANCELLED', reason: err, requestId, stepIndex });
      sendBridge({ type: 'ERROR', code: err, message: 'Open a regular webpage tab before picking coordinates.', requestId });
    }
    return { ok: false, error: err };
  }

  if (runtimeState.pickerActive && runtimeState.pickerRequest?.tabId && runtimeState.pickerRequest.tabId !== tab.id) {
    chrome.tabs.sendMessage(runtimeState.pickerRequest.tabId, { type: 'STOP_COORDINATE_PICKER' }).catch(() => {});
  }

  await focusTab(tab);
  const res = await sendToTab(tab, {
    type: 'START_COORDINATE_PICKER',
    requestId: requestId || null,
    stepIndex: typeof stepIndex === 'number' ? stepIndex : 0,
    lang: settings.language,
  });

  if (!res.ok) {
    if (source === 'phone') {
      sendBridge({ type: 'PICKER_CANCELLED', reason: res.error || 'FAILED', requestId, stepIndex });
    }
    return res;
  }

  runtimeState.pickerActive = true;
  runtimeState.pickerRequest = { source, requestId: requestId || null, stepIndex: stepIndex ?? 0, tabId: tab.id };
  broadcastState();
  return { ok: true };
}

async function cancelCoordinatePicker() {
  const req = runtimeState.pickerRequest;
  runtimeState.pickerActive = false;
  runtimeState.pickerRequest = null;
  if (req?.tabId) {
    chrome.tabs.sendMessage(req.tabId, { type: 'STOP_COORDINATE_PICKER' }).catch(() => {});
  }
  broadcastState();
  return { ok: true };
}

function abortableSleep(run, totalMs) {
  const ms = Math.max(0, Number(totalMs) || 0);
  if (ms === 0 || run.aborted) {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const endAt = Date.now() + ms;
    let timer = null;

    const finish = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      if (run.cancelSleep === finish) {
        run.cancelSleep = null;
      }
      resolve();
    };

    run.cancelSleep = finish;

    const tick = () => {
      if (run.aborted) {
        finish();
        return;
      }
      const remaining = endAt - Date.now();
      if (remaining <= 0) {
        finish();
        return;
      }
      timer = setTimeout(tick, Math.min(remaining, 2000));
    };

    tick();
  });
}

function emitMacroStatus(statusPayload) {
  if (statusPayload.status === 'running') {
    runtimeState.activeMacro = {
      macroId: statusPayload.macroId,
      name: statusPayload.name,
      stepIndex: statusPayload.stepIndex,
      totalSteps: statusPayload.totalSteps,
      running: true,
    };
  } else {
    runtimeState.activeMacro = null;
  }
  sendBridge({ type: 'MACRO_STATUS', ...statusPayload });
  broadcastState();
}

async function stopRunningMacro(notifyContent = true) {
  if (activeMacroRun) {
    activeMacroRun.aborted = true;
    activeMacroRun.cancelSleep?.();
    activeMacroRun = null;
  }
  if (notifyContent) {
    const tab = await getActiveTab();
    if (tab && !isRestrictedUrl(tab.url)) {
      chrome.tabs.sendMessage(tab.id, { type: 'STOP_MACRO' }).catch(() => {});
    }
  }
  if (runtimeState.activeMacro) {
    emitMacroStatus({
      macroId: runtimeState.activeMacro.macroId,
      name: runtimeState.activeMacro.name,
      status: 'stopped',
      stepIndex: runtimeState.activeMacro.stepIndex,
      totalSteps: runtimeState.activeMacro.totalSteps,
      message: 'Stopped by user',
    });
  }
}

async function runMacro(macroInput, requestId) {
  const macro = macroInput?.macro || macroInput || {};
  const steps = Array.isArray(macro.steps) ? macro.steps : (Array.isArray(macroInput?.steps) ? macroInput.steps : []);
  const macroId = String(macro.id || macroInput?.macroId || `macro-${Date.now()}`);
  const name = String(macro.name || macroInput?.name || 'Macro');

  if (steps.length === 0) {
    emitMacroStatus({ macroId, name, status: 'error', stepIndex: 0, totalSteps: 0, message: 'Macro has no steps' });
    return { ok: false, error: 'Macro has no steps' };
  }

  await stopRunningMacro(false);

  const token = ++macroRunCounter;
  const run = { token, aborted: false, cancelSleep: null };
  activeMacroRun = run;

  try {
    for (let i = 0; i < steps.length; i += 1) {
      if (run.aborted) {
        return { ok: false, aborted: true };
      }
      const step = steps[i] || {};
      const stepType = String(step.type || 'CLICK').toUpperCase();
      const delayMs = Math.max(0, Number(step.delayMs ?? (Number(step.delaySeconds || 0) * 1000)) || 0);

      emitMacroStatus({
        macroId,
        name,
        status: 'running',
        stepIndex: i + 1,
        totalSteps: steps.length,
        stepType,
        waitingMs: delayMs,
      });

      if (delayMs > 0) {
        await abortableSleep(run, delayMs);
        if (run.aborted) {
          return { ok: false, aborted: true };
        }
      }

      if (stepType === 'COPY_PHONE') {
        const res = await handleCopyPhone(null);
        if (!res.ok) throw new Error(res.error || 'COPY_PHONE failed');
      } else if (stepType === 'OPEN_DETAILS') {
        const res = await handleOpenDetails(step.text || null, null);
        if (!res.ok) throw new Error(res.error || 'OPEN_DETAILS failed');
      } else if (stepType === 'BACK_TO_CALL') {
        const res = await handleBackToCall(null);
        if (!res.ok) throw new Error(res.error || 'BACK_TO_CALL failed');
      } else if (stepType === 'WAIT' || stepType === 'DELAY') {
        // Delay already awaited above.
      } else {
        const tab = await getActiveTab();
        const res = await sendToTab(tab, {
          type: 'EXECUTE_MACRO_STEP',
          step: {
            type: stepType,
            x: Number(step.x) || 0,
            y: Number(step.y) || 0,
            selector: String(step.selector || ''),
            text: String(step.text || ''),
            scrollDx: Number(step.scrollDx ?? step.dx ?? 0) || 0,
            scrollDy: Number(step.scrollDy ?? step.dy ?? 300) || 300,
          },
          lastCopiedPhone: runtimeState.lastCopiedPhone,
          lang: settings.language,
        });
        if (!res.ok) {
          throw new Error(res.error || `Step ${i + 1} (${stepType}) failed`);
        }
      }
    }

    if (!run.aborted && activeMacroRun?.token === token) {
      activeMacroRun = null;
      emitMacroStatus({
        macroId,
        name,
        status: 'completed',
        stepIndex: steps.length,
        totalSteps: steps.length,
        message: 'Completed',
      });
      sendBridge({ type: 'COMMAND_RESULT', command: 'RUN_MACRO', ok: true, macroId, requestId });
      return { ok: true };
    }
    return { ok: false, aborted: true };
  } catch (err) {
    if (activeMacroRun?.token === token) {
      activeMacroRun = null;
    }
    const message = err?.message || 'Macro execution failed';
    emitMacroStatus({
      macroId,
      name,
      status: 'error',
      stepIndex: runtimeState.activeMacro?.stepIndex || 0,
      totalSteps: steps.length,
      message,
    });
    sendBridge({ type: 'COMMAND_RESULT', command: 'RUN_MACRO', ok: false, macroId, error: message, requestId });
    return { ok: false, error: message };
  }
}

async function handleBridgeMessage(msg) {
  switch (msg.type) {
    case 'PONG':
      lastPongAt = Date.now();
      return;

    case 'AUTH_OK':
      reconnectAttempt = 0;
      runtimeState.connectionState = 'connected';
      runtimeState.lastError = null;
      runtimeState.peers = {
        phones: Number(msg.peers?.phones) || 0,
        extensions: Number(msg.peers?.extensions) || 1,
      };
      broadcastState();
      return;

    case 'AUTH_ERROR':
      shouldReconnect = false;
      runtimeState.connectionState = 'auth_error';
      runtimeState.lastError = msg.code || 'INVALID_PIN';
      broadcastState();
      return;

    case 'PEER_STATUS':
      runtimeState.peers = {
        phones: Number(msg.phones) || 0,
        extensions: Number(msg.extensions) || 0,
      };
      broadcastState();
      return;

    case 'SYNC_MACROS':
      if (Array.isArray(msg.macros)) {
        runtimeState.syncedMacros = msg.macros;
        await chrome.storage.local.set({ zoltoolMacros: msg.macros });
        broadcastState();
      }
      return;

    case 'COPY_PHONE':
      await handleCopyPhone(msg.requestId ?? null);
      return;

    case 'OPEN_DETAILS':
      await handleOpenDetails(msg.phone ?? null, msg.requestId ?? null);
      return;

    case 'BACK_TO_CALL':
      await handleBackToCall(msg.requestId ?? null);
      return;

    case 'MOUSE_MOVE': {
      const tab = await getActiveTab();
      if (tab && !isRestrictedUrl(tab.url)) {
        chrome.tabs.sendMessage(tab.id, {
          type: 'MOUSE_MOVE',
          dx: Number(msg.dx) || 0,
          dy: Number(msg.dy) || 0,
        }).catch(() => {});
      }
      return;
    }

    case 'MOUSE_CLICK': {
      const tab = await getActiveTab();
      await sendToTab(tab, {
        type: 'MOUSE_CLICK',
        button: msg.button === 'right' ? 'right' : 'left',
        doubleClick: Boolean(msg.doubleClick),
        x: typeof msg.x === 'number' ? msg.x : undefined,
        y: typeof msg.y === 'number' ? msg.y : undefined,
      });
      return;
    }

    case 'SCROLL':
    case 'MOUSE_SCROLL': {
      const tab = await getActiveTab();
      if (tab && !isRestrictedUrl(tab.url)) {
        chrome.tabs.sendMessage(tab.id, {
          type: 'SCROLL',
          dx: Number(msg.dx ?? msg.deltaX ?? 0) || 0,
          dy: Number(msg.dy ?? msg.deltaY ?? 0) || 0,
        }).catch(() => {});
      }
      return;
    }

    case 'TYPE_TEXT': {
      const tab = await getActiveTab();
      const res = await sendToTab(tab, {
        type: 'TYPE_TEXT',
        text: String(msg.text || ''),
        selector: String(msg.selector || ''),
      });
      sendBridge({ type: 'COMMAND_RESULT', command: 'TYPE_TEXT', ok: Boolean(res.ok), error: res.error, requestId: msg.requestId ?? null });
      return;
    }

    case 'RUN_MACRO':
      await runMacro(msg, msg.requestId ?? null);
      return;

    case 'STOP_MACRO':
      await stopRunningMacro(true);
      return;

    case 'PICK_COORDINATE':
      await startCoordinatePicker('phone', msg.requestId ?? null, Number(msg.stepIndex) || 0);
      return;

    case 'CANCEL_PICK_COORDINATE':
      await cancelCoordinatePicker();
      return;

    default:
      return;
  }
}

async function checkForUpdates() {
  const url = String(settings.updateUrl || DEFAULT_UPDATE_URL).trim();
  const currentVersion = getManifestVersion();
  try {
    const separator = url.includes('?') ? '&' : '?';
    const response = await fetch(`${url}${separator}t=${Date.now()}`, { cache: 'no-store' });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const data = await response.json();
    const latestVersion = String(data.version || '').trim();
    if (!latestVersion) {
      throw new Error('Missing version field');
    }
    const available = compareVersions(latestVersion, currentVersion) > 0;
    const info = {
      available,
      currentVersion,
      latestVersion,
      versionCode: Number(data.version_code) || 0,
      extensionZipUrl: String(data.extension_zip_url || ''),
      releaseUrl: String(data.release_url || ''),
      changelog: {
        en: String(data.changelog?.en || ''),
        ar: String(data.changelog?.ar || ''),
      },
      checkedAt: Date.now(),
    };
    runtimeState.updateInfo = info;
    await chrome.storage.local.set({ zoltoolUpdateInfo: info });
    broadcastState();
    return { ok: true, updateInfo: info };
  } catch (err) {
    return { ok: false, error: err?.message || 'Update check failed' };
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    await ensureInitialized();

    switch (message?.type) {
      case 'GET_STATE':
        return getPublicState();

      case 'SAVE_SETTINGS': {
        const incoming = message.settings || {};
        const nextUrl = String(incoming.bridgeUrl ?? settings.bridgeUrl).trim();
        const nextPin = String(incoming.pin ?? settings.pin).trim();
        if (!isValidBridgeUrl(nextUrl)) {
          return { ok: false, error: 'INVALID_URL' };
        }
        if (!PIN_REGEX.test(nextPin)) {
          return { ok: false, error: 'INVALID_PIN' };
        }
        const connectionChanged = nextUrl !== settings.bridgeUrl || nextPin !== settings.pin;
        settings = {
          ...settings,
          bridgeUrl: nextUrl,
          pin: nextPin,
          callTabKeyword: String(incoming.callTabKeyword ?? settings.callTabKeyword).trim(),
          detailsTabKeyword: String(incoming.detailsTabKeyword ?? settings.detailsTabKeyword).trim(),
          phoneSelector: String(incoming.phoneSelector ?? settings.phoneSelector).trim(),
          searchSelector: String(incoming.searchSelector ?? settings.searchSelector).trim(),
          countryCode: String(incoming.countryCode ?? settings.countryCode).replace(/[^\d]/g, '') || '249',
          autoSubmitSearch: Boolean(incoming.autoSubmitSearch ?? settings.autoSubmitSearch),
          autoConnect: Boolean(incoming.autoConnect ?? settings.autoConnect),
          language: incoming.language === 'ar' ? 'ar' : (incoming.language === 'en' ? 'en' : settings.language),
          theme: ['system', 'dark', 'light'].includes(incoming.theme) ? incoming.theme : settings.theme,
        };
        await chrome.storage.local.set({ zoltoolSettings: settings });
        broadcastState();

        if (!message.skipConnect && connectionChanged && (shouldReconnect || settings.autoConnect)) {
          connectBridge();
        }
        return { ok: true, ...getPublicState() };
      }

      case 'UPDATE_PREF': {
        if (message.language === 'ar' || message.language === 'en') {
          settings.language = message.language;
        }
        if (['system', 'dark', 'light'].includes(message.theme)) {
          settings.theme = message.theme;
        }
        await chrome.storage.local.set({ zoltoolSettings: settings });
        broadcastState();
        return { ok: true, settings };
      }

      case 'CONNECT':
        return connectBridge();

      case 'DISCONNECT':
        disconnectBridge(false);
        return { ok: true };

      case 'START_PICKER':
        return startCoordinatePicker('popup', `popup-${Date.now()}`, 0);

      case 'CANCEL_PICKER':
        return cancelCoordinatePicker();

      case 'COORDINATE_PICKED': {
        const req = runtimeState.pickerRequest;
        runtimeState.pickerActive = false;
        runtimeState.pickerRequest = null;
        const picked = {
          x: Math.round(Number(message.x) || 0),
          y: Math.round(Number(message.y) || 0),
          viewportWidth: Number(message.viewportWidth) || 0,
          viewportHeight: Number(message.viewportHeight) || 0,
          selector: String(message.selector || ''),
          tagName: String(message.tagName || ''),
          textPreview: String(message.textPreview || ''),
          requestId: message.requestId || req?.requestId || null,
          stepIndex: typeof message.stepIndex === 'number' ? message.stepIndex : (req?.stepIndex ?? 0),
          pickedAt: Date.now(),
        };
        runtimeState.lastPickedCoordinate = picked;
        if (req?.source === 'phone' || runtimeState.peers.phones > 0) {
          sendBridge({ type: 'COORDINATE_PICKED', ...picked });
        }
        broadcastState();
        return { ok: true };
      }

      case 'PICKER_CANCELLED': {
        const req = runtimeState.pickerRequest;
        runtimeState.pickerActive = false;
        runtimeState.pickerRequest = null;
        if (req?.source === 'phone') {
          sendBridge({
            type: 'PICKER_CANCELLED',
            requestId: req.requestId,
            stepIndex: req.stepIndex,
            reason: message.reason || 'CANCELLED',
          });
        }
        broadcastState();
        return { ok: true };
      }

      case 'CHECK_UPDATE':
        return checkForUpdates();

      case 'RUN_MACRO':
        return runMacro(message, null);

      case 'STOP_MACRO':
        await stopRunningMacro(true);
        return { ok: true };

      case 'TEST_ACTION':
        if (message.action === 'COPY_PHONE') return handleCopyPhone(null);
        if (message.action === 'OPEN_DETAILS') return handleOpenDetails(null, null);
        if (message.action === 'BACK_TO_CALL') return handleBackToCall(null);
        return { ok: false, error: 'Unknown action' };

      default:
        return { ok: false, error: 'Unknown message type' };
    }
  })().then(sendResponse).catch((err) => {
    sendResponse({ ok: false, error: err?.message || 'Internal error' });
  });
  return true;
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM_KEEPALIVE) {
    ensureInitialized().then(() => {
      if (settings.autoConnect && (!ws || ws.readyState === WebSocket.CLOSED) && runtimeState.connectionState !== 'auth_error') {
        shouldReconnect = true;
        openSocket();
      }
    });
  } else if (alarm.name === ALARM_UPDATE_CHECK) {
    ensureInitialized().then(() => checkForUpdates());
  }
});

chrome.runtime.onInstalled.addListener(() => {
  ensureInitialized().then(() => checkForUpdates());
});

chrome.runtime.onStartup.addListener(() => {
  ensureInitialized().then(() => checkForUpdates());
});

ensureInitialized();
