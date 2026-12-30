# Video sources for tracking

The PTZ *controls* never need the video stream. Tracking does need pictures, and a USB
camera stream normally belongs to one app (OBS or Zoom). Pick a source that shares it:

| Source | Setting | Blocks OBS/Zoom? | Setup | Notes |
|---|---|---|---|---|
| **OBS WebSocket** (recommended) | `obs` | No | OBS → Tools → WebSocket Server Settings → enable; copy the password into Settings › Tracking video; *Load from OBS*; pick the PTZ source | Works whatever scene is live (it screenshots the *source*). ~10–15 fps at 640 px is plenty. |
| NDI Webcam | `device` → `NDI Webcam Video 1` | No | DistroAV: Tools → DistroAV NDI Settings → enable *Main Output* or a *Filter output* on the camera source; NDI Tools "Webcam Input" maps it to "NDI Webcam Video N" | Needs the free NDI Tools. |
| OBS Virtual Camera | `device` → `OBS Virtual Camera` | No | OBS 30+: Start Virtual Camera ⚙ → Output type **Source** → the PTZ camera | Zoom may also want the virtual cam — only one output type at a time. |
| Screen region | `screen` | No | Settings › Tracking video › Screen region › Pick… and drag around OBS's preview of the camera | Universal fallback; region must stay visible. |
| Direct | `direct` | **Yes** | — | Only when nothing else uses the camera (e.g. testing). |
| Simulator | `mock` | — | `run_demo.bat` | For trying the app without hardware. |

Tips
- Keep the analysis width at 640 and 10–15 fps: tracking quality doesn't improve much
  above that, and OBS needs the CPU for encoding.
- If the tracker sees overlays (lower thirds) from the *program* output, use a source-level
  method (OBS WebSocket or Virtual Camera *Source* mode) instead.
