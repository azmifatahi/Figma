# ZolTool

**Remote Chrome control pad for contact center agents — floating non-blocking Android overlay + Chrome Extension (Manifest V3) + local PIN-paired Wi-Fi WebSocket & offline Bluetooth Classic SPP bridge.**

<div dir="rtl">

**لوحة تحكم عن بُعد لمتصفح Google Chrome لموظفي مراكز الاتصال — تطبيق أندرويد بلوحة عائمة غير حاجبة للمس + إضافة كروم (Manifest V3) + خادم جسر محلي يدعم Wi-Fi WebSocket والبلوتوث الكلاسيكي SPP بدون إنترنت مع اقتران برمز PIN.**

</div>

---

## Features | المميزات

- **Dual Connection Mode (Wi-Fi WebSocket + Offline Bluetooth Classic SPP):** Switch seamlessly between local LAN/Hotspot WebSocket and direct Bluetooth Classic SPP/RFCOMM (UUID `00001101-0000-1000-8000-00805F9B34FB`) with no Wi-Fi required. Both transports share the exact same PIN handshake, rate limiting, macro streaming, and ~30fps cursor relay.
- **Bilingual UI (AR / EN):** Instant one-tap language switch with full RTL layout mirroring for Arabic (`العربية`) and LTR for English on both the Android app (including the floating overlay) and the Chrome extension.
- **Dark, Light & System Themes:** Clean high-contrast palettes across all screens, including frosted translucent dark/light surfaces for the Android floating overlay.
- **Non-Blocking Floating Control Pad:** Uses `TYPE_APPLICATION_OVERLAY` with `FLAG_NOT_FOCUSABLE | FLAG_LAYOUT_IN_SCREEN` so touches outside the pad pass directly through to underlying phone apps. Minimizes to a draggable `48dp` bubble.
- **Built-in Contact Center Actions:**
  - `COPY_PHONE` (`نسخ الرقم`) — extracts the caller phone number from the Call Tab (CSS selector, `tel:`, selection, or regex; converts Arabic-Indic digits and normalizes `+249` / `00249` to `0` by default, configurable) and copies it to clipboard.
  - `OPEN_DETAILS` (`التفاصيل`) — switches immediately to the Customer Details / CRM tab, fills the search input (React/Vue/Angular compatible), and submits.
  - `BACK_TO_CALL` (`المكالمة`) — jumps straight back to the active Call Tab.
- **Mini Virtual Touchpad / Mouse:** Smooth `~30fps` cursor drag, single tap for left click, double tap for right click, dedicated `L` / `R` buttons, and two-finger drag for scrolling.
- **Custom Buttons & Multi-Step Timed Click Macros:**
  - Create, edit, reorder, duplicate, and delete unlimited buttons in the Android app and pin them to the floating overlay with custom colors.
  - Supports single actions or sequential multi-step macros (`CLICK`, `DOUBLE_CLICK`, `RIGHT_CLICK`, `PASTE_CLIPBOARD`, `SCROLL`, `TYPE_TEXT`, `COPY_PHONE`, `OPEN_DETAILS`, `BACK_TO_CALL`) with configurable per-step delays (in seconds).
  - **Live "Pick on Laptop" Coordinate Picker:** Activates a fullscreen crosshair overlay on the active Chrome tab; one click sends exact `(X, Y)` coordinates and CSS selector straight back to the phone without clicking the underlying webpage.
  - Real-time smooth cursor animation, click ripple feedback, progress bar, and instant `Stop` (`إيقاف`) abort signal.
- **Security & Reliability:** Mandatory 4–6 digit PIN room handshake (plus optional global `REQUIRED_PIN` & per-IP auth rate limiting), exponential backoff auto-reconnect, heartbeat pings, and strict Manifest V3 CSP.
- **GitHub CI/CD & OTA Updates:** Automatically builds `zoltool.apk`, zips `zoltool-extension.zip`, publishes a GitHub Release, and updates `updates/version.json`. Both the Android app (via `DownloadManager` + `FileProvider`) and Chrome extension check `updates/version.json` for new versions.

