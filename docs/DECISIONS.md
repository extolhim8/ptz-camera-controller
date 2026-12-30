# Decisions (lightweight ADRs)

Add new decisions at the bottom: context → decision → consequences.

### D1. Python 3.10+ with PySide6 (Qt 6)
Owner knows Python; Qt gives frameless always-on-top tool windows, tray, high-DPI, and a
path to macOS/Linux. PyInstaller onedir makes a portable folder. Cost: ~250 MB bundle.

### D2. Camera control through DirectShow COM, not the video stream
`IAMCameraControl`/`IKsControl` on the capture filter work while OBS/Zoom stream the
camera. Implemented with `comtypes` (no compiled extension). Media Foundation would also
work; DirectShow is simpler and gives the same KS properties.

### D3. Every move is a lease (TTL + heartbeat), stops sent twice
Directly addresses the runaway bug of the previous app and protects against lost mouse-up,
UI freezes, tracker crashes and dropped USB transfers.

### D4. Relative mode for pan/tilt when the camera has speed levels; absolute stepping otherwise
Relative = smooth camera-native ramps. Absolute stepping = bounded but coarse (DirectShow
degrees). Configurable per axis; to be confirmed on hardware (Phase 1).

### D5. YOLOX ONNX (Apache-2.0) for person detection
Ultralytics YOLO models are AGPL-3.0, awkward for redistribution. YOLOX-tiny/nano run on CPU
via onnxruntime or OpenCV DNN. Models downloaded by setup (not in git).

### D6. Crowd-proof targeting via colour histograms first
Clothing colour (H-S histograms, upper body weighted) is cheap and works on stage; target
lock never auto-switches to a different-looking person. If similar clothing causes trouble,
add an ReID model (OSNet ONNX) behind the same `appearance` interface.

### D7. Tracker video via OBS WebSocket by default
OBS already owns the camera; its WebSocket `GetSourceScreenshot` gives frames of the camera
*source* regardless of the live scene, with no extra drivers. NDI Webcam / Virtual Cam /
screen region are alternatives.

### D9. Diagonals by time-sharing pan and tilt (2026-11-28)
usbvideo maps PAN_RELATIVE and TILT_RELATIVE onto one UVC control, so a move on one axis stops
the other, and PANTILT_RELATIVE isn't exposed. Alternating the axes in short slices (time split
by the joystick angle) looks continuous on video because the camera coasts through each switch.
"dominant" (move only the stronger axis) stays available as a setting.

### D10. Zoom: glide + predicted stop, hops in the camera's "sticky" zone (2026-11-28)
The PTZ Pro 2 has absolute zoom only and reads back its target. Above ~475 a new target takes
effect at once, so one glide command plus a predicted stop target gives smooth zoom that stops
on release. Below ~475 a moving lens defers new targets, so the app zooms there in short hops
(overshoot ≤ one hop) instead of a long glide that would run on for seconds and come back.
Curves come from video calibration (`tools/motion_test.py --zoomcal`), stored per model in
`MODEL_QUIRKS`.

### D11. Pan/tilt presets stored in the camera (Logitech extension unit) (2026-11-28)
The camera can't report pan/tilt, so dead-reckoning would drift. Logitech's peripheral XU keeps
8 presets in the camera, exact by construction, and they match the IR remote's buttons 1–3.
The interface facts (GUID, selector, values) come from public sources (xMRi/PTZControl, GPL-3.0,
and cameractrls); our implementation is our own — no code copied. Cameras without it keep
software presets (absolute positions where readable, otherwise zoom/focus only).
