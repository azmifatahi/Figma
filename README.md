# ZolTools v3.0.2 — Bluetooth Desktop Control & Macro Hub

**Zero-network, firewall-friendly Android ↔ Windows remote control & macro automation over Bluetooth Classic SPP/RFCOMM.**

[English](#english) | [العربية](#العربية)

---

## جديد في الإصدار 3.0.2

- مراقبة تجريبية لخطوات الماكرو داخل Super، بمفتاح في اللابتوب والهاتف المتصل؛ قد تعيد آخر ضغطة غيّرت الشاشة وتتوقف عند تعذر التحقق أو نفاد المحاولات. تغيّر الشاشة لا يثبت نجاح العملية؛ تجنب استخدامها مع الأوامر الحساسة.
- إدارة الاختصارات النصية في كل جهاز. من النافذة العائمة يكتب الهاتف النص في اللابتوب، وفي اللابتوب يعمل الاستبدال فقط في حقل غير محمي يدعم التحقق مع تفعيل وضع الاختصارات المناسب. القائمتان منفصلتان، وحد النص ٣٢٬٧٦٨ وحدة UTF-16. السطر الجديد يرسل Enter وقد يرسل رسالة.

## جديد في الإصدار 3.0.1

- هوية بصرية أقرب للتصميم المختار: خط Cairo، وكحلي مع تركواز وبنفسجي، وبطاقات اتصال واختصارات أكثر وضوحاً.
- نظرة عامة في اللابتوب تعرض الماكرو وأزرار Super الحقيقية، مع الحفاظ على أوضاع المظهر والإعدادات السابقة.

- تنظيم واجهة الهاتف إلى الرئيسية والتحكم والأتمتة والإعدادات، مع أزرار سريعة للنسخ واللصق والتنقل بين التبويبات.
- واجهة اللابتوب بقائمة أقسام واضحة للاتصال والماكرو وSuper وGenesys والإعدادات، مع الإبقاء على البيانات والوظائف السابقة.

- أزرار **Super** المركّبة تُنشأ من اللابتوب، وتجمع النسخ والبحث عن الرقم والماكرو والتبويبات واللصق والانتظار بالترتيب. يمكن اختبارها وتشغيلها باختصار نصي أو من قسم Super في الهاتف.
- يتوقف التنفيذ عند فشل النسخ أو إلغائه، ويطلب اختيار الرقم عند تعدد النتائج. تُحفظ الأزرار المركّبة ضمن نسخ اللابتوب الاحتياطية.

- الكتابة من الهاتف دون مغادرة القسم النشط، ونقل معلومات التنفيذ والنسخ أسفل الصف الثابت.
- زر نسخ الرقم في اللابتوب يستخدم نسخ التحديد ثم فحص الشاشة، مع اختصار يُضبط من إعدادات اللابتوب.

- تفعيل اختصارات الماكرو المباشرة عند إضافة اختصار دون اختيار وضع سابق، مع بقاء الخيارات الأخرى والإيقاف. تظهر الأحرف في التطبيق النشط وقد تؤدي الكتابة العادية إلى تشغيل الاختصار؛ حقول كلمات المرور غير مدعومة.
- نقل ضبط النافذة بجوار زر المظهر، والنقر على الماوس المصغّر يفتح ماوساً بمساحة النافذة يعود بعد ثلاث ثوانٍ من عدم اللمس.

- ترس واحد لترتيب الأزرار وضبط عرض وارتفاع النافذة، مع استعادة المقاس الافتراضي 270×220.
- إعادة مساحة الماوس وأزرار الكليك، مع النقر المزدوج والضغط المطوّل والتمرير بعدة أصابع.
- إعدادات للنسخ الاحتياطي والتحديثات وسجل الإصدارات دون إنترنت ومعلومات التطبيق وصورة خلفية مستقلة عن النسخ الاحتياطية.
- إعادة محاولة تركيز كيبورد الهاتف بعد تحديد حقل كتابة يدعمه التعرف في Windows.

## English

### What's new in v3.0.2

- Opt-in Beta monitoring for macro steps inside Super, controlled from desktop or the connected phone. The last visibly changed action may be replayed; execution stops on capture errors or after limited retries. Screen changes do not prove success; avoid sensitive actions.
- Manage text shortcuts separately on each device. The phone overlay types into the laptop; desktop replacement requires a supported unprotected field and an enabled shortcut mode. Text is limited to 32,768 UTF-16 units; line breaks send Enter and can submit messages.

### What's new in v3.0.1

- Cairo typography, deeper navy surfaces, turquoise and violet accents, and redesigned dashboard cards bring the apps closer to the selected designs.
- Desktop overview shows your actual macros and Super buttons. Existing theme preferences and settings remain available.

- A new phone dashboard separates home, controls, automation and settings, with quick copy, paste and browser-tab actions.
- The desktop app groups connection, macros, Super, Genesys and settings in a clearer navigation while retaining existing data and features.

- Create **Super** compound buttons on the desktop with copy/scan, macros, browser tabs, paste and waits. Run them by desktop text shortcut or from the phone overlay.
- A failed or cancelled copy stops the sequence; choose a number when several are found. Desktop backups include compound buttons.

- Type from the phone without changing the active overlay section. Copy results and macro status appear below the fixed bar.
- Use **Copy number** on the desktop or assign its own shortcut in desktop preferences. It uses the same selection-first screen scanner as the phone.

- Saved desktop macro shortcuts enable direct matching unless a mode was previously selected. Typing remains visible and can trigger a matching macro; protected fields are excluded.
- Overlay settings moved to the header. Tap the mini mouse to temporarily turn the window into a touchpad; it restores after three seconds without touch.

- The overlay gear opens fixed-control ordering and width/height sliders; reset restores 270 × 220 dp.
- The mouse/keyboard section includes a full touchpad and left/right buttons. Tap, double tap, long press and multi-finger scrolling control the laptop.
- Editable-field keyboard focus is retried after switching sections (detection depends on Windows accessibility support).
- Settings on Android and in the Windows tray provide backup, update checks, offline release history, version information and a local background image. Backgrounds are stored separately from backup settings.
- Release history is bundled in both apps. The Windows stylesheet uses a shared light/dark palette.

### Overview

**ZolTools v3.0.1** is a standalone, firewall-friendly desktop & mobile companion designed to run smoothly on locked-down corporate Windows laptops (including strict enterprise firewalls such as **Symantec Endpoint Protection**):

- **Zero TCP/UDP sockets:** No `127.0.0.1` or `0.0.0.0` listeners, no local HTTP/WebSocket servers, no Wi-Fi/Hotspot requirement, and no browser extension needed.
- **Standalone Windows Desktop App (`ZolTools-Desktop.exe`):** Single-file Python 3.11 + PySide6 executable that communicates directly with your Android phone over **Bluetooth Classic SPP/RFCOMM** (UUID `00001101-0000-1000-8000-00805F9B34FB`), with an automatic **Bluetooth COM port** fallback.
- **Native OS-Level Automation:** DPI-aware Windows `user32.dll` `SendInput` controls mouse movement, left/right/double clicks, scroll, typing, hotkeys, and clipboard actions across **any** Windows application (not just Chrome).
- **Updated Android Companion App (`zoltools.apk`):** Direct Bluetooth Classic SPP pairing, 4–6 digit PIN handshake, non-blocking floating overlay pad, 48dp collapsible bubble, ~100 Hz precision mini touchpad (with velocity-adaptive acceleration & Bluetooth packet coalescing), and live macro countdowns.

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
│   ├── build_exe.spec            # PyInstaller onefile windowed spec -> ZolTools-Desktop.exe
│   ├── requirements.txt          # Python runtime dependencies
│   └── tests/test_desktop.py     # Headless pytest unit test suite
├── android-app/                  # Kotlin Android App (minSdk 26 / targetSdk 34)
├── updates/version.json          # Dual OTA manifest (desktop + android) with SHA-256 digests
└── .github/workflows/
    └── build-and-release.yml     # CI/CD: Windows EXE + Android APK + Release + manifest update
```

### Download (GitHub Releases)

Grab the latest pre-built binaries from the **[GitHub Releases](https://github.com/azmifatahi/Figma/releases)** page:

1. **`ZolTools-Desktop.exe`** — Run directly on Windows 10/11 (no Python or admin rights required).
2. **`zoltools.apk`** — Install on Android 8.0+ (API 26+).

### Quick Setup & Bluetooth Pairing

1. **Pair in OS Settings:** On your Windows laptop, open **Settings → Bluetooth & devices** and pair your Android phone once.
2. **Launch `ZolTools-Desktop.exe`:** The app starts listening on Bluetooth Classic SPP/RFCOMM and displays a **4–6 digit pairing PIN** (regenerate anytime).
   - If your corporate Bluetooth stack blocks direct SDP/RFCOMM registration, `ZolTools Desktop` automatically switches to **Bluetooth COM port** mode (or create an incoming Bluetooth COM port in *More Bluetooth settings → COM Ports* and select it in the app).
3. **Connect from Android:**
   - Open **ZolTools**, grant Bluetooth permission, tap **Select Paired Laptop**, choose your Windows laptop, enter the **4–6 digit PIN**, and tap **Connect**.
   - Saved macros sync automatically in both directions (`SYNC_MACROS`).
4. **Start Floating Pad:** Tap **Start Floating Pad** to float the control bar over your dialer or any other app. Drag the expanded pad freely anywhere on screen using its top header bar (or drag grip icon)—it clamps inside status/navigation bars and remembers its position automatically, while touches outside pass through to underlying apps. Tap the minimize icon to shrink it into a draggable **48dp bubble**.

### Macro Recorder & Point Picker

Create multi-step timed macros from **either** the Desktop app or remotely from the Android Macro Editor:

| Mode | How It Works |
| :--- | :--- |
| **Manual Point-by-Point Picker** (`Pick Points Manually` / `Pick Points`) | Opens a full-screen semi-transparent crosshair overlay on your laptop. Click points in order to drop numbered badges (`#1`, `#2`, `#3`…). Click **Done** (or press `Enter`) to save, then edit each step's wait time in **Minutes + Seconds** (stored as millisecond-accurate `delayMs`). |
| **Live Action & Timing Recorder** (`Record Live Clicks` / `Record on Laptop`) | Records your real mouse clicks (`LEFT_CLICK`, `DOUBLE_CLICK`, `RIGHT_CLICK`) and the **exact elapsed time** between consecutive clicks until you click **Stop** (or press `Esc` / `F9`). Every step can be reviewed, reordered, and tweaked afterward. |
| **Single Point Pick** (`Pick Point on Laptop`) | Inside any Android macro step, tap **Pick Point on Laptop** and click once on your laptop screen to populate `(X, Y)` instantly. |

During execution, macros run **silently in the background** on Windows by default (no on-screen popup covering your workspace). You can optionally enable **"Show on-screen macro progress"** in Desktop Preferences (`showMacroHud` in `config.json`) to show a subtle non-blocking HUD, while Android always mirrors the live countdown. Press **`Esc`** on the laptop or tap **Stop** on the phone (or tray menu) to abort immediately.

### Quick Actions & Clipboard Normalization

- **Copy Num (`COPY_SELECTION`):** Sends `Ctrl+C` on Windows, normalizes Arabic-Indic/Persian digits, and strips Sudanese/international prefixes (`+249`, `00249`, bare `249…`) as well as the leading `0` into compact subscriber format (e.g. `249913014126` or `0913014126` → `913014126`), updates the clipboard, and sends the result back to Android (`COPY_SUCCESS`). Non-phone text is left untouched.
- **Paste (`PASTE_TEXT`):** Sends `Ctrl+V` (or pastes custom step text).
- **Switch (`HOTKEY`):** Sends `Alt+Tab` to switch active desktop windows.

- **Smart Backup & JSON (`Documents/ZolTool/Backups/`):** Both Android (WorkManager + Scoped Storage `MediaStore`) and Windows Desktop automatically create unified JSON backups (`schemaVersion = 1`) every **3 days** when data changes or every **30 days** monthly, rotating to keep the latest **5** backups. Includes **Backup Now**, **Export / Share JSON**, and **Restore / Import** with schema validation, item preview, SHA-256 check, **Merge / Replace** modes, and an automatic pre-import safety backup.
- **Isolated Smart Automation (Pro) (`com.zoltool.proautomation`):** Separated Android module controlled centrally by `ProAccessManager` / `FeatureGate` (`IS_PRO_ENABLED = true` open beta): on-device tap/swipe gesture recorder & `dispatchGesture` playback (with prominent Accessibility disclosure & floating stop bar), Arabic/English `SpeechRecognizer` voice scrolling inside selected apps & custom voice actions (open app, WhatsApp, local macro), and exact `AlarmManager`/`WorkManager` fixed-time scheduling that sends the user's message verbatim.

### OTA Updates (Dual, SHA-256 Verified)

- **Windows Desktop:** Displays a clear top **Update Now** banner and dialog when `updates/version.json` publishes a newer release. Uses a themed, non-blocking progress dialog with **Cancel** support (throttled signals, no frozen white/black frame), downloads `ZolTools-Desktop-new.exe` to `%LOCALAPPDATA%\ZolTool\updates\`, validates `Content-Length`, `MZ` header, and **SHA-256**, checks folder write permissions before closing, and spawns a hidden `apply_update.bat` (`CREATE_NO_WINDOW`) that waits for both PyInstaller parent bootloader and child Python PIDs using a console-free sleep, swaps atomically with `.bak` rollback + retry logging (`update.log`), and relaunches cleanly while keeping `%APPDATA%\ZolTool\macros.json` and `config.json` intact.
- **Android:** Displays a clear top **Update Now** banner and dialog with a live progress bar and **Cancel** support. Downloads `zoltools.apk` directly via HTTPS `OkHttp` into private internal storage (`files/updates/`), validates `Content-Length`, ZIP header, **SHA-256**, package name, `versionCode`, and signing certificate before installing, then runs Android's `PackageInstaller` session API with explicit Android 14-safe callbacks, background tap-to-install notifications, and automatic `FileProvider` fallback while preserving `SharedPreferences` and saved macros. GitHub Actions signs releases with `KEYSTORE_BASE64` secrets when configured, or falls back to the persistent project keystore (`android-app/keystore/zoltool-ota.jks`, SHA-256 `41:5F:60:DC:94:07:14:C9:B5:AA:0D:FD:04:58:E1:59:AD:F8:C4:B8:48:EB:B5:83:8C:3C:5D:EE:10:2D:B6:1B`) — and fails instead of emitting an ephemeral debug-signed APK — so every release from `v2.1.0` onward installs in-place without uninstalling. *(Upgrading from `v1.1.0`/`v2.0.0` → `v2.1.0+` requires a one-time reinstall because older CI builds used ephemeral debug keystores; sync your macros to `ZolTools Desktop` first to restore them automatically.)*

### Building & Testing from Source

#### Desktop App
```bash
cd desktop-app
python -m pip install -r requirements.txt pytest pyinstaller
python -m pytest tests/test_desktop.py -v
python -m PyInstaller --noconfirm --clean build_exe.spec
# Output: desktop-app/dist/ZolTools-Desktop.exe
```

#### Android App
```bash
cd android-app
gradle testDebugUnitTest assembleRelease -PversionCode=11 -PversionName=2.4.0
# Output: android-app/app/build/outputs/apk/release/app-release.apk
```

---

## العربية

<div dir="rtl">

### نظرة عامة

يمثّل **ZolTools v2.4.0** إعادة بناء معمارية كاملة مصممة للعمل بسلاسة على أجهزة ويندوز المؤسسية المقيدة (بما في ذلك جدران الحماية الصارمة مثل **Symantec Endpoint Protection**):

- **بدون أي منافذ TCP/UDP:** لا يتم فتح `127.0.0.1` أو `0.0.0.0`، ولا خوادم HTTP/WebSocket محلية، ولا حاجة لشبكة Wi-Fi أو نقطة اتصال (Hotspot)، ولا حاجة لإضافة متصفح كروم.
- **تطبيق ويندوز مستقل (`ZolTools-Desktop.exe`):** ملف تنفيذي واحد مبني بـ Python 3.11 و PySide6 يتصل مباشرة بهاتف أندرويد عبر **بلوتوث كلاسيك SPP/RFCOMM** (المعرّف `00001101-0000-1000-8000-00805F9B34FB`) مع بديل تلقائي عبر **منفذ Bluetooth COM**.
- **أتمتة أصلية على مستوى نظام ويندوز:** يستخدم `user32.dll` (`SendInput`) مع دعم دقة DPI لتحريك الماوس، النقرات (يسار/يمين/مزدوجة)، التمرير، الكتابة، الاختصارات، والحافظة داخل **أي تطبيق** على ويندوز وليس المتصفح فقط.
- **تطبيق أندرويد محدث (`zoltools.apk`):** اتصال مباشر عبر البلوتوث، اقتران برمز PIN من ٤ إلى ٦ أرقام، لوحة تحكم عائمة غير حاجبة للمس، فقاعة قابلة للتصغير بحجم `48dp`، لوحة لمس مصغّرة عالية السلاسة (~100Hz مع تسارع ذكي ودمج حزم البلوتوث)، وعدّاد تنازلي مباشر للماكرو.

### التحميل (GitHub Releases)

حمّل أحدث الملفات الجاهزة من صفحة **[GitHub Releases](https://github.com/azmifatahi/Figma/releases)**:

1. **`ZolTools-Desktop.exe`** — يعمل مباشرة على Windows 10/11 (بدون تثبيت Python أو صلاحيات مسؤول).
2. **`zoltools.apk`** — يُثبّت على أندرويد 8.0 فأحدث (API 26+).

### الإعداد السريع والاقتران عبر البلوتوث

1. **الاقتران من إعدادات النظام:** على لابتوب ويندوز افتح **الإعدادات ← البلوتوث والأجهزة** واقرن هاتفك الأندرويد مرة واحدة.
2. **تشغيل `ZolTools-Desktop.exe`:** يبدأ التطبيق بالاستماع عبر بلوتوث كلاسيك SPP/RFCOMM ويعرض **رمز PIN من ٤ إلى ٦ أرقام** (يمكنك تجديده في أي وقت).
   - إذا قام نظام الحماية بتقييد تسجيل RFCOMM المباشر، ينتقل البرنامج تلقائياً إلى وضع **منفذ Bluetooth COM** (أو يمكنك إنشاء منفذ COM وارد من *إعدادات البلوتوث الإضافية ← منافذ COM* واختياره داخل التطبيق).
3. **الاتصال من هاتف أندرويد:**
   - افتح تطبيق **ZolTools**، امنح إذن البلوتوث، اضغط **اختيار اللابتوب المقترن**، أدخل **رمز PIN**، ثم اضغط **اتصال**.
   - تتم مزامنة الماكرو المحفوظة تلقائياً في الاتجاهين (`SYNC_MACROS`).
4. **تشغيل اللوحة العائمة:** اضغط **تشغيل اللوحة العائمة** لتظهر فوق تطبيق المكالمات أو أي تطبيق آخر. يمكنك سحب اللوحة الموسّعة بحرية في أي مكان على الشاشة عبر الشريط العلوي (مقبض السحب) وسيتم حفظ موضعها تلقائياً داخل حدود شريط الحالة والتنقل مع بقاء اللمس خارجها نافذاً، ويمكنك تصغيرها إلى فقاعة عائمة قابلة للسحب في أي وقت.

### مسجّل الماكرو ومحدد النقاط

يمكنك إنشاء ماكرو متعدد الخطوات من **تطبيق ويندوز** أو **عن بُعد من محرر الماكرو في أندرويد**:

- **تحديد يدوي للنقاط:** يفتح طبقة شفافة بعلامة تصويب على كامل الشاشة؛ انقر على النقاط بالترتيب لوضع شارات مرقّمة (`#1`، `#2`، `#3`…)، ثم عدّل وقت الانتظار لكل خطوة بـ **الدقائق والثواني** (يُحفظ بدقة الملّي ثانية).
- **تسجيل حي بالماوس (أو «تسجيل من اللابتوب»):** يسجّل نقراتك الفعلية (`نقرة يسار`، `نقرة مزدوجة`، `نقرة يمين`) و**الزمن الفعلي الدقيق** بين كل نقرة والتي تليها حتى تضغط **إيقاف** (أو `Esc` / `F9`).
- **تحديد نقطة واحدة («تحديد نقطة من اللابتوب»):** من داخل أي خطوة في أندرويد، انقر مرة واحدة على شاشة اللابتوب لتعبئة الإحداثيات `(X, Y)` فوراً.

أثناء التشغيل، يُنفَّذ الماكرو **بصمت تام في الخلفية** على ويندوز افتراضياً بدون ظهور شريط عائم يغطي الشاشة (ويمكنك تفعيل خيار **«إظهار شريط تقدم الماكرو على الشاشة»** اختيارياً من التفضيلات)، بينما يعرض الهاتف العدّاد التنازلي المباشر. يمكنك الإلغاء فوراً بالضغط على **`Esc`** في اللابتوب أو زر **إيقاف** في الهاتف.

### النسخ الاحتياطي التلقائي والأتمتة الذكية (Pro)

- **النسخ الاحتياطي الذكي و JSON (`Documents/ZolTool/Backups/`):** يعمل تلقائياً في الخلفية على أندرويد (WorkManager مع Scoped Storage) وويندوز كل **3 أيام** عند تعديل أي ماكرو أو إعداد، أو كل **30 يوماً** شهرياً حتى بدون تعديل، مع الاحتفاظ بآخر **5 نسخ** وحذف الأقدم تلقائياً. يشمل أزرار **نسخ احتياطي الآن**، **تصدير/مشاركة JSON**، و**استعادة/استيراد** مع فحص `schemaVersion` وبصمة `SHA-256` ومعاينة المحتوى وخيار **الدمج / الاستبدال** ونسخة أمان تلقائية إلزامية قبل الاستيراد.
- **الأتمتة الذكية (Pro) (`com.zoltool.proautomation`):** وحدة معزولة تماماً في أندرويد مرتبطة ببوابة `ProAccessManager` (`IS_PRO_ENABLED = true` حالياً للتجربة): تسجيل وتشغيل الضغطات والسحبات محلياً عبر خدمة إمكانية الوصول (مع نافذة إفصاح واضحة وزر إيقاف فوري عائم)، أوامر صوتية بالعربية والإنجليزية للتمرير داخل التطبيقات المختارة أو فتح التطبيقات وإرسال رسائل واتساب، وجدولة مهام دقيقة (مرة واحدة/يومياً/أيام محددة) ترسل نص الرسالة الثابت كما كتبه المستخدم دون إضافة الوقت.

### التحديثات التلقائية (OTA) الموثّقة بـ SHA-256

- **تطبيق ويندوز:** يعرض شريط «تحديث الآن» علوياً وواضحاً عند توفر إصدار جديد في `updates/version.json`. يستخدم نافذة تقدم مصممة غير مجمدة مع زر **إلغاء** (بدون شاشة بيضاء أو سوداء)، يحمّل `ZolTools-Desktop-new.exe` إلى `%LOCALAPPDATA%\ZolTool\updates\`، يتحقق من الحجم وترويسة `MZ` وبصمة **SHA-256** وصلاحيات الكتابة في المجلد قبل الإغلاق، ثم يشغّل `apply_update.bat` بشكل مخفي (`CREATE_NO_WINDOW`) لينتظر إغلاق عمليتَي PyInstaller (الأب والابن) معاً، ويستبدل الملف ذرياً (مع نسخة `.bak` واسترجاع تلقائي وسجل `update.log` ورسالة خطأ واضحة عند الفشل) مع الحفاظ الكامل على `macros.json` و `config.json`.
- **تطبيق أندرويد:** يعرض شريط «تحديث الآن» علوياً مع شريط تقدم حي وزر **إلغاء**، يحمّل `zoltools.apk` مباشرة عبر `OkHttp` إلى الذاكرة الداخلية (`files/updates/`)، يتحقق من الحجم وترويسة ZIP وبصمة **SHA-256** واسم الحزمة ورقم البناء وشهادة التوقيع قبل التثبيت، ثم يثبّت عبر واجهة `PackageInstaller` الرسمية (مع إشعارات آمنة على أندرويد 10–14 ومسار بديل عبر `FileProvider`) مع الحفاظ على `SharedPreferences` وجميع الماكرو المحفوظة. تُوقَّع جميع الإصدارات بشهادة ثابتة (`KEYSTORE_BASE64` أو `android-app/keystore/zoltool-ota.jks`) لتثبيت التحديثات من `v2.1.0` فصاعداً فوق التطبيق مباشرة بدون حذف *(الترقية من `v1.1.0`/`v2.0.0` إلى `v2.1.0+` فقط تتطلب إعادة تثبيت لمرة واحدة؛ زامن الماكرو مع تطبيق ويندوز أولاً لاستعادتها تلقائياً)*.

</div>

### Genesys search calibration and touchpad scrolling

The desktop searches for the actual **Find wrap-up code** input before using the wrap-up heading. If the browser does not expose that input correctly, open the wrap-up panel, then in Desktop's Genesys settings choose **Search Box** and click inside the actual input. This saved point overrides automatic search for both Silent and Disconnected classifications; use **Clear** to return to automatic detection. Keep the Genesys window in the same position/scale when using a saved point. Test with dry-run first, then verify a real call. No classification is selected when the matching result cannot be found (unless a suggestion point was explicitly calibrated).

In the phone's floating touchpad, drag the **↕** strip down to scroll down or up to scroll up. Existing two-finger scrolling remains available.

### معايرة بحث التصنيف والتمرير

يبحث تطبيق اللابتوب عن حقل **Find wrap-up code** قبل الضغط على عنوان التصنيف. إذا لم يتعرف المتصفح على الحقل، افتح لوحة التصنيف، ثم من إعدادات Genesys في اللابتوب اضغط **مربع البحث** وحدد داخل حقل البحث نفسه. تُستخدم النقطة المحفوظة بدل البحث التلقائي للصامت والمنقطع معاً؛ اختر مسح المعايرة للعودة للتعرف التلقائي. حافظ على موضع وحجم نافذة Genesys عند استخدام نقطة محفوظة. اختبر أولاً بالوضع التجريبي ثم تحقق في مكالمة فعلية. لن يتم اختيار نتيجة غير موجودة إلا إذا حددت موضع النتيجة يدوياً.

في لوحة اللمس العائمة على الهاتف اسحب شريط **↕** للأسفل أو الأعلى للتمرير بإصبع واحد؛ يظل التمرير بإصبعين متاحاً.

### Manual one-press wrap-up

In the desktop Genesys card, enable **Use my search and suggestion points**. With the Genesys wrap-up panel visible, use **Search Box** to mark the input and **1st Suggestion** to mark the result that appears below it. These points are shared by both codes and can be re-picked whenever their positions change. If you also want a separate Done click, enable that checkbox and mark **Done Btn**. Keep the browser window and zoom at the calibrated position; recalibrate after moving or resizing it. The sequence does not open the wrap-up panel or identify the result: it clicks the saved input, replaces its text with the selected code, waits briefly, and clicks the saved result (and optionally Done). Verify the selection in Genesys; a sent click does not guarantee the page accepted it. Dry-run checks the configuration without clicking. The existing automatic disconnect timing is unchanged. The phone overlay has separate Silent and Disconnected actions, as well as the existing automatic-watcher switch.

### التصنيف بنقرة واحدة بالنقاط اليدوية

في قسم Genesys باللابتوب فعّل **استخدام نقاط البحث والاقتراح التي أحددها**. افتح لوحة التصنيف في Genesys، واضغط **مربع البحث** ثم حدد داخل حقل البحث، وبعدها اضغط **أول اقتراح** وحدد مكان النتيجة تحت البحث. النقطتان مشتركتان للتصنيفين ويمكن تغييرهما في أي وقت. إذا أردت ضغطة Done إضافية، فعّل خيارها وحدد **زر Done** أيضاً. حافظ على موضع النافذة والتكبير، وأعد المعايرة إن تغيرا. لا يفتح هذا الوضع لوحة التصنيف ولا يتحقق من نص النتيجة: يضغط البحث ويستبدل النص بنص التصنيف وينتظر قليلاً ثم يضغط الاقتراح المحدد (وDone إن فُعّل). تأكد بنفسك أن Genesys قبل الاختيار؛ إرسال النقرة لا يضمن نجاحه. وضع التجربة يفحص النقاط دون نقر. شروط مراقبة الانقطاع القديمة لم تتغير، وعلى الهاتف زر مستقل للصامت والمنقطع بالإضافة إلى مفتاح المراقبة التلقائية.

### Automatic short-disconnect monitoring

The **Auto Disconnected** switch is the existing automatic watcher, not the manual Disconnected button. Enable it before the call arrives. For calls observed between the configured minimum (default 1 second) and maximum (default 14 seconds), it runs the Disconnected code automatically; Silent is only run by its manual button. In manual-points mode configure Search and Suggestion (and enable and configure Done if wanted). The watcher requires the Genesys window to remain visible and foreground, confirms the call control has disappeared, and does not classify a call already in progress when monitoring was enabled. When using manual points, cancellation grace is capped at 0.3 seconds to reduce ACW delays; the configured grace still applies in smart mode. UIA timeouts, missing points, lost focus and disabling the switch can prevent execution for safety. A phone message reports whether an automatic attempt was sent or failed; sent clicks do not confirm that Genesys accepted the code. Browser and network delays mean completion within four seconds cannot be guaranteed. Recalibrate after moving/resizing the window and test with dry-run and real calls.

### مراقبة المكالمة المنقطعة تلقائياً

مفتاح **المنقطعة تلقائياً** يشغّل المراقبة الموجودة؛ ليس هو زر التصنيف اليدوي. شغّله قبل ورود المكالمة. المكالمة التي يراقبها التطبيق وتنقطع بين الحد الأدنى المحدد (افتراضياً ثانية) والحد الأقصى (افتراضياً ١٤ ثانية) تُرسل لتصنيف المنقطعة تلقائياً؛ الصامتة تعمل بزرها فقط. في وضع النقاط اليدوية حدد البحث والاقتراح، وفعّل وحدد Done إن أردت الحفظ به. يجب أن تظل نافذة Genesys ظاهرة وفي المقدمة؛ تتأكد المراقبة من اختفاء زر المكالمة، ولا تُصنّف مكالمة كانت جارية عند تشغيل المراقبة. لتقليل التأخير مهلة الإلغاء في وضع النقاط اليدوية لا تزيد عن ٠٫٣ ثانية؛ يبقى التأخير المحدد للوضع الذكي. قد تتوقف العملية للأمان عند انشغال UIA، أو نقص النقاط، أو فقدان التركيز، أو إيقاف المفتاح. يظهر الهاتف نتيجة المحاولة، لكن إرسال النقرات لا يؤكد قبول Genesys للتصنيف. لا يمكن ضمان إتمامها خلال أربع ثوانٍ مع كل متصفح واتصال. أعد المعايرة عند تغيير موضع النافذة أو حجمها، واختبر بالتجربة ثم بمكالمات فعلية.

### Floating keyboard and text shortcuts

On the phone overlay, choose **Keyboard** and focus the laptop's intended input field. Typing in the live field sends changes immediately over Bluetooth, without Send. It mirrors a local suffix for corrections; keep the laptop cursor in that field while editing, and refocus the live field when changing target. An interrupted connection resets the local mirror. Backspace and Enter buttons send keys. For a shortcut, enter its separate text and tap **Save**; its label defaults to the first characters. Hold **Save** to enter a custom name. Tap a saved shortcut to send it or hold to delete. Up to 12 shortcuts are stored on the phone as plain text; avoid passwords or sensitive data. Phone backups include them. To include them in laptop backups, first import a phone backup on the laptop; desktop preserves them on export but does not sync automatically. Restore on the phone with settings enabled; Merge updates matching labels, and Replace replaces shortcuts. Older backups without this field leave existing shortcuts untouched.

### Sharing an existing backup

On Desktop use **Backup Now** for an on-demand snapshot, then **Manage / share / restore backups**, select a saved entry and choose **Save copy to share**. Pick a location outside the backup folder, then attach the copied JSON in your preferred sharing app. The program does not send the file automatically. Backups may contain private settings or macros; share only with trusted recipients. Automatic backup scheduling and the existing export/restore actions are unchanged.

### الكيبورد والاختصارات في النافذة العائمة

اختر **الكيبورد**، ثم اضغط حقل النص لاستخدام لوحة الهاتف المثبتة وميزاتها مثل اللغة والتنبؤ، واضغط **إرسال** لكتابة النص على اللابتوب المتصل. زرا الإدخال والحذف ينفذان المفتاح على اللابتوب. لحفظ اختصار، اكتب النص الكامل واسماً قصيراً ثم اضغط **حفظ**؛ اضغط الاختصار لإرسال النص كاملاً أو اضغط مطولاً لحذفه. تُحفظ حتى ١٢ اختصاراً كنص عادي على الهاتف فقط، ولا تدخل في نسخة اللابتوب؛ لا تحفظ كلمات مرور أو معلومات حساسة فيها. اختر **الماوس** للعودة للوحة اللمس. يجب اتصال الجهازين وتحديد حقل الكتابة المقصود على اللابتوب.

### مشاركة نسخة محفوظة

على اللابتوب اختر **نسخ احتياطي الآن** لإنشاء نسخة وقتما تريد، ثم **إدارة / مشاركة / استعادة النسخ**، وحدد النسخة واضغط **حفظ نسخة للمشاركة**. اختر مكاناً خارج مجلد النسخ، ثم أرفق ملف JSON في تطبيق الإرسال الذي تفضله؛ التطبيق لا يرسل الملف تلقائياً. قد يحتوي الملف على بيانات خاصة، فشاركه مع من تثق به فقط. النسخ التلقائي والتصدير والاستعادة لا تتغير.

### Three-section phone overlay

The floating controller has **Main**, **Macros**, and **Mouse / Keys** sections. The compact browser previous/next controls, one-finger ↕ scroll strip, mini touchpad, Paste, Enter and Backspace remain visible below all three. Select Mouse or Keyboard inside the third section; the keyboard uses the installed phone keyboard, with saved text shortcuts. These controls send actions to the connected computer.

### مراقبة الانقطاع والواجهة العائمة

نافذة الهاتف مقسمة إلى **الرئيسية** و**الماكرو** و**ماوس / كيبورد**. أزرار تبويبات المتصفح وشريط التمرير ↕ ثابتة فوق الأقسام الثلاثة؛ ومن القسم الثالث اختر الماوس أو الكيبورد.

على اللابتوب يوضح قسم Genesys ما إذا كانت نافذة المكالمة غير موجودة أو ليست في المقدمة أو فحص المتصفح مشغولاً. يحاول التعرف على اسم زر الإنهاء وخصائص إتاحته، ويعود للمراقبة أسرع بعد التصنيف. شغّل مفتاح المنقطعة قبل المكالمة، وفعّل النقاط اليدوية وحدد البحث والاقتراح وDone عند الحاجة. لا يضمن هذا التصنيف في كل حالة: قد يمنع تغيير التبويب أو فشل إتاحة المتصفح أو تغيّر مواقع النقاط التنفيذ؛ راقب النتيجة واختبر بمكالمة حقيقية قبل الاعتماد عليه.

Phone touchpad two-finger scrolling (vertical or horizontal), the scroll strip and laptop wheel scrolling are recorded during a live laptop macro in order with clicks and typing. Scrolling replays at the recorded cursor location; test the resulting macro against the intended window and layout.

### Laptop macro text shortcuts
In a macro's desktop editor, optionally set a distinct shortcut (up to 24 printable characters). When no mode was previously chosen, saving a shortcut enables direct matching in non-password fields. In Preferences choose **Off**, **F8 then shortcut** (within three seconds), **Outside text fields**, or **All non-password fields**. Typed keys are not consumed and remain in the target application; the last two modes can trigger by ordinary typing. Duplicate and prefix-conflicting shortcuts are rejected. The listener ignores the app's injected keys and pauses while recording or running a macro. Windows UI Automation must identify a non-password focused element; when it is unavailable the shortcut fails closed, and browser accessibility may classify some non-text areas as editable. UI Automation identification depends on the target application and is not a guarantee about every password field. Shortcuts and their activation mode are part of desktop settings/backups and are not synced as phone macro fields.