---

## Repository Structure | هيكل المشروع

```text
.
├── .github/workflows/build-and-release.yml   # Auto-build APK, zip extension, update version.json & publish Release
├── bridge-server/                            # Node.js WebSocket + Bluetooth SPP relay (PIN pairing + macro sync)
│   ├── .env.example
│   ├── package.json
│   ├── server.js
│   ├── bluetooth-bridge.js                   # Cross-platform Bluetooth Classic SPP/RFCOMM serial bridge
│   └── test/server.test.js
├── extension/                                # Chrome Extension (Manifest V3)
│   ├── manifest.json
│   ├── background.js
│   ├── content.js
│   ├── popup.html
│   ├── popup.css
│   ├── popup.js
│   ├── i18n.js
│   └── icons/                                # icon.svg, icon16.png, icon48.png, icon128.png
├── android-app/                              # Native Android App (Kotlin, Gradle)
│   ├── build.gradle
│   ├── settings.gradle
│   ├── gradle.properties
│   ├── gradle/wrapper/gradle-wrapper.properties
│   └── app/
│       ├── build.gradle
│       ├── proguard-rules.pro
│       └── src/main/
│           ├── AndroidManifest.xml
│           ├── java/com/zoltool/app/
│           │   ├── MainActivity.kt
│           │   ├── FloatingOverlayService.kt
│           │   ├── MacroEditorActivity.kt
│           │   ├── MacroModels.kt
│           │   ├── TransportClient.kt        # Unified TransportClient interface, protocol & ActiveTransport
│           │   ├── BridgeClient.kt           # Wi-Fi WebSocket transport
│           │   ├── BluetoothBridgeClient.kt  # Bluetooth Classic SPP (RFCOMM) transport
│           │   ├── ThemeAndLocaleHelper.kt
│           │   └── UpdateManager.kt
│           └── res/                          # layouts, drawables, adaptive & fallback mipmaps, xml, values*
├── updates/version.json                      # Central OTA manifest read by Android app & Chrome extension
└── README.md
```

---

## Quick Start (English)

### 1. Run the Bridge Server (on your laptop)

Use **Wi-Fi / Hotspot** (same LAN) **or offline Bluetooth Classic SPP** (no Wi-Fi or router needed). Requires **Node.js 20+**.

```bash
cd bridge-server
npm install
cp .env.example .env   # optional: configure BT_PORT or REQUIRED_PIN
npm start
```

The terminal prints your local LAN WebSocket URLs (for example `ws://192.168.1.100:8765`), Bluetooth SPP status, and exposes a JSON health page at `http://127.0.0.1:8765/`. If Bluetooth hardware or an SPP serial port is unavailable, `bridge-server` stays running smoothly on Wi-Fi WebSocket without crashing.

**Optional environment variables (`.env`):**

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `8765` | WebSocket & HTTP listening port |
| `HOST` | `0.0.0.0` | Bind address |
| `REQUIRED_PIN` | *(unset)* | Enforce a single fixed 4–6 digit PIN across all clients (both Wi-Fi & Bluetooth) |
| `BT_ENABLED` | `true` | Enable/disable the Bluetooth Classic SPP serial listener (`false` to disable) |
| `BT_PORT` | *(auto-detect)* | Explicit Bluetooth serial port (e.g. `COM5`, `/dev/rfcomm0`, `/dev/cu.Bluetooth-Incoming-Port`) |
| `BT_BAUD_RATE` | `115200` | Serial baud rate |
| `BT_SCAN_INTERVAL_MS` | `5000` | Auto-detection scan interval when `BT_PORT` is unset |

#### Offline Bluetooth Classic SPP Setup (No Wi-Fi Required)

