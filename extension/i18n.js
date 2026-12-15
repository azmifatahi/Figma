(function initZolToolI18n(global) {
  'use strict';

  const translations = {
    en: {
      appName: 'ZolTool',
      appSubtitle: 'Remote Control Bridge',
      langToggle: 'عربي',
      langToggleTitle: 'Switch to Arabic',
      themeSystem: 'Theme: System',
      themeDark: 'Theme: Dark',
      themeLight: 'Theme: Light',
      statusDisconnected: 'Disconnected',
      statusConnecting: 'Connecting...',
      statusAuthenticating: 'Verifying PIN...',
      statusWaitingPhone: 'Connected • Waiting for phone',
      statusPaired: 'Paired • {count} phone(s)',
      statusError: 'Connection error',
      statusAuthError: 'Invalid PIN',
      btnConnect: 'Connect',
      btnDisconnect: 'Disconnect',
      btnSave: 'Save Settings',
      btnSaved: 'Saved',
      btnPickPoint: 'Pick Point on Page',
      btnCancelPick: 'Cancel Picking',
      btnCopy: 'Copy',
      btnCopied: 'Copied',
      btnRegeneratePin: 'Generate new PIN',
      btnCheckUpdates: 'Check for Updates',
      btnChecking: 'Checking...',
      btnDownloadUpdate: 'Download ZIP',
      btnViewRelease: 'View Release',
      btnStopMacro: 'Stop',
      btnRun: 'Run',
      sectionConnection: 'Bridge & Pairing',
      sectionCrm: 'Contact Center & CRM',
      sectionMacros: 'Synced Macros',
      labelBridgeUrl: 'WebSocket Bridge URL',
      placeholderBridgeUrl: 'ws://127.0.0.1:8765',
      hintBridgeUrl: 'Use ws://127.0.0.1:8765 when running bridge on this laptop, or wss:// for cloud.',
      labelPin: 'Pairing PIN (4–6 digits)',
      placeholderPin: 'e.g. 4829',
      labelAutoConnect: 'Auto-connect on startup',
      labelCallKeyword: 'Call Tab URL / Title Keyword',
      placeholderCallKeyword: 'e.g. softphone, call, genesys',
      labelDetailsKeyword: 'Details / CRM Tab Keyword',
      placeholderDetailsKeyword: 'e.g. crm, customer, zendesk',
      labelPhoneSelector: 'Phone Number CSS Selector (optional)',
      placeholderPhoneSelector: 'e.g. .caller-number, #ani',
      labelSearchSelector: 'CRM Search Input Selector (optional)',
      placeholderSearchSelector: 'e.g. input[type="search"]',
      labelCountryCode: 'Country Code to Normalize to 0',
      placeholderCountryCode: '249',
      labelAutoSubmit: 'Auto-submit CRM search',
      lastPickedLabel: 'Last picked point',
      lastPhoneLabel: 'Last copied phone',
      macroRunning: 'Running: {name} ({step}/{total})',
      macrosEmpty: 'No custom macros synced yet. Create buttons & timed macros in the ZolTool Android app and they will appear here automatically.',
      macroStepsCount: '{count} step(s)',
      macroSingleAction: 'Single action',
      updateAvailableTitle: 'Update Available: v{version}',
      updateUpToDate: 'Up to date (v{version})',
      updateCheckFailed: 'Could not check updates',
      versionLabel: 'Version v{version}',
      errInvalidUrl: 'Bridge URL must start with ws:// or wss://',
      errInvalidPin: 'PIN must be 4 to 6 numeric digits',
      errRestrictedTab: 'Cannot run on Chrome internal pages (chrome:// or Web Store). Open a regular website tab.',
      toastSaved: 'Settings saved',
      toastPickerStarted: 'Click any point on the active page (ESC to cancel)',
      toastCopiedCoords: 'Copied ({x}, {y})',
      toastCopiedPin: 'PIN copied',
      toastMacroStopped: 'Macro stopped',
      toastActionSent: 'Command executed',
      quickCopyPhone: 'Copy Phone',
      quickOpenDetails: 'Open Details',
      quickBackCall: 'Call Tab',
    },
    ar: {
      appName: 'ZolTool',
      appSubtitle: 'جسر التحكم عن بُعد',
      langToggle: 'EN',
      langToggleTitle: 'التبديل إلى الإنجليزية',
      themeSystem: 'المظهر: تلقائي',
      themeDark: 'المظهر: داكن',
      themeLight: 'المظهر: فاتح',
      statusDisconnected: 'غير متصل',
      statusConnecting: 'جارٍ الاتصال...',
      statusAuthenticating: 'جارٍ التحقق من الرمز...',
      statusWaitingPhone: 'متصل • بانتظار الهاتف',
      statusPaired: 'مقترن • {count} هاتف',
      statusError: 'خطأ في الاتصال',
      statusAuthError: 'رمز PIN غير صحيح',
      btnConnect: 'اتصال',
      btnDisconnect: 'قطع الاتصال',
      btnSave: 'حفظ الإعدادات',
      btnSaved: 'تم الحفظ',
      btnPickPoint: 'التقاط نقطة من الصفحة',
      btnCancelPick: 'إلغاء الالتقاط',
      btnCopy: 'نسخ',
      btnCopied: 'تم النسخ',
      btnRegeneratePin: 'توليد رمز PIN جديد',
      btnCheckUpdates: 'التحقق من التحديثات',
      btnChecking: 'جارٍ الفحص...',
      btnDownloadUpdate: 'تحميل الإضافة ZIP',
      btnViewRelease: 'عرض الإصدار',
      btnStopMacro: 'إيقاف',
      btnRun: 'تشغيل',
      sectionConnection: 'الجسر والاقتران',
      sectionCrm: 'مركز الاتصال والـ CRM',
      sectionMacros: 'الماكرو المتزامنة',
      labelBridgeUrl: 'رابط خادم WebSocket',
      placeholderBridgeUrl: 'ws://127.0.0.1:8765',
      hintBridgeUrl: 'استخدم ws://127.0.0.1:8765 عند تشغيل الجسر على نفس اللابتوب، أو wss:// للسحابة.',
      labelPin: 'رمز الاقتران PIN (٤–٦ أرقام)',
      placeholderPin: 'مثال: 4829',
      labelAutoConnect: 'اتصال تلقائي عند التشغيل',
      labelCallKeyword: 'كلمة مفتاحية لتبويب المكالمة',
      placeholderCallKeyword: 'مثال: softphone, call, genesys',
      labelDetailsKeyword: 'كلمة مفتاحية لتبويب التفاصيل / CRM',
      placeholderDetailsKeyword: 'مثال: crm, customer, zendesk',
      labelPhoneSelector: 'مُحدّد CSS لرقم الهاتف (اختياري)',
      placeholderPhoneSelector: 'مثال: .caller-number, #ani',
      labelSearchSelector: 'مُحدّد CSS لحقل البحث (اختياري)',
      placeholderSearchSelector: 'مثال: input[type="search"]',
      labelCountryCode: 'رمز الدولة لتحويله إلى 0',
      placeholderCountryCode: '249',
      labelAutoSubmit: 'إرسال البحث تلقائياً في CRM',
      lastPickedLabel: 'آخر نقطة تم التقاطها',
      lastPhoneLabel: 'آخر رقم تم نسخه',
      macroRunning: 'جارٍ التشغيل: {name} ({step}/{total})',
      macrosEmpty: 'لا توجد ماكرو متزامنة بعد. أنشئ أزراراً وماكرو متعددة الخطوات من تطبيق ZolTool على الأندرويد وستظهر هنا تلقائياً.',
      macroStepsCount: '{count} خطوات',
      macroSingleAction: 'إجراء واحد',
      updateAvailableTitle: 'يتوفر تحديث جديد: v{version}',
      updateUpToDate: 'مُحدّث لآخر إصدار (v{version})',
      updateCheckFailed: 'تعذر التحقق من التحديثات',
      versionLabel: 'الإصدار v{version}',
      errInvalidUrl: 'يجب أن يبدأ رابط الجسر بـ ws:// أو wss://',
      errInvalidPin: 'يجب أن يتكون رمز PIN من ٤ إلى ٦ أرقام',
      errRestrictedTab: 'لا يمكن التشغيل على صفحات كروم الداخلية (chrome://). افتح موقعاً عادياً أولاً.',
      toastSaved: 'تم حفظ الإعدادات',
      toastPickerStarted: 'انقر على أي نقطة في الصفحة النشطة (ESC للإلغاء)',
      toastCopiedCoords: 'تم نسخ ({x}, {y})',
      toastCopiedPin: 'تم نسخ رمز PIN',
      toastMacroStopped: 'تم إيقاف الماكرو',
      toastActionSent: 'تم تنفيذ الأمر',
      quickCopyPhone: 'نسخ الرقم',
      quickOpenDetails: 'فتح التفاصيل',
      quickBackCall: 'تبويب المكالمة',
    },
  };

  function normalizeLang(lang) {
    return lang === 'ar' ? 'ar' : 'en';
  }

  function getDirection(lang) {
    return normalizeLang(lang) === 'ar' ? 'rtl' : 'ltr';
  }

  function t(lang, key, params) {
    const code = normalizeLang(lang);
    const dict = translations[code] || translations.en;
    let value = dict[key] ?? translations.en[key] ?? key;
    if (params && typeof params === 'object') {
      for (const [k, v] of Object.entries(params)) {
        value = value.replaceAll(`{${k}}`, String(v));
      }
    }
    return value;
  }

  function applyI18n(lang, root = document) {
    const code = normalizeLang(lang);
    const dir = getDirection(code);
    if (root === document && document.documentElement) {
      document.documentElement.lang = code;
      document.documentElement.dir = dir;
    }
    root.querySelectorAll('[data-i18n]').forEach((el) => {
      el.textContent = t(code, el.getAttribute('data-i18n'));
    });
    root.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
      el.setAttribute('placeholder', t(code, el.getAttribute('data-i18n-placeholder')));
    });
    root.querySelectorAll('[data-i18n-title]').forEach((el) => {
      el.setAttribute('title', t(code, el.getAttribute('data-i18n-title')));
    });
    root.querySelectorAll('[data-i18n-aria-label]').forEach((el) => {
      el.setAttribute('aria-label', t(code, el.getAttribute('data-i18n-aria-label')));
    });
  }

  global.ZolToolI18n = {
    translations,
    normalizeLang,
    getDirection,
    t,
    applyI18n,
  };
})(typeof globalThis !== 'undefined' ? globalThis : window);
