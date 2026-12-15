(() => {
  'use strict';

  if (window.__zoltoolContentLoaded) {
    return;
  }
  window.__zoltoolContentLoaded = true;

  const HOST_ID = 'zoltool-overlay-root';
  let shadowRoot = null;
  let cursorEl = null;
  let toastEl = null;
  let pickerEl = null;
  let pickerHLine = null;
  let pickerVLine = null;
  let pickerBox = null;
  let pickerBadge = null;

  let cursorX = Math.round(window.innerWidth / 2);
  let cursorY = Math.round(window.innerHeight / 2);
  let cursorHideTimer = null;
  let toastTimer = null;

  let pickerCleanup = null;
  let localMacroAborted = false;

  function ensureOverlay() {
    let host = document.getElementById(HOST_ID);
    if (host && shadowRoot) {
      return shadowRoot;
    }
    host = document.createElement('div');
    host.id = HOST_ID;
    host.style.cssText = 'position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:2147483647;';
    shadowRoot = host.attachShadow({ mode: 'open' });

    const style = document.createElement('style');
    style.textContent = `
      :host { all: initial; }
      * { box-sizing: border-box; font-family: 'Segoe UI', 'Cairo', system-ui, -apple-system, sans-serif; }
      .zt-cursor {
        position: fixed;
        top: 0;
        left: 0;
        width: 24px;
        height: 24px;
        pointer-events: none;
        opacity: 0;
        transform: translate3d(-100px, -100px, 0);
        transition: opacity 180ms ease;
        filter: drop-shadow(0 2px 4px rgba(15, 23, 42, 0.45));
        will-change: transform, opacity;
      }
      .zt-cursor.visible { opacity: 1; }
      .zt-cursor.smooth { transition: transform 140ms cubic-bezier(0.22, 1, 0.36, 1), opacity 180ms ease; }
      .zt-ripple {
        position: fixed;
        width: 14px;
        height: 14px;
        margin-left: -7px;
        margin-top: -7px;
        border-radius: 50%;
        border: 3px solid #6366f1;
        background: rgba(99, 102, 241, 0.25);
        pointer-events: none;
        transform: scale(0.5);
        opacity: 1;
        animation: ztRipple 420ms ease-out forwards;
      }
      .zt-ripple.right { border-color: #f59e0b; background: rgba(245, 158, 11, 0.25); }
      .zt-ripple.double { border-color: #06b6d4; background: rgba(6, 182, 212, 0.25); }
      @keyframes ztRipple {
        to { transform: scale(3.4); opacity: 0; }
      }
      .zt-toast {
        position: fixed;
        bottom: 22px;
        left: 50%;
        transform: translateX(-50%) translateY(14px);
        background: rgba(15, 23, 42, 0.92);
        color: #f8fafc;
        border: 1px solid rgba(148, 163, 184, 0.3);
        padding: 9px 16px;
        border-radius: 999px;
        font-size: 13px;
        font-weight: 500;
        box-shadow: 0 10px 25px rgba(0, 0, 0, 0.28);
        opacity: 0;
        pointer-events: none;
        transition: opacity 180ms ease, transform 180ms ease;
        max-width: min(90vw, 420px);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .zt-toast.visible { opacity: 1; transform: translateX(-50%) translateY(0); }
      .zt-picker {
        position: fixed;
        inset: 0;
        background: rgba(15, 23, 42, 0.22);
        cursor: crosshair;
        pointer-events: auto;
        display: none;
      }
      .zt-picker.active { display: block; }
      .zt-picker-banner {
        position: fixed;
        top: 16px;
        left: 50%;
        transform: translateX(-50%);
        background: rgba(15, 23, 42, 0.95);
        color: #f8fafc;
        border: 1px solid #6366f1;
        border-radius: 12px;
        padding: 10px 18px;
        font-size: 13px;
        font-weight: 600;
        box-shadow: 0 12px 28px rgba(0, 0, 0, 0.35);
        pointer-events: none;
        display: flex;
        align-items: center;
        gap: 10px;
      }
      .zt-picker-dot {
        width: 10px;
        height: 10px;
        border-radius: 50%;
        background: #06b6d4;
        box-shadow: 0 0 0 4px rgba(6, 182, 212, 0.25);
      }
      .zt-guide-h, .zt-guide-v {
        position: fixed;
        background: rgba(99, 102, 241, 0.85);
        pointer-events: none;
      }
      .zt-guide-h { left: 0; right: 0; height: 1px; top: -10px; }
      .zt-guide-v { top: 0; bottom: 0; width: 1px; left: -10px; }
      .zt-highlight-box {
        position: fixed;
        border: 2px solid #06b6d4;
        background: rgba(6, 182, 212, 0.14);
        border-radius: 4px;
        pointer-events: none;
        display: none;
      }
      .zt-picker-badge {
        position: fixed;
        background: rgba(15, 23, 42, 0.94);
        color: #e2e8f0;
        border: 1px solid rgba(148, 163, 184, 0.35);
        border-radius: 8px;
        padding: 5px 9px;
        font-size: 11px;
        line-height: 1.35;
        pointer-events: none;
        max-width: 280px;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        display: none;
      }
      .zt-picker-badge strong { color: #38bdf8; font-family: ui-monospace, SFMono-Regular, monospace; }
    `;
    shadowRoot.appendChild(style);

    cursorEl = document.createElement('div');
    cursorEl.className = 'zt-cursor';
    cursorEl.innerHTML = `<svg viewBox="0 0 24 24" width="24" height="24" xmlns="http://www.w3.org/2000/svg">
      <path d="M4 2 L19 13 L12.2 14 L15.5 21 L12.8 22.2 L9.5 15.2 L4.5 19.6 Z" fill="#4F46E5" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/>
    </svg>`;
    shadowRoot.appendChild(cursorEl);

    toastEl = document.createElement('div');
    toastEl.className = 'zt-toast';
    shadowRoot.appendChild(toastEl);

    pickerEl = document.createElement('div');
    pickerEl.className = 'zt-picker';

    const banner = document.createElement('div');
    banner.className = 'zt-picker-banner';
    const dot = document.createElement('span');
    dot.className = 'zt-picker-dot';
    const bannerText = document.createElement('span');
    bannerText.className = 'zt-picker-banner-text';
    banner.appendChild(dot);
    banner.appendChild(bannerText);
    pickerEl.appendChild(banner);

    pickerHLine = document.createElement('div');
    pickerHLine.className = 'zt-guide-h';
    pickerVLine = document.createElement('div');
    pickerVLine.className = 'zt-guide-v';
    pickerBox = document.createElement('div');
    pickerBox.className = 'zt-highlight-box';
    pickerBadge = document.createElement('div');
    pickerBadge.className = 'zt-picker-badge';

    pickerEl.appendChild(pickerHLine);
    pickerEl.appendChild(pickerVLine);
    pickerEl.appendChild(pickerBox);
    pickerEl.appendChild(pickerBadge);
    shadowRoot.appendChild(pickerEl);

    (document.documentElement || document.body).appendChild(host);
    return shadowRoot;
  }

  function showToast(text, lang = 'en') {
    ensureOverlay();
    toastEl.textContent = `ZolTool • ${text}`;
    toastEl.style.direction = lang === 'ar' ? 'rtl' : 'ltr';
    toastEl.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastEl?.classList.remove('visible');
    }, 2200);
  }

  function clamp(value, min, max) {
    return Math.min(Math.max(value, min), max);
  }

  function positionCursor(x, y, smooth = false) {
    ensureOverlay();
    cursorX = clamp(Math.round(x), 0, Math.max(0, window.innerWidth - 1));
    cursorY = clamp(Math.round(y), 0, Math.max(0, window.innerHeight - 1));
    cursorEl.classList.toggle('smooth', smooth);
    cursorEl.style.transform = `translate3d(${cursorX}px, ${cursorY}px, 0)`;
    cursorEl.classList.add('visible');
    clearTimeout(cursorHideTimer);
    cursorHideTimer = setTimeout(() => {
      cursorEl?.classList.remove('visible');
    }, 8000);
  }

  function showRipple(x, y, variant = 'left') {
    ensureOverlay();
    const ripple = document.createElement('div');
    ripple.className = `zt-ripple ${variant}`;
    ripple.style.left = `${x}px`;
    ripple.style.top = `${y}px`;
    shadowRoot.appendChild(ripple);
    setTimeout(() => ripple.remove(), 460);
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function toAsciiDigits(str) {
    return String(str || '')
      .replace(/[\u0660-\u0669]/g, (c) => String(c.charCodeAt(0) - 0x0660))
      .replace(/[\u06F0-\u06F9]/g, (c) => String(c.charCodeAt(0) - 0x06F0));
  }

  function normalizePhoneNumber(raw, countryCode = '249') {
    const cc = String(countryCode || '249').replace(/[^\d]/g, '');
    const cleaned = toAsciiDigits(raw)
      .replace(/[\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, '')
      .trim();

    if (!cleaned) return '';

    const hasPlus = cleaned.startsWith('+');
    let digits = cleaned.replace(/[^\d]/g, '');
    if (digits.length < 7) return '';

    if (cc) {
      if (hasPlus && digits.startsWith(cc)) {
        digits = digits.slice(cc.length);
        return digits.startsWith('0') ? digits : `0${digits}`;
      }
      if (digits.startsWith(`00${cc}`)) {
        digits = digits.slice(cc.length + 2);
        return digits.startsWith('0') ? digits : `0${digits}`;
      }
      if (digits.startsWith(cc) && digits.length >= cc.length + 8 && digits.length <= cc.length + 11) {
        digits = digits.slice(cc.length);
        return digits.startsWith('0') ? digits : `0${digits}`;
      }
    }

    return hasPlus ? `+${digits}` : digits;
  }

  function queryAllDeep(selector, root = document) {
    const results = [];
    try {
      results.push(...root.querySelectorAll(selector));
    } catch {
      return results;
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let node;
    while ((node = walker.nextNode())) {
      if (node.shadowRoot && node.id !== HOST_ID) {
        results.push(...queryAllDeep(selector, node.shadowRoot));
      }
    }
    return results;
  }

  function isElementVisible(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function extractCandidateFromElement(el) {
    if (!el) return '';
    if (typeof el.value === 'string' && el.value.trim()) return el.value.trim();
    const href = el.getAttribute?.('href') || '';
    if (href.toLowerCase().startsWith('tel:')) return href.slice(4).trim();
    for (const attr of ['data-phone', 'data-caller', 'data-number']) {
      const val = el.getAttribute?.(attr);
      if (val && val.trim()) return val.trim();
    }
    return (el.innerText || el.textContent || '').trim();
  }

  const PHONE_REGEX = /(?:\+|00)?[\d\u0660-\u0669\u06F0-\u06F9][\d\u0660-\u0669\u06F0-\u06F9\s().-]{6,18}[\d\u0660-\u0669\u06F0-\u06F9]/g;

  function findFirstPhoneInText(text, countryCode) {
    if (!text) return null;
    const matches = String(text).match(PHONE_REGEX);
    if (!matches) return null;
    for (const match of matches) {
      const normalized = normalizePhoneNumber(match, countryCode);
      if (normalized && normalized.replace(/[^\d]/g, '').length >= 8) {
        return { raw: match.trim(), normalized };
      }
    }
    return null;
  }

  function extractPhoneNumber(selector, countryCode) {
    if (selector && selector.trim()) {
      const elements = queryAllDeep(selector.trim());
      for (const el of elements) {
        const text = extractCandidateFromElement(el);
        const found = findFirstPhoneInText(text, countryCode);
        if (found) return found;
      }
    }

    const selection = window.getSelection?.()?.toString?.() || '';
    if (selection.trim()) {
      const found = findFirstPhoneInText(selection, countryCode);
      if (found) return found;
    }

    const commonSelectors = [
      'a[href^="tel:"]',
      '[data-phone]',
      '[data-caller]',
      '[data-testid*="phone" i]',
      '[data-testid*="caller" i]',
      '.caller-number',
      '.caller-id',
      '.phone-number',
      '.customer-phone',
      '.ani',
      'input[type="tel"]',
    ];
    for (const sel of commonSelectors) {
      const elements = queryAllDeep(sel).filter(isElementVisible);
      for (const el of elements) {
        const found = findFirstPhoneInText(extractCandidateFromElement(el), countryCode);
        if (found) return found;
      }
    }

    const bodyText = document.body?.innerText || '';
    return findFirstPhoneInText(bodyText.slice(0, 50_000), countryCode);
  }

  async function copyTextToClipboard(text) {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {
      // Fallback to execCommand below (e.g. unfocused tab or insecure context).
    }
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0;';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return Boolean(ok);
    } catch {
      return false;
    }
  }

  function setNativeValue(element, value) {
    const proto = element instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
    if (descriptor && typeof descriptor.set === 'function') {
      descriptor.set.call(element, value);
    } else {
      element.value = value;
    }
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function insertTextIntoElement(el, text) {
    if (!el) return false;
    el.focus?.();
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      setNativeValue(el, text);
      return true;
    }
    if (el.isContentEditable) {
      document.execCommand('insertText', false, text);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      return true;
    }
    return false;
  }

  function performCrmSearch(query, customSelector, autoSubmit) {
    const candidateSelectors = [];
    if (customSelector && customSelector.trim()) {
      candidateSelectors.push(customSelector.trim());
    }
    candidateSelectors.push(
      'input[type="search"]',
      'input[role="searchbox"]',
      'input[aria-label*="search" i]',
      'input[aria-label*="phone" i]',
      'input[aria-label*="بحث" i]',
      'input[aria-label*="هاتف" i]',
      'input[aria-label*="رقم" i]',
      'input[placeholder*="search" i]',
      'input[placeholder*="phone" i]',
      'input[placeholder*="customer" i]',
      'input[placeholder*="بحث" i]',
      'input[placeholder*="هاتف" i]',
      'input[placeholder*="رقم" i]',
      'input[name*="search" i]',
      'input[name*="query" i]',
      'input[name*="phone" i]',
      'input[id*="search" i]',
      'input[type="tel"]',
      'input[type="text"]',
    );

    let input = null;
    for (const sel of candidateSelectors) {
      const found = queryAllDeep(sel).find((el) => isElementVisible(el) && !el.disabled && !el.readOnly);
      if (found) {
        input = found;
        break;
      }
    }

    if (!input) {
      return { ok: false, error: 'Search input field not found on Details/CRM tab' };
    }

    input.scrollIntoView({ behavior: 'instant', block: 'center' });
    input.focus();
    setNativeValue(input, query);

    const rect = input.getBoundingClientRect();
    showRipple(rect.left + rect.width / 2, rect.top + rect.height / 2, 'double');

    if (autoSubmit) {
      const keyOpts = { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true };
      input.dispatchEvent(new KeyboardEvent('keydown', keyOpts));
      input.dispatchEvent(new KeyboardEvent('keypress', keyOpts));
      input.dispatchEvent(new KeyboardEvent('keyup', keyOpts));

      const form = input.closest('form');
      if (form) {
        if (typeof form.requestSubmit === 'function') {
          try {
            form.requestSubmit();
          } catch {
            form.submit?.();
          }
        } else {
          form.submit?.();
        }
      }
    }

    return { ok: true, selector: buildCssSelector(input) };
  }

  function resolveTargetPoint(x, y, selector) {
    if (selector && selector.trim()) {
      const el = queryAllDeep(selector.trim()).find(isElementVisible);
      if (el) {
        el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'center' });
        const rect = el.getBoundingClientRect();
        return {
          x: Math.round(rect.left + rect.width / 2),
          y: Math.round(rect.top + rect.height / 2),
          element: el,
        };
      }
    }
    const targetX = clamp(Math.round(typeof x === 'number' ? x : cursorX), 0, Math.max(0, window.innerWidth - 1));
    const targetY = clamp(Math.round(typeof y === 'number' ? y : cursorY), 0, Math.max(0, window.innerHeight - 1));
    const element = document.elementFromPoint(targetX, targetY) || document.body;
    return { x: targetX, y: targetY, element };
  }

  function dispatchClickSequence(el, x, y, button = 0, detail = 1) {
    if (!el) return;
    const buttonsDown = button === 2 ? 2 : 1;
    const pointerCommon = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX: x,
      clientY: y,
      screenX: x + window.screenX,
      screenY: y + window.screenY,
      pointerId: 1,
      pointerType: 'mouse',
      isPrimary: true,
      button,
      detail,
    };
    const mouseCommon = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX: x,
      clientY: y,
      screenX: x + window.screenX,
      screenY: y + window.screenY,
      button,
      detail,
    };

    el.dispatchEvent(new PointerEvent('pointerover', { ...pointerCommon, buttons: 0 }));
    el.dispatchEvent(new MouseEvent('mouseover', { ...mouseCommon, buttons: 0 }));
    el.dispatchEvent(new PointerEvent('pointermove', { ...pointerCommon, buttons: 0 }));
    el.dispatchEvent(new MouseEvent('mousemove', { ...mouseCommon, buttons: 0 }));
    el.dispatchEvent(new PointerEvent('pointerdown', { ...pointerCommon, buttons: buttonsDown }));
    el.dispatchEvent(new MouseEvent('mousedown', { ...mouseCommon, buttons: buttonsDown }));

    if (typeof el.focus === 'function' && (el.tabIndex >= 0 || ['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON', 'A'].includes(el.tagName) || el.isContentEditable)) {
      el.focus({ preventScroll: true });
    }

    el.dispatchEvent(new PointerEvent('pointerup', { ...pointerCommon, buttons: 0 }));
    el.dispatchEvent(new MouseEvent('mouseup', { ...mouseCommon, buttons: 0 }));

    if (button === 0) {
      el.dispatchEvent(new MouseEvent('click', { ...mouseCommon, buttons: 0 }));
    } else if (button === 2) {
      el.dispatchEvent(new MouseEvent('contextmenu', { ...mouseCommon, buttons: 0 }));
    }
  }

  async function performClick({ x, y, selector, button = 'left', doubleClick = false, smooth = false }) {
    const resolved = resolveTargetPoint(x, y, selector);
    positionCursor(resolved.x, resolved.y, smooth);
    if (smooth) {
      await sleep(160);
    }
    const btnCode = button === 'right' ? 2 : 0;
    const variant = doubleClick ? 'double' : (btnCode === 2 ? 'right' : 'left');
    showRipple(resolved.x, resolved.y, variant);

    const target = document.elementFromPoint(resolved.x, resolved.y) || resolved.element || document.body;
    dispatchClickSequence(target, resolved.x, resolved.y, btnCode, 1);

    if (doubleClick && btnCode === 0) {
      await sleep(55);
      dispatchClickSequence(target, resolved.x, resolved.y, 0, 2);
      target.dispatchEvent(new MouseEvent('dblclick', {
        bubbles: true,
        cancelable: true,
        composed: true,
        view: window,
        clientX: resolved.x,
        clientY: resolved.y,
        button: 0,
        detail: 2,
      }));
      showRipple(resolved.x, resolved.y, 'double');
    }
    return { ok: true, x: resolved.x, y: resolved.y };
  }

  function findScrollableAncestor(startEl) {
    let el = startEl;
    while (el && el !== document.body && el !== document.documentElement) {
      const style = window.getComputedStyle(el);
      const canY = /(auto|scroll|overlay)/.test(style.overflowY) && el.scrollHeight > el.clientHeight;
      const canX = /(auto|scroll|overlay)/.test(style.overflowX) && el.scrollWidth > el.clientWidth;
      if (canY || canX) {
        return el;
      }
      el = el.parentElement;
    }
    return null;
  }

  function performScroll(dx, dy) {
    const deltaX = Number(dx) || 0;
    const deltaY = Number(dy) || 0;
    const target = document.elementFromPoint(cursorX, cursorY) || document.body;
    target?.dispatchEvent(new WheelEvent('wheel', {
      deltaX,
      deltaY,
      deltaMode: 0,
      clientX: cursorX,
      clientY: cursorY,
      bubbles: true,
      cancelable: true,
    }));
    const scrollable = findScrollableAncestor(target);
    if (scrollable) {
      scrollable.scrollBy({ left: deltaX, top: deltaY, behavior: 'auto' });
    } else {
      window.scrollBy({ left: deltaX, top: deltaY, behavior: 'auto' });
    }
    return { ok: true };
  }

  async function executeSingleStep(step, lastCopiedPhone) {
    const type = String(step.type || 'CLICK').toUpperCase();
    switch (type) {
      case 'CLICK':
        return performClick({ x: step.x, y: step.y, selector: step.selector, button: 'left', smooth: true });
      case 'DOUBLE_CLICK':
        return performClick({ x: step.x, y: step.y, selector: step.selector, button: 'left', doubleClick: true, smooth: true });
      case 'RIGHT_CLICK':
        return performClick({ x: step.x, y: step.y, selector: step.selector, button: 'right', smooth: true });
      case 'SCROLL':
        return performScroll(step.scrollDx ?? step.dx ?? 0, step.scrollDy ?? step.dy ?? 300);
      case 'PASTE_CLIPBOARD': {
        if (step.selector || (typeof step.x === 'number' && typeof step.y === 'number' && (step.x > 0 || step.y > 0))) {
          await performClick({ x: step.x, y: step.y, selector: step.selector, smooth: true });
        }
        let text = String(step.text || '');
        if (!text && navigator.clipboard?.readText) {
          try {
            text = await navigator.clipboard.readText();
          } catch {
            // Fallback below.
          }
        }
        if (!text && lastCopiedPhone) {
          text = String(lastCopiedPhone);
        }
        const target = (step.selector ? queryAllDeep(step.selector)[0] : null) || document.activeElement;
        if (!insertTextIntoElement(target, text)) {
          return { ok: false, error: 'No focused editable field to paste into' };
        }
        return { ok: true };
      }
      case 'TYPE_TEXT': {
        if (step.selector || (typeof step.x === 'number' && typeof step.y === 'number' && (step.x > 0 || step.y > 0))) {
          await performClick({ x: step.x, y: step.y, selector: step.selector, smooth: true });
        }
        const target = (step.selector ? queryAllDeep(step.selector)[0] : null) || document.activeElement;
        if (!insertTextIntoElement(target, String(step.text || ''))) {
          return { ok: false, error: 'No focused editable field to type into' };
        }
        return { ok: true };
      }
      default:
        return { ok: false, error: `Unsupported step type: ${type}` };
    }
  }

  function buildCssSelector(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return '';
    if (el.id && document.querySelectorAll(`#${CSS.escape(el.id)}`).length === 1) {
      return `#${CSS.escape(el.id)}`;
    }
    const testId = el.getAttribute('data-testid');
    if (testId) {
      const sel = `[data-testid="${CSS.escape(testId)}"]`;
      if (document.querySelectorAll(sel).length === 1) return sel;
    }
    const name = el.getAttribute('name');
    if (name) {
      const sel = `${el.tagName.toLowerCase()}[name="${CSS.escape(name)}"]`;
      if (document.querySelectorAll(sel).length === 1) return sel;
    }

    const parts = [];
    let current = el;
    let depth = 0;
    while (current && current.nodeType === Node.ELEMENT_NODE && current !== document.body && depth < 4) {
      let part = current.tagName.toLowerCase();
      const classes = Array.from(current.classList || [])
        .filter((c) => c && c.length < 32 && !/^(hover|active|focus|ng-|js-)/i.test(c))
        .slice(0, 2);
      if (classes.length > 0) {
        part += classes.map((c) => `.${CSS.escape(c)}`).join('');
      }
      const parent = current.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter((c) => c.tagName === current.tagName);
        if (siblings.length > 1) {
          part += `:nth-of-type(${siblings.indexOf(current) + 1})`;
        }
      }
      parts.unshift(part);
      const candidate = parts.join(' > ');
      try {
        if (document.querySelectorAll(candidate).length === 1) {
          return candidate;
        }
      } catch {
        break;
      }
      current = parent;
      depth += 1;
    }
    return parts.join(' > ');
  }

  function stopCoordinatePicker() {
    if (pickerCleanup) {
      pickerCleanup();
      pickerCleanup = null;
    }
  }

  function startCoordinatePicker({ requestId, stepIndex, lang }) {
    stopCoordinatePicker();
    ensureOverlay();

    const bannerText = pickerEl.querySelector('.zt-picker-banner-text');
    bannerText.textContent = lang === 'ar'
      ? 'انقر على أي عنصر لالتقاط الإحداثيات • اضغط ESC للإلغاء'
      : 'Click any point to pick coordinates • Press ESC to cancel';
    pickerEl.querySelector('.zt-picker-banner').style.direction = lang === 'ar' ? 'rtl' : 'ltr';
    pickerEl.classList.add('active');

    function getUnderlyingElement(x, y) {
      pickerEl.style.pointerEvents = 'none';
      const el = document.elementFromPoint(x, y);
      pickerEl.style.pointerEvents = 'auto';
      return el;
    }

    const onMove = (e) => {
      const x = Math.round(e.clientX);
      const y = Math.round(e.clientY);
      pickerHLine.style.top = `${y}px`;
      pickerVLine.style.left = `${x}px`;

      const el = getUnderlyingElement(x, y);
      const sel = el && el.id !== HOST_ID ? buildCssSelector(el) : '';
      if (el && el !== document.documentElement && el !== document.body && el.id !== HOST_ID) {
        const rect = el.getBoundingClientRect();
        pickerBox.style.display = 'block';
        pickerBox.style.left = `${rect.left}px`;
        pickerBox.style.top = `${rect.top}px`;
        pickerBox.style.width = `${rect.width}px`;
        pickerBox.style.height = `${rect.height}px`;
      } else {
        pickerBox.style.display = 'none';
      }

      pickerBadge.style.display = 'block';
      pickerBadge.textContent = '';
      const coordsStrong = document.createElement('strong');
      coordsStrong.textContent = `(${x}, ${y})`;
      pickerBadge.appendChild(coordsStrong);
      if (sel) {
        pickerBadge.appendChild(document.createTextNode(`  ${sel}`));
      }
      const bx = x + 16 + 240 > window.innerWidth ? Math.max(8, x - 240) : x + 16;
      const by = y + 16 + 44 > window.innerHeight ? Math.max(8, y - 44) : y + 16;
      pickerBadge.style.left = `${bx}px`;
      pickerBadge.style.top = `${by}px`;
    };

    const onClick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();

      const x = Math.round(e.clientX);
      const y = Math.round(e.clientY);
      const el = getUnderlyingElement(x, y);
      const selector = el && el.id !== HOST_ID ? buildCssSelector(el) : '';
      const tagName = el ? el.tagName.toLowerCase() : '';
      const textPreview = (el?.innerText || el?.getAttribute?.('aria-label') || '').trim().slice(0, 48);

      stopCoordinatePicker();
      showRipple(x, y, 'double');
      showToast(lang === 'ar' ? `تم التقاط (${x}, ${y})` : `Picked (${x}, ${y})`, lang);

      chrome.runtime.sendMessage({
        type: 'COORDINATE_PICKED',
        x,
        y,
        viewportWidth: window.innerWidth,
        viewportHeight: window.innerHeight,
        selector,
        tagName,
        textPreview,
        requestId,
        stepIndex,
      }).catch(() => {});
    };

    const blockEvent = (e) => {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
    };

    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        stopCoordinatePicker();
        chrome.runtime.sendMessage({
          type: 'PICKER_CANCELLED',
          reason: 'ESC',
          requestId,
          stepIndex,
        }).catch(() => {});
      }
    };

    pickerEl.addEventListener('mousemove', onMove, true);
    pickerEl.addEventListener('mousedown', blockEvent, true);
    pickerEl.addEventListener('pointerdown', blockEvent, true);
    pickerEl.addEventListener('click', onClick, true);
    window.addEventListener('keydown', onKeyDown, true);

    pickerCleanup = () => {
      pickerEl.removeEventListener('mousemove', onMove, true);
      pickerEl.removeEventListener('mousedown', blockEvent, true);
      pickerEl.removeEventListener('pointerdown', blockEvent, true);
      pickerEl.removeEventListener('click', onClick, true);
      window.removeEventListener('keydown', onKeyDown, true);
      pickerEl.classList.remove('active');
      pickerBox.style.display = 'none';
      pickerBadge.style.display = 'none';
    };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    (async () => {
      switch (msg?.type) {
        case 'EXTRACT_AND_COPY_PHONE': {
          const found = extractPhoneNumber(msg.selector, msg.countryCode || '249');
          if (!found) {
            showToast(msg.lang === 'ar' ? 'لم يتم العثور على رقم هاتف' : 'No phone number found', msg.lang);
            return { ok: false, error: 'No phone number found' };
          }
          const copied = await copyTextToClipboard(found.normalized);
          showToast(
            msg.lang === 'ar' ? `تم النسخ: ${found.normalized}` : `Copied: ${found.normalized}`,
            msg.lang,
          );
          return { ok: true, phone: found.normalized, rawPhone: found.raw, copied };
        }

        case 'SEARCH_CRM': {
          const res = performCrmSearch(String(msg.query || ''), msg.selector, msg.autoSubmit !== false);
          if (res.ok) {
            showToast(msg.lang === 'ar' ? `بحث: ${msg.query}` : `Searching: ${msg.query}`, msg.lang);
          }
          return res;
        }

        case 'MOUSE_MOVE':
          positionCursor(cursorX + (Number(msg.dx) || 0), cursorY + (Number(msg.dy) || 0), false);
          return { ok: true, x: cursorX, y: cursorY };

        case 'MOUSE_CLICK':
          return performClick({
            x: msg.x,
            y: msg.y,
            button: msg.button,
            doubleClick: Boolean(msg.doubleClick),
            smooth: false,
          });

        case 'SCROLL':
          return performScroll(msg.dx, msg.dy);

        case 'TYPE_TEXT':
          return executeSingleStep({ type: 'TYPE_TEXT', text: msg.text, selector: msg.selector }, '');

        case 'EXECUTE_MACRO_STEP':
          return executeSingleStep(msg.step || {}, msg.lastCopiedPhone || '');

        case 'RUN_MACRO': {
          localMacroAborted = false;
          const steps = Array.isArray(msg.steps) ? msg.steps : [];
          for (const step of steps) {
            if (localMacroAborted) return { ok: false, aborted: true };
            const delayMs = Math.max(0, Number(step.delayMs) || 0);
            if (delayMs > 0) {
              await sleep(delayMs);
              if (localMacroAborted) return { ok: false, aborted: true };
            }
            const res = await executeSingleStep(step, msg.lastCopiedPhone || '');
            if (!res.ok) return res;
          }
          return { ok: true };
        }

        case 'STOP_MACRO':
          localMacroAborted = true;
          return { ok: true };

        case 'START_COORDINATE_PICKER':
          startCoordinatePicker({
            requestId: msg.requestId ?? null,
            stepIndex: Number(msg.stepIndex) || 0,
            lang: msg.lang || 'en',
          });
          return { ok: true };

        case 'STOP_COORDINATE_PICKER':
          stopCoordinatePicker();
          return { ok: true };

        default:
          return { ok: false, error: 'Unknown content message' };
      }
    })().then(sendResponse).catch((err) => {
      sendResponse({ ok: false, error: err?.message || 'Content error' });
    });
    return true;
  });
})();