1. **Pair your phone and laptop** normally in OS Bluetooth settings.
2. **Expose/identify the incoming Bluetooth SPP serial port** (UUID `00001101-0000-1000-8000-00805F9B34FB`):
   - **Windows 10/11:** Open *Settings → Bluetooth & devices → Devices → More Bluetooth settings → COM Ports → Add… → Incoming (device initiates the connection) → OK*. Note the created port (e.g. `COM5`) and set `BT_PORT=COM5` in `bridge-server/.env` (or let `bridge-server` auto-detect it).
   - **Linux:** Enable SPP (`sudo sdptool add SP`) and attach `/dev/rfcomm0` (e.g. `sudo rfcomm listen hci0 1 &`), then set `BT_PORT=/dev/rfcomm0` (or auto-detect). Ensure your user is in the `dialout` group.
   - **macOS:** Use `/dev/cu.Bluetooth-Incoming-Port` (auto-detected by default, or set `BT_PORT=/dev/cu.Bluetooth-Incoming-Port`).
3. Start `npm start` inside `bridge-server/`. Keep the **Chrome Extension** connected locally to `ws://127.0.0.1:8765` with your 4–6 digit PIN — the bridge automatically relays Bluetooth phone traffic directly to the Chrome Extension in the matching PIN room.
4. In the **Android app**, toggle **Bluetooth**, tap **Select Paired Laptop**, pick your laptop, enter the same **4–6 digit PIN**, and tap **Connect**.

> **Cloud / Remote Pairing:** Deploy `bridge-server/` to any Node.js host with TLS (e.g., Render, Railway, Fly.io, or an Nginx reverse proxy with WebSocket upgrade) and connect both the extension and phone via `wss://your-domain.com` with the same 4–6 digit PIN (setting `REQUIRED_PIN` is recommended for public deployments).

### 2. Install & Pair the Chrome Extension

1. Open `chrome://extensions/` in Google Chrome.
2. Enable **Developer mode** (top-right).
3. Click **Load unpacked** and select the `extension/` folder (or unzip `zoltool-extension.zip` from GitHub Releases).
4. Click the **ZolTool** toolbar icon:
   - Keep **WebSocket Bridge URL** as `ws://127.0.0.1:8765` (if the bridge runs on the same laptop).
   - Note the auto-generated **Pairing PIN** (or choose your own 4–6 digit PIN).
   - Optionally fill in **Call Tab keyword** (e.g., `softphone`), **Details/CRM Tab keyword** (e.g., `crm`), **Phone CSS selector**, and **Country code** (`249`).
   - Click **Save Settings** / **Connect**.

### 3. Install & Pair the Android App

- **Option A (GitHub Release):** Download `zoltool.apk` from the latest GitHub Release and install it on Android 8.0+ (API 26+).
- **Option B (Build locally):** Open `android-app/` in Android Studio (JDK 17, Android SDK 34), or run:
  ```bash
  cd android-app
  gradle assembleRelease
  ```
- Open **ZolTool** on your phone:
  1. Enter `ws://<LAPTOP_LAN_IP>:8765` (from the bridge server console) and the exact same **4–6 digit PIN**.
  2. Tap **Connect** — the status dot turns green once paired with Chrome.
  3. Tap **Start Floating Pad** and grant the **Display over other apps** permission.

### 4. Building Custom Buttons & Timed Macros

1. Tap **Add Macro** in the Android app.
2. Enter a button label, choose a color, and toggle **Show on Floating Overlay**.
3. Pick **Single Action** or **Multi-Step Macro**.
4. For each step, choose an action type, set the **Delay before step (seconds)**, and either type `(X, Y)` / CSS selector manually or tap **Pick on Laptop** to click directly on the target button in Chrome.
5. Tap **Test** to preview on your laptop or **Save** to store locally and sync automatically to Chrome and the floating overlay.

### 5. Automated GitHub Releases & OTA Signing

