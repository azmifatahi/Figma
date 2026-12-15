# ZolTool v2.0.0 — Bluetooth Desktop Control & Macro Hub

**Zero-network, firewall-friendly Android ↔ Windows remote control & macro automation over Bluetooth Classic SPP/RFCOMM.**

[English](#english) | [العربية](#العربية)

---

## English

### Overview

**ZolTool v2.0.0** is a complete architectural overhaul designed to run smoothly on locked-down corporate Windows laptops (including strict enterprise firewalls such as **Symantec Endpoint Protection**):

- **Zero TCP/UDP sockets:** No `127.0.0.1` or `0.0.0.0` listeners, no local HTTP/WebSocket servers, no Wi-Fi/Hotspot requirement, and no browser extension needed.
- **Standalone Windows Desktop App (`ZolTool-Desktop.exe`):** Single-file Python 3.11 + PySide6 executable that communicates directly with your Android phone over **Bluetooth Classic SPP/RFCOMM** (UUID `00001101-0000-1000-8000-00805F9B34FB`), with an automatic **Bluetooth COM port** fallback.
- **Native OS-Level Automation:** DPI-aware Windows `user32.dll` `SendInput` controls mouse movement, left/right/double clicks, scroll, typing, hotkeys, and clipboard actions across **any** Windows application (not just Chrome).
- **Updated Android Companion App (`zoltool.apk`):** Direct Bluetooth Classic SPP pairing, 4–6 digit PIN handshake, non-blocking floating overlay pad, 48dp collapsible bubble, ~30fps mini touchpad, and live macro countdowns.

### Repository Structure

```text
.
├── desktop-app/                  # Standalone Windows Desktop App (Python 3.11 + PySide6)
│   ├── main.py                   # GUI, system tray, Bluetooth dispatcher, CLI smoke-test flags
│   ├── bluetooth_server.py       # Native AF_BLUETOOTH/RFCOMM + Windows SDP + COM fallback
│   ├── screen_automator.py       # DPI-aware Win32 SendInput automation & phone normalizer
│   ├── macro_recorder.py         # Manual Point-by-Point Picker, Live Recorder & HUD overlay
│   ├── macro_storage.py          # Atomic JSON persistence (macros.json, config.json) & LWW sync
│   ├── updater.py                # Outbound HTTPS GitHub Releases updater with SHA-256 verification
│   ├── i18n.py                   # Bilingual EN (LTR) / AR (RTL) translations & duration helpers
│   ├── assets/                   # icon.svg, icon.png, multi-size icon.ico
│   ├── build_exe.spec            # PyInstaller onefile windowed spec -> ZolTool-Desktop.exe
│   ├── requirements.txt          # Python runtime dependencies
│   └── tests/test_desktop.py     # Headless pytest unit test suite
├── android-app/                  # Kotlin Android App (minSdk 26 / targetSdk 34)
├── updates/version.json          # Dual OTA manifest (desktop + android) with SHA-256 digests
└── .github/workflows/
    └── build-and-release.yml     # CI/CD: Windows EXE + Android APK + Release + manifest update
```

### Download (GitHub Releases)

Grab the latest pre-built binaries from the **[GitHub Releases](https://github.com/azmifatahi/Figma/releases)** page:

1. **`ZolTool-Desktop.exe`** — Run directly on Windows 10/11 (no Python or admin rights required).
2. **`zoltool.apk`** — Install on Android 8.0+ (API 26+).

### Quick Setup & Bluetooth Pairing

1. **Pair in OS Settings:** On your Windows laptop, open **Settings → Bluetooth & devices** and pair your Android phone once.
2. **Launch `ZolTool-Desktop.exe`:** The app starts listening on Bluetooth Classic SPP/RFCOMM and displays a **4–6 digit pairing PIN** (regenerate anytime).
   - If your corporate Bluetooth stack blocks direct SDP/RFCOMM registration, `ZolTool Desktop` automatically switches to **Bluetooth COM port** mode (or create an incoming Bluetooth COM port in *More Bluetooth settings → COM Ports* and select it in the app).
3. **Connect from Android:**
   - Open **ZolTool**, grant Bluetooth permission, tap **Select Paired Laptop**, choose your Windows laptop, enter the **4–6 digit PIN**, and tap **Connect**.
   - Saved macros sync automatically in both directions (`SYNC_MACROS`).
4. **Start Floating Pad:** Tap **Start Floating Pad** to float the control bar over your dialer or any other app. Tap the minimize icon to shrink it into a draggable **48dp bubble**.

### Macro Recorder & Point Picker

Create multi-step timed macros from **either** the Desktop app or remotely from the Android Macro Editor:

| Mode | How It Works |
| :--- | :--- |
| **Manual Point-by-Point Picker** (`Pick Points Manually` / `Pick Points`) | Opens a full-screen semi-transparent crosshair overlay on your laptop. Click points in order to drop numbered badges (`#1`, `#2`, `#3`…). Click **Done** (or press `Enter`) to save, then edit each step's wait time in **Minutes + Seconds** (stored as millisecond-accurate `delayMs`). |
| **Live Action & Timing Recorder** (`Record Live Clicks` / `Record on Laptop`) | Records your real mouse clicks (`LEFT_CLICK`, `DOUBLE_CLICK`, `RIGHT_CLICK`) and the **exact elapsed time** between consecutive clicks until you click **Stop** (or press `Esc` / `F9`). Every step can be reviewed, reordered, and tweaked afterward. |
| **Single Point Pick** (`Pick Point on Laptop`) | Inside any Android macro step, tap **Pick Point on Laptop** and click once on your laptop screen to populate `(X, Y)` instantly. |

During execution, a subtle non-blocking **HUD** appears on your laptop (`Running Macro: Step 2/4 — Next in 15s...`) and Android mirrors the live countdown. Press **`Esc`** on the laptop or tap **Stop** on the phone to abort immediately.

### Quick Actions & Clipboard Normalization

- **Copy Num (`COPY_SELECTION`):** Sends `Ctrl+C` on Windows, normalizes Arabic-Indic/Persian digits and Sudanese/international prefixes (`+249`, `00249`, bare `249…`) into local `0…` format, updates the clipboard, and sends the result back to Android (`COPY_SUCCESS`). Non-phone text is left untouched.
- **Paste (`PASTE_TEXT`):** Sends `Ctrl+V` (or pastes custom step text).
- **Switch (`HOTKEY`):** Sends `Alt+Tab` to switch active desktop windows.

### OTA Updates (Dual, SHA-256 Verified)

- **Windows Desktop:** Click **Check for Updates** to query `updates/version.json` over outbound HTTPS. Downloads the new `ZolTool-Desktop.exe` to a temporary directory, verifies its **SHA-256** digest, and swaps the binary via a temporary batch script on restart while keeping `%APPDATA%\ZolTool\macros.json` and `config.json` intact.
- **Android:** Click **Check for Updates** to download `zoltool.apk` via `DownloadManager`, verify its **SHA-256** digest, and launch the system installer via `FileProvider` while preserving `SharedPreferences` and saved macros.

### Building & Testing from Source

#### Desktop App
```bash
cd desktop-app
python -m pip install -r requirements.txt pytest pyinstaller
python -m pytest tests/test_desktop.py -v
python -m PyInstaller --noconfirm --clean build_exe.spec
# Output: desktop-app/dist/ZolTool-Desktop.exe
```

#### Android App
```bash
cd android-app
gradle assembleRelease -PversionCode=3 -PversionName=2.0.0
# Output: android-app/app/build/outputs/apk/release/app-release.apk
```

---

## العربية

<div dir="rtl">

### نظرة عامة

يمثّل **ZolTool v2.0.0** إعادة بناء معمارية كاملة مصممة للعمل بسلاسة على أجهزة ويندوز المؤسسية المقيدة (بما في ذلك جدران الحماية الصارمة مثل **Symantec Endpoint Protection**):

- **بدون أي منافذ TCP/UDP:** لا يتم فتح `127.0.0.1` أو `0.0.0.0`، ولا خوادم HTTP/WebSocket محلية، ولا حاجة لشبكة Wi-Fi أو نقطة اتصال (Hotspot)، ولا حاجة لإضافة متصفح كروم.
- **تطبيق ويندوز مستقل (`ZolTool-Desktop.exe`):** ملف تنفيذي واحد مبني بـ Python 3.11 و PySide6 يتصل مباشرة بهاتف أندرويد عبر **بلوتوث كلاسيك SPP/RFCOMM** (المعرّف `00001101-0000-1000-8000-00805F9B34FB`) مع بديل تلقائي عبر **منفذ Bluetooth COM**.
- **أتمتة أصلية على مستوى نظام ويندوز:** يستخدم `user32.dll` (`SendInput`) مع دعم دقة DPI لتحريك الماوس، النقرات (يسار/يمين/مزدوجة)، التمرير، الكتابة، الاختصارات، والحافظة داخل **أي تطبيق** على ويندوز وليس المتصفح فقط.
- **تطبيق أندرويد محدث (`zoltool.apk`):** اتصال مباشر عبر البلوتوث، اقتران برمز PIN من ٤ إلى ٦ أرقام، لوحة تحكم عائمة غير حاجبة للمس، فقاعة قابلة للتصغير بحجم `48dp`، لوحة لمس مصغّرة (~30fps)، وعدّاد تنازلي مباشر للماكرو.

### التحميل (GitHub Releases)

حمّل أحدث الملفات الجاهزة من صفحة **[GitHub Releases](https://github.com/azmifatahi/Figma/releases)**:

1. **`ZolTool-Desktop.exe`** — يعمل مباشرة على Windows 10/11 (بدون تثبيت Python أو صلاحيات مسؤول).
2. **`zoltool.apk`** — يُثبّت على أندرويد 8.0 فأحدث (API 26+).

### الإعداد السريع والاقتران عبر البلوتوث

1. **الاقتران من إعدادات النظام:** على لابتوب ويندوز افتح **الإعدادات ← البلوتوث والأجهزة** واقرن هاتفك الأندرويد مرة واحدة.
2. **تشغيل `ZolTool-Desktop.exe`:** يبدأ التطبيق بالاستماع عبر بلوتوث كلاسيك SPP/RFCOMM ويعرض **رمز PIN من ٤ إلى ٦ أرقام** (يمكنك تجديده في أي وقت).
   - إذا قام نظام الحماية بتقييد تسجيل RFCOMM المباشر، ينتقل البرنامج تلقائياً إلى وضع **منفذ Bluetooth COM** (أو يمكنك إنشاء منفذ COM وارد من *إعدادات البلوتوث الإضافية ← منافذ COM* واختياره داخل التطبيق).
3. **الاتصال من هاتف أندرويد:**
   - افتح تطبيق **ZolTool**، امنح إذن البلوتوث، اضغط **اختيار اللابتوب المقترن**، أدخل **رمز PIN**، ثم اضغط **اتصال**.
   - تتم مزامنة الماكرو المحفوظة تلقائياً في الاتجاهين (`SYNC_MACROS`).
4. **تشغيل اللوحة العائمة:** اضغط **تشغيل اللوحة العائمة** لتظهر فوق تطبيق المكالمات أو أي تطبيق آخر، ويمكنك تصغيرها إلى فقاعة عائمة قابلة للسحب في أي وقت.

### مسجّل الماكرو ومحدد النقاط

يمكنك إنشاء ماكرو متعدد الخطوات من **تطبيق ويندوز** أو **عن بُعد من محرر الماكرو في أندرويد**:

- **تحديد يدوي للنقاط:** يفتح طبقة شفافة بعلامة تصويب على كامل الشاشة؛ انقر على النقاط بالترتيب لوضع شارات مرقّمة (`#1`، `#2`، `#3`…)، ثم عدّل وقت الانتظار لكل خطوة بـ **الدقائق والثواني** (يُحفظ بدقة الملّي ثانية).
- **تسجيل حي بالماوس (أو «تسجيل من اللابتوب»):** يسجّل نقراتك الفعلية (`نقرة يسار`، `نقرة مزدوجة`، `نقرة يمين`) و**الزمن الفعلي الدقيق** بين كل نقرة والتي تليها حتى تضغط **إيقاف** (أو `Esc` / `F9`).
- **تحديد نقطة واحدة («تحديد نقطة من اللابتوب»):** من داخل أي خطوة في أندرويد، انقر مرة واحدة على شاشة اللابتوب لتعبئة الإحداثيات `(X, Y)` فوراً.

أثناء التشغيل يظهر شريط **HUD** خفيف وغير حاجب على اللابتوب ويعرض العدّاد التنازلي على الهاتف. يمكنك الإلغاء فوراً بالضغط على **`Esc`** في اللابتوب أو زر **إيقاف** في الهاتف.

### التحديثات التلقائية (OTA) الموثّقة بـ SHA-256

- **تطبيق ويندوز:** يتحقق من `updates/version.json` عبر HTTPS صادر فقط، يحمّل `ZolTool-Desktop.exe` الجديد، يتحقق من بصمة **SHA-256**، ويستبدل الملف عند إعادة التشغيل مع الحفاظ الكامل على `macros.json` و `config.json`.
- **تطبيق أندرويد:** يحمّل `zoltool.apk` عبر `DownloadManager`، يتحقق من بصمة **SHA-256**، ويفتح المثبّت عبر `FileProvider` مع الحفاظ على `SharedPreferences` وجميع الماكرو المحفوظة.

</div>
