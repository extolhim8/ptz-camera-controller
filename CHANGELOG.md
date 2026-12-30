# Changelog

## v0.3.1 — 2026-12-12
Auto Track keeps up with people who walk and run.
Measured on a simulated PTZ Pro 2 (`tools/track_sim.py`); still to be confirmed on the real camera.
- One smooth run until the person is centred instead of 30-40 short motor pulses, so the camera gets
  into its fast phase. Small corrections are one step of the right length.
- Looks ahead (picture and motor delay) and no longer mistakes its own camera moves for the person moving.
- Runs after someone who leaves the picture for 1.5 s (Settings: *Run after them*).
- Pictures are fetched while the last one is analysed (one after the other topped out at ~13-15 per
  second). *Pictures per second* is a normal setting now; default 15. The log shows the real numbers.

## v0.3.0 — 2026-12-12
Feedback after the first week, all measured on the real PTZ Pro 2 (`tools/feel_test.py`):
- **Click or hold:** one click on an arrow (pad, keys, global hotkeys) = ONE small step, however
  long the click; holding moves until you let go (starts after 0.25 s). Step slider 1 = the
  camera's smallest step (90 ms; shorter taps often don't move it at all).
- **Zoom clicks:** one click on − / + (or a wheel notch) = one small zoom step (+/- 6 %), precise
  also in the wide "sticky" zone; holding keeps zooming as before.
- **Smooth diagonals:** both motors run together (alternating start commands, no stop between) —
  no more "ladder", no more one-direction-only, and both directions start in the same moment.
  New default for everyone.
- **Holding zoom − / + has no pauses any more** (measured: 0 % still frames, was 20–33 %) and rests
  about half a second after you let go. The same for Auto Zoom.
- **Live zoom slider:** the camera starts while you drag; a blue marker shows where the lens is,
  and the zoom factor (3.4×) is shown next to it. STOP works at any moment of a slider zoom.
- **STOP stays stopped** while an arrow key, the pad or the slider is still held; let go and press
  again to move. Fast clicking no longer makes the camera go on for seconds afterwards.
- **Startup never moves the camera:** no autofocus write, no startup preset, Auto Track / Auto Zoom
  always start off; a gamepad must be seen at rest before it can move anything.
- **STOP no longer touches a resting camera** (it used to re-send focus = autofocus off, and could
  jump the zoom to a stale value).
- Step slider: the lower half is for fine steps.
- **Compact mode** = the top half (pad, step, zoom and STOP) in a much smaller window; each mode
  remembers its own size.
- **Settings explain themselves:** plain text under every setting, readable choices, recommended
  values, ↺ reset per setting and per page.
- **Startup loader** so you can see the app is starting.
- Quick guide: other streaming apps (Streamlabs, Meld Studio, StreamYard, Restream, vMix, Zoom).
- Found: the PTZ Pro 2 speeds up by itself (~2.2×) after ~2 s of holding — camera firmware,
  not a fault (documented in the guide and docs/HARDWARE.md).

## v0.2.0 — 2026-11-28
- Portable build: `build.bat` (or `dev\build.bat`) → `dist\PTZController-v0.2.0-win64.zip`;
  unzip on any Windows PC and run `PTZController.exe` (settings stay in the folder).
- Presets stored inside the camera (Logitech PTZ Pro 2: 8 slots, exact pan/tilt/zoom).
- Auto Track reads the camera picture through OBS (auto-connect, finds the PTZ source).
- Zoom: smooth slider (one target on release); hops in the PTZ Pro 2's wide zone.
- Diagonals move the dominant direction (smooth); speed slider = tap step on one-speed cameras.
- Quick guide (?), explained settings (advanced hidden), plain-language messages,
  resizable panel, cleaner preset menu. Fix: Settings dialog crash.

## v0.1.0 — 2026-11-28
- First version: floating panel, press-and-hold motion with watchdog, presets, settings,
  tracking engine, simulator, probes.