Pushing to `main`, pushing a `v*` tag (e.g., `git tag v1.1.0 && git push origin v1.1.0`), or triggering **Build and Release ZolTool** manually under the **Actions** tab will:
1. Validate JS syntax and run bridge server tests.
2. Build `zoltool.apk` with an incremented `versionCode` and `versionName`.
3. Package `zoltool-extension.zip` with the matching manifest version.
4. Update `updates/version.json` and publish a GitHub Release.

> **Important for seamless in-place OTA updates:** Android requires every APK update to be signed with the same keystore to preserve user settings and macros. Generate a keystore once:
> ```bash
> keytool -genkeypair -v -keystore zoltool-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias zoltool
> base64 -w 0 zoltool-release.jks > keystore.b64
> ```
> Then add these 4 repository secrets under **Settings → Secrets and variables → Actions**:
> - `KEYSTORE_BASE64` (contents of `keystore.b64`)
> - `KEYSTORE_PASSWORD`
> - `KEY_ALIAS` (`zoltool`)
> - `KEY_PASSWORD`
>
> *(If these secrets are not yet configured, CI falls back to the standard debug keystore so the first APK is still installable, and emits a workflow warning.)*

---

<div dir="rtl">

## دليل البدء السريع (العربية)

### ١. تشغيل خادم الجسر (على اللابتوب)

يمكنك الاتصال عبر **شبكة Wi-Fi / Hotspot** أو عبر **البلوتوث الكلاسيكي SPP بدون إنترنت أو راوتر**. يتطلب **Node.js 20** أو أحدث.

</div>

```bash
cd bridge-server
npm install
cp .env.example .env   # اختياري: لضبط BT_PORT أو REQUIRED_PIN
npm start
```

<div dir="rtl">

سيطبع الخادم عناوين الشبكة المحلية مثل `ws://192.168.1.100:8765` وحالة منفذ البلوتوث SPP، كما يمكنك فتح صفحة الحالة عبر `http://127.0.0.1:8765/`. وإذا لم يتوفر جهاز أو منفذ بلوتوث نشط، سيستمر الخادم بالعمل على Wi-Fi WebSocket دون أي توقف.

#### إعداد البلوتوث بدون إنترنت (Bluetooth Classic SPP)

1. **اقرن الهاتف باللابتوب** من إعدادات البلوتوث العادية في النظام.
2. **تفعيل/تحديد منفذ البلوتوث الوارد (SPP):**
   - **ويندوز 10/11:** افتح *الإعدادات ← البلوتوث والأجهزة ← الأجهزة ← إعدادات بلوتوث إضافية ← منافذ COM ← إضافة ← وارد (Incoming) ← موافق*. سجّل رقم المنفذ (مثل `COM5`) وضعه في `bridge-server/.env` كـ `BT_PORT=COM5` (أو اتركه للاكتشاف التلقائي).
   - **لينكس:** فعّل SPP عبر `sudo sdptool add SP` واستمع على `/dev/rfcomm0` (مثل `sudo rfcomm listen hci0 1 &`)، ثم اضبط `BT_PORT=/dev/rfcomm0` (تأكد من وجود المستخدم في مجموعة `dialout`).
   - **ماك:** استخدم `/dev/cu.Bluetooth-Incoming-Port` (يُكتشف تلقائياً، أو اضبطه عبر `BT_PORT`).
3. شغّل `npm start` داخل `bridge-server/`، واترك **إضافة كروم** متصلة محلياً بـ `ws://127.0.0.1:8765` بنفس رمز **PIN**.
4. في **تطبيق الأندرويد**، بدّل الوضع إلى **بلوتوث**، واضغط **اختيار اللابتوب المقترن**، ثم أدخل نفس رمز **PIN** واضغط **اتصال**.

