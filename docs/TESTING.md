# Testing

## Automated (any OS, no hardware)
```
python -m pytest -q
```
- `tests/test_motion.py` — stop on release, double stop, watchdog, heartbeat, tap nudge,
  panic stop, manual-over-tracker, speed scaling, absolute stepping bounds, goto/capture,
  goto cancel, reconnect, soft limits.
- `tests/test_tracking.py` — appearance, ID persistence when people cross, lock not stolen
  by a crowd, appearance re-acquisition, click/cycle selection, framer directions, and the
  **closed-loop simulation** (simulated camera follows a walking person).

Headless UI: `QT_QPA_PLATFORM=offscreen python tools/ui_smoke.py /tmp/shots` → panel.png,
preview.png, panel_joystick.png.

## Hardware checklist (PTZ Pro 2, Windows)
Run in order; note results in docs/HARDWARE.md.

1. `setup.bat` → `data/logs/setup-ok.txt` lists package versions.
2. `probe_camera.bat` (read-only) → `data/logs/probe-latest.json`.
3. `probe_camera_move.bat` (camera moves & returns).
4. `run_debug.bat`, then:
   - [ ] Panel shows "Logitech PTZ Pro 2", green dot.
   - [ ] Hold each D-pad direction 1 s → moves; release → stops at once (no drift).
   - [ ] Diagonals; slide finger around the pad changes direction smoothly.
   - [ ] Quick tap → small nudge.
   - [ ] Speed slider 10 vs 100 visibly different.
   - [ ] Zoom +/− hold & release stops instantly; slider jumps to a zoom level.
   - [ ] Auto Focus off → Near/Far work; on → camera refocuses.
   - [ ] Presets: Ctrl+click save 1–3, recall each; rename; restart app → presets kept.
   - [ ] STOP during a long move stops immediately.
   - [ ] Pull the USB cable while moving → app shows "No camera"; replug → reconnects, no motion.
   - [ ] Same tests **while OBS and Zoom show the camera** — their video must not freeze.
5. Tracking (OBS WebSocket source):
   - [ ] Preview shows boxes on people; click one → green "FOLLOWING".
   - [ ] Auto Track follows walking person calmly; no jitter when they stand still.
   - [ ] Second person walks past / stands next to target → still follows the target.
   - [ ] Target walks behind something → "LOST - holding" → re-acquired when back.
   - [ ] Touching any control pauses tracking motion; STOP turns it off.
   - [ ] Auto Zoom frames a medium shot; widens when the person moves fast.
   - [ ] CPU usage acceptable while OBS streams (Task Manager).
