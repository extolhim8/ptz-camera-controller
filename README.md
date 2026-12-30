# PTZ Controller

**Status: working prototype, still in testing.** Manual control is measured on a real Logitech PTZ Pro 2.
Following a person works in the simulator and still has to be proven on a real person.
[How it works, with pictures](https://ernestoilagan.netlify.app/work/ptz-controller.html)

A floating, always-on-top control panel for USB PTZ cameras with **instant-stop motion**,
**presets**, and **person auto-tracking** — built for a church tech booth running a
**Logitech PTZ Pro 2**, but designed as a general PTZ controller (any UVC PTZ camera
today; VISCA/ONVIF backends planned).

It replaces a controller whose buttons sent "start moving" and never "stop" (the camera
ran to its end stop, zoom couldn't be stopped). Here every move is a *lease* that must be
held — release the button and the camera stops, and a watchdog stops it even if a
mouse-up gets lost.

## Features

- **Press-and-hold / instant stop** for pan, tilt, zoom and focus; STOP button (Space/Esc)
- **Speed ("strength") slider**; tap = small nudge; slower pan/tilt when zoomed in
- **D-pad** (8 directions, slide to change direction) or **analog joystick** pad
- **Zoom slider** (absolute) + hold buttons; **Auto Focus** toggle with manual Near/Far
- **Auto Track**, **Auto Zoom**, **Auto Focus** — independent toggles, combinable
- Tracking that **doesn't get confused by crowds**: locks onto one person, recognises them by
  clothing colours, holds still when they're hidden and re-acquires the *same* person
- **Click a person** in the preview window to follow them; Tab / ◀ ▶ to cycle
- **Presets** (up to 12, named): click = go, Ctrl+click or hold = save, optional smooth glide
- **Startup defaults** (toggles, preset to recall, start hidden), soft pan/tilt/zoom limits
- Video for tracking is read **without locking the camera from OBS/Zoom** (OBS WebSocket,
  NDI Webcam, OBS Virtual Camera, or a screen region)
- Optional **global hotkeys** (Ctrl+Alt+Arrows…) that work while OBS/ProPresenter is focused
- **Simulator mode** — try everything without a camera: `run_demo.bat`
- Portable build: a folder you can zip and run on any Windows PC

## Quick start (Windows 10/11)

1. Install Python 3.10+ (3.12 recommended) from python.org if it isn't installed.
2. Double-click **`setup.bat`** (first time only — creates `.venv`, installs packages,
   downloads the person-detection models).
3. Double-click **`run.bat`**. The panel appears at the top-right; the tray icon brings it back.

No camera handy? **`run_demo.bat`** starts the simulator.

### Auto-tracking setup (once)

The tracker needs to *see* the camera without taking it away from OBS/Zoom:

1. In OBS: **Tools → WebSocket Server Settings → Enable WebSocket server** (note the password).
2. In PTZ Controller: **⚙ Settings → Tracking video** → *Tracker video from* = `obs`, enter the
   password, click **Load from OBS** and choose the source that shows the PTZ camera.
3. Turn on **Auto Track** (and **Auto Zoom** if you like). Open the preview (▣) and click the
   person to follow.

Other options (NDI Webcam, OBS Virtual Camera, screen region) are in
[docs/VIDEO_SOURCES.md](docs/VIDEO_SOURCES.md).

## Controls

| Action | Mouse | Keyboard (panel focused) | Global hotkey (optional) |
|---|---|---|---|
| Move | hold D-pad / drag joystick | Arrow keys (combine for diagonals) | Ctrl+Alt+Arrows |
| Zoom | hold − / +, drag slider, wheel on joystick | PgUp / PgDn, + / − | Ctrl+Alt+PgUp/PgDn |
| STOP everything | STOP | Space / Esc | Ctrl+Alt+Space |
| Recall preset *n* | click preset | 1–9 | Ctrl+Alt+1–9 |
| Save preset *n* | Ctrl+click or hold preset | Ctrl+1–9 | — |
| Home (preset 1) | click centre of D-pad (hold = save) | H | — |
| Auto Track / Zoom / Focus | toggles | T / Z / F | Ctrl+Alt+T / Z |
| Next / previous person | ◀ ▶ | Tab / Shift+Tab | — |
| Release target | ✕ or right-click preview | Backspace | — |

Recalling a preset or pressing STOP turns Auto Track off (an explicit operator action wins).

**Gamepad (Xbox / any XInput controller, plug-and-play):** left stick = pan/tilt (analog),
right stick ↕ = zoom, triggers = focus near/far, **B = STOP**, A = Auto Track, Y = Auto Zoom,
X = next person, Back = release target, D-pad ↑→↓← = presets 1–4, Start = Home,
LB/RB = speed −/+.

## Troubleshooting

- **"No camera"** — check the USB cable/power; run `probe_camera.bat` and look at `data\logs\`.
- **Tracking says "No video source"** — set it up as above.
- **Something odd** — run `run_debug.bat` (console + verbose log) and check `data\logs\ptz.log`.

## For developers

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/HARDWARE.md](docs/HARDWARE.md) (what the camera
really does, measured), [docs/DECISIONS.md](docs/DECISIONS.md) and [docs/ROADMAP.md](docs/ROADMAP.md).

```
pip install -r requirements-dev.txt
pytest                                    # unit + closed-loop simulation tests
QT_QPA_PLATFORM=offscreen python tools/ui_smoke.py out/   # headless UI screenshots
build.bat                                 # portable dist\PTZController\
```

Person detection uses [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) (Apache-2.0) ONNX models.

## About

Built by [Ernesto Ilagan IV](https://ernestoilagan.netlify.app), with Claude as coding assistant.
Not affiliated with Logitech.

You may use, change and share this code under the [MIT License](LICENSE). Keep the copyright notice with it.
It comes without a warranty, so test it with your own camera before you rely on it.

Third-party parts keep their own licenses: YOLOX models (Apache-2.0), PySide6 and pynput (LGPL),
obsws-python (GPL-3.0), comtypes, mss and ONNX Runtime (MIT). They are installed by `setup.bat` and are
not part of this repository. If you share a finished build that contains them, their licenses apply to it too.