*(ملاحظة: للنشر السحابي يمكنك رفع مجلد `bridge-server/` إلى أي استضافة تدعم Node.js و WebSocket عبر `wss://` مع ضبط المتغير `REQUIRED_PIN` لحماية الخادم برمز ثابت من ٤ إلى ٦ أرقام.)*

### ٢. تثبيت إضافة كروم واقترانها

1. افتح `chrome://extensions/` في متصفح Google Chrome.
2. فعّل **وضع مطوّر البرامج (Developer mode)**.
3. اضغط على **تحميل إضافة غير مضغوطة (Load unpacked)** واختر مجلد `extension/` (أو فك ضغط `zoltool-extension.zip` من قسم الإصدارات على GitHub).
4. افتح أيقونة **ZolTool**:
   - اترك **رابط خادم WebSocket** كما هو `ws://127.0.0.1:8765` إذا كان الجسر يعمل على نفس اللابتوب.
   - انسخ **رمز الاقتران PIN** المُولّد تلقائياً (أو أدخل أي رمز من ٤ إلى ٦ أرقام).
   - أدخل اختيارياً الكلمة المفتاحية لتبويب المكالمة وتبويب التفاصيل/CRM ومُحدّد CSS لرقم الهاتف ورمز الدولة (`249`).
   - اضغط **حفظ الإعدادات** ثم **اتصال**.

### ٣. تثبيت تطبيق الأندرويد واقترانه

- حمّل ملف `zoltool.apk` من أحدث إصدار في **GitHub Releases** وثبّته على جهاز أندرويد 8.0 أو أحدث (أو افتح مجلد `android-app/` في Android Studio لبنائه محلياً).
- افتح تطبيق **ZolTool** على الهاتف:
  1. أدخل عنوان الجسر `ws://<IP_اللابتوب>:8765` ونفس **رمز PIN** المكوّن من ٤ إلى ٦ أرقام.
  2. اضغط **اتصال** — ستتحول نقطة الحالة إلى الأخضر عند الاقتران مع كروم.
  3. اضغط **تشغيل اللوحة العائمة** وامنح إذن **الظهور فوق التطبيقات الأخرى**.

### ٤. إنشاء الأزرار المخصصة والماكرو متعددة الخطوات

1. اضغط **إضافة ماكرو** في تطبيق الأندرويد.
2. اكتب اسم الزر واختر لونه وفعّل خيار **إظهار في اللوحة العائمة**.
3. اختر **إجراء واحد** أو **ماكرو متعدد الخطوات**.
4. لكل خطوة، حدد نوع الإجراء، وزمن **التأخير قبل الخطوة (بالثواني)**، ثم أدخل الإحداثيات `(X, Y)` يدوياً أو اضغط **التقاط من اللابتوب** للنقر مباشرة على العنصر المطلوب في كروم.
5. اضغط **تجربة** للمعاينة أو **حفظ** للمزامنة الفورية مع اللوحة العائمة وإضافة كروم.

### ٥. الإصدارات التلقائية والتحديث عبر الهواء (OTA)

عند كل دفع (Push) إلى فرع `main` أو إنشاء وسم يبدأ بـ `v` (مثل `v1.1.0`) أو التشغيل اليدوي من تبويب **Actions**، يقوم GitHub Actions تلقائياً بما يلي:
1. فحص شيفرة JavaScript وتشغيل اختبارات خادم الجسر.
2. بناء ملف `zoltool.apk` وتحديث رقم الإصدار (`versionCode` و `versionName`).
3. ضغط مجلد الإضافة في `zoltool-extension.zip`.
4. تحديث `updates/version.json` ونشر إصدار جديد على GitHub.

لضمان التحديث المباشر في التطبيق دون فقدان الإعدادات أو الماكرو، أضف أسرار التوقيع الأربعة في إعدادات المستودع (**Settings → Secrets and variables → Actions**):
`KEYSTORE_BASE64` و `KEYSTORE_PASSWORD` و `KEY_ALIAS` و `KEY_PASSWORD`.

</div>
