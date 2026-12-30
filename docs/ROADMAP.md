# Roadmap

Legend: `[x]` done · `[~]` in progress / built but unverified on hardware · `[ ]` todo

## Phase 0 — Foundation (2026-11-28)
- [x] Repository, roadmap, first documents
- [x] Camera interface + Windows UVC/DirectShow backend + simulator backend
- [~] UVC backend verified on the PTZ Pro 2 (needs `probe_camera_move.bat` run)
- [x] MotionController: leases, watchdog, double stop, tap-nudge, absolute stepping, soft limits,
      manual-over-tracker priority, smooth goto, reconnect — unit tested
- [x] Floating panel: D-pad + joystick, speed, zoom slider/buttons, focus, toggles, presets, STOP
- [x] Settings dialog (generated), startup defaults, tray, single-instance lock
- [x] Tracking: YOLOX detector, multi-person tracker, crowd-proof TargetLock, AutoFramer, engine
- [x] Closed-loop simulator test (camera follows a walking person)
- [x] Video sources: OBS WebSocket, DirectShow device (NDI Webcam / OBS Virtual Cam), screen, direct, mock
- [x] Global hotkeys (optional, pynput); keyboard shortcuts
- [x] setup/run/probe/build scripts, PyInstaller spec (portable folder)

## Phase 1 — Hardware validation (PTZ Pro 2)  ← IN PROGRESS
- [x] setup + probes; results in HARDWARE.md (BindToObject E_NOINTERFACE → dshow-unk transport)
- [x] Relative flags: 0x12 works, 0x2 = runaway (old app's bug); no pan/tilt read-back; one speed
- [x] Smooth continuous manual pan/tilt; Speed slider = tap step; verified stop on release
- [x] Zoom timing curve measured; zoom glide + predicted stop implemented
- [x] Zoom calibrated from video; glide above ~475, hops in the camera's "sticky" wide zone (2026-11-28)
- [x] Zoom re-measured: out/in above zone ≈ video latency; zone ≤ 1 hop; hop length + gap in Settings
- [x] Hands-on feedback + open questions answered (2026-12-11 → v0.3.0)
- [x] Click = one step / hold = move (pan, tilt, zoom), measured smallest step (feel_test 2026-12-11)
- [x] Smooth real diagonals (alternate START commands, no STOP between; 94–100 % both axes)
- [x] Startup never moves the camera (tests/test_startup.py)
- [x] Zoom hold without pauses, live slider, STOP within ~0.5 s everywhere (2026-12-12)
- [ ] Check v0.3.0 by hand: diagonal start, zoom hold, slider, compact, Settings, loader
- [ ] "Laggy when zoomed in": get a phone video / exact symptom (camera slows pan itself when zoomed)
- [x] Diagonals: no combined command; "smooth" mode blends both motors (2026-12-11)
- [x] Pan/tilt presets: 8 presets stored in the camera via the Logitech extension unit (xu_test 18:26)
- [x] Preset recall accuracy: within 0.6–3 px (xu_test 18:37)
- [ ] Confirm controls work while OBS + Zoom are streaming the camera
- [~] Auto-zoom (tracker) through the sticky zone: uses the seamless hops now (2026-12-12, simulator; check in a rehearsal)
- [ ] Verify zoom/focus ranges; zoom slider feel; autofocus toggle

- [x] Portable build v0.2.0, ran on another PC
- [x] Portable build v0.3.0 with startup loader (exe checked on the laptop, camera connects)

## Phase 2 — Tracking in the real room
- [ ] OBS WebSocket source end-to-end in a real service; measure fps/latency/CPU while streaming
- [ ] Alternative: NDI Webcam Video source via DistroAV
- [ ] Tune framing defaults (dead zone, gain, headroom, shot sizes) during a service
- [~] Latency compensation + own-motion compensation in the framer (v0.3.1, simulator; confirm on the camera)
- [ ] Ego-motion compensation in the multi-person tracker (IDs during fast pans)
- [ ] Face/head detector for better headroom when people are close
- [ ] Stage zones (only track people inside the pulpit area); "ignore" zones
- [ ] Optional ReID model (OSNet ONNX) if colour matching is not enough (similar clothes)
- [ ] GPU (onnxruntime-directml) option

## Phase 3 — More control surfaces & cameras
- [~] Xbox/USB gamepad (XInput) — analog sticks are ideal for PTZ (built 2026-11-28, untested on a real pad)
- [ ] Phone/tablet web remote over LAN (operator not at the laptop)
- [ ] Stream Deck / MIDI / OBS hotkey integration; OBS plugin or OBS scene → preset link
- [ ] Multiple cameras (one controller per camera, camera selector in panel)
- [ ] VISCA over IP / serial backend (PTZOptics, Sony, Avonic, many NDI PTZs)
- [ ] ONVIF backend (IP cameras)
- [ ] Linux (V4L2) / macOS (UVC) backends

## Phase 4 — Distribution
- [x] Portable zip via `build.bat` tested on a second PC (v0.2.0, 2026-12-11)
- [ ] Installer (Inno Setup), start-with-Windows option
- [ ] Versioning + CHANGELOG + GitHub releases
