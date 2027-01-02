# Voice Beta

Voice uses separate storage and does not change Windows defaults or existing macro/Super settings. Recordings are unencrypted WAV files in the application's data directory under `voice/`; delete that directory to remove them (first close the app). They are not included in the existing backup feature.

## Setup

Install a compatible virtual audio cable using its vendor's instructions. In Voice Beta refresh devices, select your real microphone as input and the cable's **playback/output** endpoint as output. Select the cable's **recording/input** endpoint as the microphone in your calling app. Device selection is remembered by name and host API, but routing must be started explicitly after each launch. Do not choose your speakers as the call output: doing so can create feedback or prevent the other party hearing audio. The route continuously sends your live microphone while active, even when no clip plays; stop routing to close it.

Some sound drivers, Bluetooth profiles or devices cannot open a 48 kHz mono full-duplex stream across the selected endpoints. A virtual cable and possibly one-time operating-system or call-app configuration are required. Selecting/changing audio devices, audio processing, permissions, latency and compatibility depend on Windows and the calling app. Test with a consenting recipient or a loopback test before use; there is no guarantee of delivery.

Record and save clips on the laptop. Select a clip and play it through the call route, or choose a distinct speaker and use local Test. The floating phone's Voice section lists clips and sends play/pause/resume/stop commands over the authenticated Bluetooth connection. To assign an optional shortcut, use F8 followed by the configured characters; action shortcuts for pause, resume and stop are separate. Conflicting macro, Super or text shortcuts disable the Voice shortcut rather than changing existing settings.

Playback commands do not display a ZolTools playback notification; the Voice dialog hides after play or remote control. Windows, audio drivers, other apps and screen-recording software may still show their own microphone or privacy indicators: ZolTools cannot guarantee or suppress those. Recording is explicitly started in the Voice dialog, which displays its state and meter.

Trim and normalize replace the selected WAV; keep a copy before editing. The waveform and clipping/silence indicators are approximate. Clipping, noise suppression, AGC and sample-rate conversion in the operating system or calling service can alter sound. If a route fails, stop it, verify the devices and try again; pause retains position after a short fade, and stop resets it. There is no guarantee of bit-perfect, real-time or gap-free audio.

## Recording and feedback safety

You can record from the selected microphone without starting the call route. When recording with a route active, the microphone is faded out of the route while it is captured and faded back in when recording finishes. This isolates the software output from the recording, but **cannot remove the caller's voice picked up acoustically by your microphone**. Use a wired headset or a microphone with effective echo cancellation when recording; disable call playback if necessary.

The default clip setting mutes the live microphone during playback and restores it smoothly afterward. Choose ducking or live microphone in Voice if desired. Speaker safety attenuates the microphone but is not acoustic echo cancellation and cannot guarantee prevention of feedback. The route negotiates several common mono/stereo and sample-rate configurations; recordings are converted to the stored 48 kHz format and clips are resampled for the route. Some host APIs cannot combine different devices or may not support these formats. Device errors appear in the phone Voice section and are logged locally in `voice/voice.log`, not shown as desktop popups during remote control.
