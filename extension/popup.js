(() => {
  'use strict';

  const { t, applyI18n, normalizeLang } = window.ZolToolI18n;
  const mediaDark = window.matchMedia('(prefers-color-scheme: dark)');

  const el = {
    btnLang: document.getElementById('btnLang'),
    btnTheme: document.getElementById('btnTheme'),
    themeIconSystem: document.getElementById('themeIconSystem'),
    themeIconDark: document.getElementById('themeIconDark'),
    themeIconLight: document.getElementById('themeIconLight'),
    statusDot: document.getElementById('statusDot'),
    statusLabel: document.getElementById('statusLabel'),
    statusDetail: document.getElementById('statusDetail'),
    btnToggleConnect: document.getElementById('btnToggleConnect'),
    updateBanner: document.getElementById('updateBanner'),
    updateTitle: document.getElementById('updateTitle'),
    updateChangelog: document.getElementById('updateChangelog'),
    linkDownloadUpdate: document.getElementById('linkDownloadUpdate'),
    linkViewRelease: document.getElementById('linkViewRelease'),
    activeMacroBar: document.getElementById('activeMacroBar'),
    activeMacroLabel: document.getElementById('activeMacroLabel'),
    btnStopMacro: document.getElementById('btnStopMacro'),
    btnPickPoint: document.getElementById('btnPickPoint'),
    btnPickPointLabel: document.getElementById('btnPickPointLabel'),
    pickedBox: document.getElementById('pickedBox'),
    pickedValue: document.getElementById('pickedValue'),
    pickedSelector: document.getElementById('pickedSelector'),
    btnCopyCoords: document.getElementById('btnCopyCoords'),
    lastPhoneBox: document.getElementById('lastPhoneBox'),
    lastPhoneValue: document.getElementById('lastPhoneValue'),
    settingsForm: document.getElementById('settingsForm'),
    inputBridgeUrl: document.getElementById('inputBridgeUrl'),
    inputPin: document.getElementById('inputPin'),
    btnCopyPin: document.getElementById('btnCopyPin'),
    btnGenPin: document.getElementById('btnGenPin'),
    inputAutoConnect: document.getElementById('inputAutoConnect'),
    inputCallKeyword: document.getElementById('inputCallKeyword'),
    inputDetailsKeyword: document.getElementById('inputDetailsKeyword'),
    inputPhoneSelector: document.getElementById('inputPhoneSelector'),
    inputSearchSelector: document.getElementById('inputSearchSelector'),
    inputCountryCode: document.getElementById('inputCountryCode'),
    inputAutoSubmit: document.getElementById('inputAutoSubmit'),
    btnSave: document.getElementById('btnSave'),
    macroCountBadge: document.getElementById('macroCountBadge'),
    macrosList: document.getElementById('macrosList'),
    macrosEmpty: document.getElementById('macrosEmpty'),
    versionText: document.getElementById('versionText'),
    updateStatusText: document.getElementById('updateStatusText'),
    btnCheckUpdates: document.getElementById('btnCheckUpdates'),
    toast: document.getElementById('toast'),
  };

  let currentSettings = null;
  let currentState = null;
  let formHydrated = false;
  let toastTimer = null;

  function lang() {
    return normalizeLang(currentSettings?.language || 'en');
  }

  function showToast(message) {
    el.toast.textContent = message;
    el.toast.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.remove('visible'), 2200);
  }

  function applyTheme(themePref) {
    const mode = ['system', 'dark', 'light'].includes(themePref) ? themePref : 'system';
    const effective = mode === 'system' ? (mediaDark.matches ? 'dark' : 'light') : mode;
    document.documentElement.setAttribute('data-theme', effective);
    el.themeIconSystem.classList.toggle('hidden', mode !== 'system');
    el.themeIconDark.classList.toggle('hidden', mode !== 'dark');
    el.themeIconLight.classList.toggle('hidden', mode !== 'light');
    const titleKey = mode === 'dark' ? 'themeDark' : (mode === 'light' ? 'themeLight' : 'themeSystem');
    el.btnTheme.title = t(lang(), titleKey);
    el.btnTheme.setAttribute('aria-label', el.btnTheme.title);
  }

  function hydrateForm(s) {
    el.inputBridgeUrl.value = s.bridgeUrl || '';
    el.inputPin.value = s.pin || '';
    el.inputAutoConnect.checked = Boolean(s.autoConnect);
    el.inputCallKeyword.value = s.callTabKeyword || '';
    el.inputDetailsKeyword.value = s.detailsTabKeyword || '';
    el.inputPhoneSelector.value = s.phoneSelector || '';
    el.inputSearchSelector.value = s.searchSelector || '';
    el.inputCountryCode.value = s.countryCode || '249';
    el.inputAutoSubmit.checked = s.autoSubmitSearch !== false;
    formHydrated = true;
  }

  function renderStatus(st) {
    const code = lang();
    const dotClasses = ['status-dot'];
    let label = t(code, 'statusDisconnected');
    let detail = '';
    const isActive = st.connectionState === 'connected'
      || st.connectionState === 'connecting'
      || st.connectionState === 'authenticating';

    if (st.connectionState === 'connected') {
      if ((st.peers?.phones || 0) > 0) {
        dotClasses.push('connected');
        label = t(code, 'statusPaired', { count: st.peers.phones });
      } else {
        dotClasses.push('waiting');
        label = t(code, 'statusWaitingPhone');
      }
    } else if (st.connectionState === 'connecting') {
      dotClasses.push('connecting');
      label = t(code, 'statusConnecting');
    } else if (st.connectionState === 'authenticating') {
      dotClasses.push('connecting');
      label = t(code, 'statusAuthenticating');
    } else if (st.connectionState === 'auth_error') {
      dotClasses.push('error');
      label = t(code, 'statusAuthError');
      detail = st.lastError || '';
    } else if (st.connectionState === 'error') {
      dotClasses.push('error');
      label = t(code, 'statusError');
      detail = st.lastError === 'INVALID_URL' ? t(code, 'errInvalidUrl') : (st.lastError || '');
    } else {
      dotClasses.push('disconnected');
    }

    el.statusDot.className = dotClasses.join(' ');
    el.statusLabel.textContent = label;
    if (detail) {
      el.statusDetail.textContent = detail;
      el.statusDetail.classList.remove('hidden');
    } else {
      el.statusDetail.classList.add('hidden');
    }

    el.btnToggleConnect.textContent = t(code, isActive ? 'btnDisconnect' : 'btnConnect');
    el.btnToggleConnect.classList.toggle('btn-danger', isActive);
    el.btnToggleConnect.classList.toggle('btn-primary', !isActive);
  }

  function renderPickerAndPhone(st) {
    const code = lang();
    el.btnPickPointLabel.textContent = t(code, st.pickerActive ? 'btnCancelPick' : 'btnPickPoint');
    el.btnPickPoint.classList.toggle('btn-danger', Boolean(st.pickerActive));
    el.btnPickPoint.classList.toggle('btn-accent', !st.pickerActive);

    if (st.lastPickedCoordinate) {
      el.pickedBox.classList.remove('hidden');
      el.pickedValue.textContent = `X: ${st.lastPickedCoordinate.x}, Y: ${st.lastPickedCoordinate.y}`;
      el.pickedSelector.textContent = st.lastPickedCoordinate.selector || '';
    } else {
      el.pickedBox.classList.add('hidden');
    }

    if (st.lastCopiedPhone) {
      el.lastPhoneBox.classList.remove('hidden');
      el.lastPhoneValue.textContent = st.lastCopiedPhone;
    } else {
      el.lastPhoneBox.classList.add('hidden');
    }
  }

  function safeHexColor(hex) {
    return /^#[0-9a-fA-F]{6}$/.test(String(hex || '')) ? hex : '#4f46e5';
  }

  function renderMacros(st) {
    const code = lang();
    const macros = Array.isArray(st.syncedMacros) ? st.syncedMacros : [];
    el.macroCountBadge.textContent = String(macros.length);
    el.macrosEmpty.classList.toggle('hidden', macros.length > 0);
    el.macrosList.textContent = '';

    for (const macro of macros) {
      const row = document.createElement('div');
      row.className = 'macro-item';

      const meta = document.createElement('div');
      meta.className = 'macro-meta';

      const swatch = document.createElement('span');
      swatch.className = 'macro-swatch';
      swatch.style.background = safeHexColor(macro.colorHex);

      const titles = document.createElement('div');
      titles.className = 'macro-titles';
      const title = document.createElement('strong');
      title.textContent = macro.name || 'Macro';
      const stepsCount = Array.isArray(macro.steps) ? macro.steps.length : 0;
      const sub = document.createElement('span');
      sub.textContent = stepsCount <= 1
        ? t(code, 'macroSingleAction')
        : t(code, 'macroStepsCount', { count: stepsCount });

      titles.appendChild(title);
      titles.appendChild(sub);
      meta.appendChild(swatch);
      meta.appendChild(titles);

      const runBtn = document.createElement('button');
      runBtn.type = 'button';
      runBtn.className = 'btn btn-ghost btn-xs';
      runBtn.textContent = t(code, 'btnRun');
      runBtn.addEventListener('click', () => {
        chrome.runtime.sendMessage({ type: 'RUN_MACRO', macro });
      });

      row.appendChild(meta);
      row.appendChild(runBtn);
      el.macrosList.appendChild(row);
    }

    if (st.activeMacro?.running) {
      el.activeMacroBar.classList.remove('hidden');
      el.activeMacroLabel.textContent = t(code, 'macroRunning', {
        name: st.activeMacro.name,
        step: st.activeMacro.stepIndex,
        total: st.activeMacro.totalSteps,
      });
    } else {
      el.activeMacroBar.classList.add('hidden');
    }
  }

  function renderUpdates(st) {
    const code = lang();
    el.versionText.textContent = t(code, 'versionLabel', { version: st.version || '1.0.0' });
    const info = st.updateInfo;
    if (info?.available) {
      el.updateBanner.classList.remove('hidden');
      el.updateTitle.textContent = t(code, 'updateAvailableTitle', { version: info.latestVersion });
      el.updateChangelog.textContent = (code === 'ar' ? info.changelog?.ar : info.changelog?.en)
        || info.changelog?.en || '';
      if (info.extensionZipUrl && info.extensionZipUrl.startsWith('https://')) {
        el.linkDownloadUpdate.href = info.extensionZipUrl;
        el.linkDownloadUpdate.classList.remove('hidden');
      } else {
        el.linkDownloadUpdate.classList.add('hidden');
      }
      if (info.releaseUrl && info.releaseUrl.startsWith('https://')) {
        el.linkViewRelease.href = info.releaseUrl;
        el.linkViewRelease.classList.remove('hidden');
      } else {
        el.linkViewRelease.classList.add('hidden');
      }
    } else {
      el.updateBanner.classList.add('hidden');
    }
  }

  function renderAll(payload) {
    if (!payload) return;
    currentSettings = payload.settings;
    currentState = payload.state;

    applyI18n(lang());
    applyTheme(currentSettings.theme);

    if (!formHydrated) {
      hydrateForm(currentSettings);
    }

    renderStatus(currentState);
    renderPickerAndPhone(currentState);
    renderMacros(currentState);
    renderUpdates(currentState);
  }

  function readFormValues() {
    return {
      bridgeUrl: el.inputBridgeUrl.value.trim(),
      pin: el.inputPin.value.trim(),
      autoConnect: el.inputAutoConnect.checked,
      callTabKeyword: el.inputCallKeyword.value.trim(),
      detailsTabKeyword: el.inputDetailsKeyword.value.trim(),
      phoneSelector: el.inputPhoneSelector.value.trim(),
      searchSelector: el.inputSearchSelector.value.trim(),
      countryCode: el.inputCountryCode.value.replace(/[^\d]/g, '') || '249',
      autoSubmitSearch: el.inputAutoSubmit.checked,
    };
  }

  async function saveSettings(silent = false, skipConnect = false) {
    const values = readFormValues();
    if (!/^wss?:\/\/.+/i.test(values.bridgeUrl)) {
      showToast(t(lang(), 'errInvalidUrl'));
      el.inputBridgeUrl.focus();
      return false;
    }
    if (!/^\d{4,6}$/.test(values.pin)) {
      showToast(t(lang(), 'errInvalidPin'));
      el.inputPin.focus();
      return false;
    }
    const res = await chrome.runtime.sendMessage({ type: 'SAVE_SETTINGS', settings: values, skipConnect });
    if (!res?.ok) {
      showToast(res?.error || 'Error');
      return false;
    }
    renderAll(res);
    if (!silent) {
      showToast(t(lang(), 'toastSaved'));
    }
    return true;
  }

  el.inputPin.addEventListener('input', () => {
    el.inputPin.value = el.inputPin.value.replace(/[^\d]/g, '').slice(0, 6);
  });

  el.inputCountryCode.addEventListener('input', () => {
    el.inputCountryCode.value = el.inputCountryCode.value.replace(/[^\d]/g, '').slice(0, 5);
  });

  el.settingsForm.addEventListener('submit', (e) => {
    e.preventDefault();
    saveSettings(false);
  });

  el.btnToggleConnect.addEventListener('click', async () => {
    const isActive = currentState && ['connected', 'connecting', 'authenticating'].includes(currentState.connectionState);
    if (isActive) {
      await chrome.runtime.sendMessage({ type: 'DISCONNECT' });
    } else {
      const ok = await saveSettings(true, true);
      if (ok) {
        await chrome.runtime.sendMessage({ type: 'CONNECT' });
      }
    }
  });

  el.btnLang.addEventListener('click', async () => {
    const nextLang = lang() === 'ar' ? 'en' : 'ar';
    currentSettings = { ...currentSettings, language: nextLang };
    applyI18n(nextLang);
    applyTheme(currentSettings.theme);
    if (currentState) {
      renderStatus(currentState);
      renderPickerAndPhone(currentState);
      renderMacros(currentState);
      renderUpdates(currentState);
    }
    await chrome.runtime.sendMessage({ type: 'UPDATE_PREF', language: nextLang });
  });

  el.btnTheme.addEventListener('click', async () => {
    const order = ['system', 'dark', 'light'];
    const cur = currentSettings?.theme || 'system';
    const next = order[(order.indexOf(cur) + 1) % order.length];
    currentSettings = { ...currentSettings, theme: next };
    applyTheme(next);
    await chrome.runtime.sendMessage({ type: 'UPDATE_PREF', theme: next });
  });

  mediaDark.addEventListener('change', () => {
    if ((currentSettings?.theme || 'system') === 'system') {
      applyTheme('system');
    }
  });

  el.btnCopyPin.addEventListener('click', async () => {
    const pin = el.inputPin.value.trim();
    if (!pin) return;
    await navigator.clipboard.writeText(pin).catch(() => {});
    showToast(t(lang(), 'toastCopiedPin'));
  });

  el.btnGenPin.addEventListener('click', () => {
    const bytes = new Uint32Array(1);
    crypto.getRandomValues(bytes);
    el.inputPin.value = String(1000 + (bytes[0] % 9000));
  });

  el.btnPickPoint.addEventListener('click', async () => {
    if (currentState?.pickerActive) {
      await chrome.runtime.sendMessage({ type: 'CANCEL_PICKER' });
      return;
    }
    const res = await chrome.runtime.sendMessage({ type: 'START_PICKER' });
    if (!res?.ok) {
      showToast(res?.error === 'RESTRICTED_TAB' ? t(lang(), 'errRestrictedTab') : (res?.error || 'Error'));
      return;
    }
    showToast(t(lang(), 'toastPickerStarted'));
    setTimeout(() => window.close(), 280);
  });

  el.btnCopyCoords.addEventListener('click', async () => {
    const picked = currentState?.lastPickedCoordinate;
    if (!picked) return;
    await navigator.clipboard.writeText(`${picked.x}, ${picked.y}`).catch(() => {});
    showToast(t(lang(), 'toastCopiedCoords', { x: picked.x, y: picked.y }));
  });

  el.btnStopMacro.addEventListener('click', async () => {
    await chrome.runtime.sendMessage({ type: 'STOP_MACRO' });
    showToast(t(lang(), 'toastMacroStopped'));
  });

  document.querySelectorAll('.quick-cmd').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const action = btn.getAttribute('data-action');
      const res = await chrome.runtime.sendMessage({ type: 'TEST_ACTION', action });
      if (res?.ok) {
        showToast(res.phone ? `${t(lang(), 'btnCopied')}: ${res.phone}` : t(lang(), 'toastActionSent'));
      } else {
        showToast(res?.error || 'Error');
      }
    });
  });

  el.btnCheckUpdates.addEventListener('click', async () => {
    el.btnCheckUpdates.disabled = true;
    el.btnCheckUpdates.textContent = t(lang(), 'btnChecking');
    el.updateStatusText.textContent = '';
    const res = await chrome.runtime.sendMessage({ type: 'CHECK_UPDATE' });
    el.btnCheckUpdates.disabled = false;
    el.btnCheckUpdates.textContent = t(lang(), 'btnCheckUpdates');
    if (res?.ok && res.updateInfo) {
      if (currentState) {
        currentState.updateInfo = res.updateInfo;
        renderUpdates(currentState);
      }
      if (!res.updateInfo.available) {
        el.updateStatusText.textContent = t(lang(), 'updateUpToDate', { version: res.updateInfo.currentVersion });
      }
    } else {
      el.updateStatusText.textContent = t(lang(), 'updateCheckFailed');
    }
  });

  chrome.runtime.onMessage.addListener((message) => {
    if (message?.type === 'STATE_UPDATED' && message.payload) {
      renderAll(message.payload);
    }
  });

  chrome.runtime.sendMessage({ type: 'GET_STATE' }).then((payload) => {
    renderAll(payload);
  }).catch(() => {});
})();
