# Voice Beta — Teams / Chrome

Voice is separate from macros and Super. Saved clips are unencrypted WAV files in the application's `voice/` data directory, excluded from normal backups. Voice does not change Windows or Chrome audio defaults.

## One-time setup

1. Install VB-CABLE from its vendor and restart ZolTools after installation. ZolTools does not install a driver.
2. In Windows sound settings, make your **real** microphone (wired headset, Bluetooth headset, or built-in mic) the default input. Do not make CABLE Output the Windows default input: that could create a loop.
3. In the Teams meeting in Chrome, select **CABLE Output** (the cable's recording/input endpoint) as the meeting microphone. Keep your ordinary headset or speakers as the meeting speaker. Grant Chrome microphone permission.
4. Open Voice Beta and press **Connect Voice** once. The connection preference is saved, so ZolTools will try to reconnect on later launches. The displayed microphone follows the Windows default multimedia input. Changing the default may briefly interrupt audio and stop a playing clip while Voice reconnects. Bluetooth headset profiles and drivers can affect availability; verify the displayed status.

When connected, ZolTools forwards the Windows default microphone through the cable to Teams. It fades out the microphone before playing a clip and fades it back in after pause, stop, or the end. It does not send its output to local speakers: the separate **Local Test** button does play locally. Other software or Windows microphone monitoring can still cause you to hear yourself. If Voice is disconnected, the app is closed, a device fails or Teams is not listening to CABLE Output, the other party may hear neither your microphone nor the clip. To restore ordinary direct speech without Voice, select your real microphone in Teams again.

Press Record to capture the default microphone even if Voice is disconnected. If the route is connected, its microphone output is muted during recording. A microphone can physically pick up the other person's voice from speakers; no acoustic echo cancellation is provided or guaranteed. Use a headset and test before calls. The automatic path only recognizes a single VB-CABLE playback endpoint and Windows MME's default input mapper; if it cannot identify them safely, Voice reports an error rather than choosing an arbitrary device. It cannot confirm the microphone selected in Chrome or that sound reached the recipient.

Phone Voice controls show route and playback status and the detected default microphone when connected. Play/pause/resume/stop and shortcuts do not display a ZolTools playback popup on the laptop. Windows, Chrome or drivers may show their own privacy indicators. A disconnect, default-device change or format fallback can interrupt or alter audio; logging is local under `voice/voice.log`. If connection fails after plugging in a new device, restart ZolTools. Duplex compatibility depends on the selected default device and virtual cable; test a real call with a consenting recipient.

Trim and normalize replace the selected WAV; keep a copy first. Waveform and audio meters are approximate. Audio processing in Windows or Teams can alter sound. Voice is experimental and does not guarantee bit-perfect, gap-free or echo-free audio.
