# Architecture

```
                ┌──────────────────────── Qt main thread ────────────────────────┐
 mouse/keys ──▶ │ FloatingPanel  PreviewWindow  SettingsDialog  Tray  GlobalHotkeys│
                │          │ leases (set_velocity/release/stop)   ▲ signals        │
                └──────────┼───────────────────────────────────────┼────────────────┘
                           ▼                                       │ CameraState
   ┌──────────── ptz-motion thread ─────────────┐                  │ TrackingSnapshot
   │ MotionController                            │──────────────────┘
   │  leases{axis:{source:(v,expires)}}          │
   │  tick @30 Hz + on every request:            │      ┌──── ptz-tracking thread ────┐
   │   expire leases (watchdog) → pick source    │◀─────│ TrackingEngine               │
   │   → relative speed / absolute step / goto   │lease │  FrameSource.read()          │
   │   → STOP (x2) on release                    │      │  PersonDetector (YOLOX ONNX) │
   │  poll positions → CameraState               │      │  MultiTracker (IoU+colour)   │
   └───────────────┬─────────────────────────────┘      │  TargetLock (crowd-proof)    │
                   │ COM (thread-affine)                │  AutoFramer (pan/tilt/zoom)  │
                   ▼                                    └──────────────▲───────────────┘
          PTZCamera backend                                            │ frames (shared,
          (UvcCamera: IAMCameraControl / IKsControl)                    │  non-exclusive)
                   │ USB control transfers                    OBS WebSocket / NDI Webcam /
                   ▼                                          OBS Virtual Cam / screen
            Logitech PTZ Pro 2  ── video stream ──▶ OBS / Zoom (untouched by us)
```

## Why the camera can be controlled while OBS/Zoom stream it
UVC cameras expose *controls* (pan, tilt, zoom, focus…) on the control endpoint, separate
from the video stream. DirectShow lets a second process instantiate the capture filter and
use `IAMCameraControl` / `IKsControl` **without connecting its output pin**, so no stream is
opened. That's what `camera/uvc_windows.py` does; if DirectShow binding fails it talks to the
driver directly (`CreateFile` on the device path + `IOCTL_KS_PROPERTY`), same properties.

Video *frames* are different: a USB camera stream can usually be opened by one app only.
So tracking reads frames from something that already shares them (`video/sources.py`).

## Motion model
- **Relative mode** (`KSPROPERTY_CAMERACONTROL_PAN_RELATIVE` etc.): the camera moves at a
  signed speed until told 0. Smoothest. Dangerous without discipline → leases, watchdog,
  double stop, optional *hard stop* (re-assert the absolute position).
- **Absolute stepping**: the controller integrates speed into a target position and sends
  absolute positions each tick. Can't run away; resolution limited by the camera's units.
- `auto` picks relative for pan/tilt when the camera offers >1 speed level, absolute for
  zoom/focus when the range is fine-grained (smooth and bounded).
- **Sources/priority**: manual sources (`ui`, `key`, `hotkey`, `gamepad`, `api`) win over
  `tracker`; any manual input pauses tracker motion for `manual_override_s`.
- **goto** (presets): stops relative motion, then absolute moves — instant or smooth
  (smoothstep interpolation over `preset_transition_s`). Manual input cancels a glide.
- Any USB/COM error → camera closed, stops re-sent on reconnect (0.5 s, then every 2 s).

## Tracking pipeline
1. **Detector**: YOLOX-tiny/nano ONNX @416 (person class only). onnxruntime CPU with
   ~1/3 of the cores (OBS needs the rest); falls back to OpenCV DNN.
2. **Tracker**: constant-velocity prediction; cost = geometry (IoU, centre distance, size)
   blended with appearance (H-S histograms of upper/lower body); greedy matching; tracks
   coast up to 1.5 s.
3. **TargetLock**: follows one ID. Appearance template captured at lock; if the ID starts
   looking like someone else (ID swap when crossing) → LOST instead of following them.
   LOST: hold still and search by appearance for `reacquire_s`, preferring people near the
   last position; never switches to a different-looking person unless
   `repick_after_lost_s` > 0. Short occlusions (≤3 frames) coast on the prediction.
4. **AutoFramer**: error = (face point − desired point); dead zone with hysteresis;
   proportional speed (boost near edges), slower when zoomed in; slew-rate limited.
   Auto-zoom only when centred & stable; widens fast when the target nears an edge.
   Lost → stop; optionally zoom out after `lost_zoom_out_s`; optionally Home after
   `lost_home_s`.
5. Output = leases with TTL ≈ 3 frames: if tracking stalls, the camera stops.

## Extension points
| Want | Do |
|---|---|
| New camera protocol (VISCA-IP, ONVIF, V4L2) | implement `camera.base.PTZCamera`, register in `camera/registry.py` |
| New frame source (NDI SDK, RTSP) | subclass `video.sources.FrameSource`, add to `create_source` + settings choices |
| New controller input (gamepad, MIDI, Stream Deck, web remote) | call `MotionController.set_velocity(..., source="gamepad")` with heartbeats; `release()` on let-go |
| New setting | dataclass field in `config.py` + a line in `ui/settings_dialog.FIELDS` |

## Files at runtime
`data/` (dev) or `%APPDATA%\PTZController\` (installed) or `<exe dir>\data` (portable):
`config.json`, `logs/ptz.log`, `logs/probe-*.json`, `instance.lock`.
