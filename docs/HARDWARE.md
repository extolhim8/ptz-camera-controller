# Hardware notes

Every fact here should say where it came from (spec sheet, probe file, observation).

## Logitech PTZ Pro 2 (primary camera)
| Fact | Value | Source |
|---|---|---|
| Windows name | `PTZ Pro 2` | Settings › Cameras, 2026-11-28 |
| USB VID:PID | 046D:085F | Logitech tech specs; `KNOWN_MODELS` |
| Pan / tilt range | ±90° / +35° −45° | Logitech tech specs |
| Zoom | 10x HD zoom, autofocus | Logitech tech specs |
| UVC | 1.5, H.264 hardware encode, 1080p30 max | Logitech tech specs |
| Presets stored in the camera | **8 slots** via the Logitech *peripheral* extension unit (XU GUID `FFE52D21-8030-4E2C-82D9-F587D00540BD`, KS topology node **6**, reached through the normal `dshow-unk` IKsControl). Selector 2 (1 byte): 3 = home, 3+n = save slot n, 11+n = go to slot n (n = 1..8). Slots 1–3 are the IR remote's preset buttons. Recall moves pan, tilt AND zoom; zoom read-back changes to the preset's zoom at once. | xu_test 2026-11-28 18:26; interface facts from xMRi/PTZControl + cameractrls |
| Preset recall accuracy | within **0.6–3 px** of the saved view (320×180 image; at 1× and 3.5× zoom), settled after 3.5–4.5 s. The move pauses mid-way, so "picture still" is not "done" — wait ≥ 4.5 s. | xu_test 18:37 (2 trials, 12 s sampling) |
| Live position read-back | **none**: no Logitech XU value (device-info, video-pipe, peripheral) changes during pan, tilt or zoom moves | xu_probe 18:45, pt_probe 18:47 (read-only) |
| Step moves (XU selector 1) | 4 bytes `[0, pan int8, 0, tilt int8]`; tilt ±1 ≈ 11 px per step at wide (320 px image). Pan steps too large to measure reliably. Not used by the app. | xu_test 18:26 |
| Opening the controls | `BindToObject(IID_IBaseFilter)` → **E_NOINTERFACE**; `BindToObject(IID_IUnknown)` then QI `IAMCameraControl` works (`dshow-unk`), so does manual `CoCreateInstance(CLSID_Proxy)`+`Load` | probe 2026-11-28 14:58, 15:02 |
| Absolute pan / tilt / pantilt | **not supported** (0x80070490) — the camera can't report or go to a pan/tilt position | probe 15:02 |
| Relative pan / tilt | supported, range **1..1 = one fixed speed** (≈ 44 px/s on a 320 px wide image at wide zoom ≈ 12°/s) | probe 15:02 (video-measured) |
| Relative call that works | `IAMCameraControl::Set(PAN_RELATIVE, ±1/0, flags)` with flags **0x12, 0x10 or 0x0**. Via IKsControl (filter-level) → 0x8007007A (needs node addressing) | probe 15:02 |
| ⚠ Flags 0x2 (MANUAL) | camera moves but **ignores STOP** — keeps running to the end stop. This is the old app's runaway bug. Never use. | probe 15:02 (video drift 54 px after stop) |
| Direction | +1 = pan right / tilt up | video shift sign |
| Diagonals | pan and tilt share ONE control in usbvideo (no combined command). **A STOP on one axis brakes the motion**, so the old "share" mode (stop-first slices) looked like a ladder. **Alternating only the two START commands** (`set_rel(PAN,±1)`, `set_rel(TILT,±1)`, no 0 in between) runs **both motors at once** = a real smooth diagonal: 98–100 % of frames move both ways, angle spread 2–9°, pan ~38 px/s + tilt ~59 px/s (= their single-axis speeds), at cycles 40–300 ms. **Start:** at a 40 ms cycle both motors start in the same video frame; at 80–200 ms one of them often starts 60–90 ms earlier ("left first, then diagonal"; motiontest-latest.csv 2026-12-11 14:49). App: diagonal_mode "smooth", 40 ms cycle. (Earlier note "pan=1 tilt=1 → only tilt" came from stop-first sequences.) | feel_test 2026-12-11 14:28 (--diag); live test 15:30; motion_test 18:12 |
| Smallest tap (start → N ms → stop) | at wide zoom: under ~30 ms usually **nothing**; pan 45–90 ms = always ~2 px of a 320 px frame (≈0.6 % width, the camera's smallest step), 130 ms ≈ 5 px; tilt is coarser and erratic below 90 ms: 90 ms ≈ 5.6 px (≈3 % of the height). At zoom 1000: pan 60–90 ms ≈ 2.5–3 px (camera slows pan itself); tilt 60 ms 0–6 px, 90 ms 2–37 px (noisy at 10×). → click step = 90 ms (Step slider 1). | feel_test 2026-12-11 14:28 (--taps) |
| Logitech XU step command (selector 1) | useless for control: one pan step swings ~175 px (over half the picture, ~2.2 s of motion); tilt step ~15 px; a (+1,+1) step moves pan only. | feel_test 2026-12-11 14:27 (--steps) |
| Pan speed over a long hold | **the camera speeds up by itself**: ~25–37 px/s for the first ~2 s, then ~80 px/s (≈2.2×) until the end stop, both directions; constant along the range otherwise. End stop to end stop ≈ 9.2 s, ≈ 631 px ≈ 2 picture widths (≈ ±90°). This is the "faster from ~25 %" seen by hand (starting at the far left). Re-sending the same command every 1 s does NOT reset the speed-up. | feel_test 2026-12-11 14:42 (--sweep2, ORB, 30 fps, 0 unmatched), 14:44 (--ramp) |
| Following people: delay and speed | command → visible movement 0.22–0.36 s, stop → picture rests ~0.2 s (camera video directly; OBS and detection come on top). Pan per second in picture widths: zoom 100: 0.13 for ~2 s, then 0.25; zoom 250: 0.30 → 0.59; zoom 450: 0.48, no fast phase within 2.6 s. Tilt in picture heights: ~0.39 up / 0.30 down at 100, ~1.0 / 0.7 at 250, ~1.75 / 1.2 at 450. **A pause of only 0.1 s restarts the slow phase**; stop+start without a pause doesn't. So pulses keep the camera slow forever. | feel_test --follow 2026-12-12 10:41 |
| Small absolute zoom steps | precise and quick: 100→104 = 1.041× in 0.3 s, 100→108 = 1.081×, 600→630 = 1.047×; inside the sticky zone too (300→330 = 1.094× in 1 s). → zoom click = +6 % magnification. | feel_test 2026-12-11 14:28 (--zoomtaps) |
| Combined PANTILT_RELATIVE | **not available**: filter-level 0x80070490/winerror 1168 (not found) for 0x12/0x10/0; node-addressed 1170 | ks_direct 18:02 |
| KS buffer size | driver returns 40 bytes for camera-control GET (S2 layout); 36-byte buffers fail with 0x7A / winerror 122 | ks_direct 15:41 |
| Zoom magnification | **linear in zoom units**: 150 = 1.50×, 200 = 1.99×, 380 = 3.72×, 530 = 5.06×, 720 = 6.88×, 1000 = 9.53× | motion_test --zoomcal 18:18 (video, ORB scale) |
| Zoom glide (one command 100→1000) | lens starts after 0.28 s, then 115 @0.52 s, 150 @1.67, 200 @2.74, 270 @3.58, 380 @4.53, 530 @5.56, 720 @6.58, 1000 @7.95 (≈ constant magnification rate ~0.3 ln/s). 1000→100: starts after 0.23 s, 850 @0.67, 620 @1.88, 450 @2.58, 320 @3.67, 200 @4.92, 100 @7.9 | zoomcal 18:18 |
| Zoom stop with the app (glide + hops) | release error (picture keeps zooming after release): zoom-out +0.08…+0.14 s, zoom-in above the zone ≈ +0.05…+0.14 s (≈ video latency). Inside the zone: 0…+3 units usually; worst case one full hop (~+55 units ≈ 20 %) when released just after a hop started. Hop pauses: 20 % of frames (no gap) / 33 % (0.2 s gap). | motion_test 18:28, 18:39 |
| ✔ Zoom hops can flow into each other | In the sticky zone the camera keeps the LATEST target and goes on to it when the lens stops. Sent while the hop before still runs (0.2–0.3 s before its end), the lens goes on with **no visible pause**: chains of 0.3–0.6 s hops are as smooth and fast as one glide (0–1 % still frames in, 5–14 % out incl. the end; ~0.045 s lost per hop in, ~0.02 s out). Sent only after the stop: ~0.5 s rest at every hop. App: 0.4 s hops queued 0.25 s early → holding − / + 0 % pauses, rests 0.3–0.7 s after release (incl. ~0.1 s video delay); STOP during a slider zoom 145 → 164 within 0.5 s. | feel_test --zoomstop / --zoomchain, motion_test --zoom, 2026-12-12 09:05–09:40 |
| What does NOT stop a moving lens in the zone | a new target, pan STOP + target, autofocus on, saving/recalling a camera preset. Native zoom-relative (id 13) is rejected (0x80070490). | feel_test --zoomstop / --zoomchain 2026-12-12 |
| Zoom start-delay cancel | a new target sent 0.12–0.3 s after a command (lens not yet moving, inside the zone) is ALSO deferred: the lens runs the whole move and comes back. A started hop can't be cancelled. | zoom_quick 18:45 |
| ⚠ Zoom "sticky" zone | **below ≈475 a moving lens ignores new targets** until it leaves the zone (then goes to the latest target) or stops. E.g. 100→1000 then "go 250" at 1 s: lens runs on to 474 (5.5 s), then back to 251. Above 475 new targets take effect at once. Old point-to-point timings (probe --calib 15:38) were not glide timings. | zoomcal interrupt tests 18:18; motion_test 18:12 |
| Pan speed vs zoom | camera slows pan when zoomed (~9°/s at 100 → ~3.6°/s at 1000; image-measured, approx.) | probe --speed 15:21/15:25 |
| Zoom | absolute **100..1000** step 1 (read-back returns the target immediately); no relative zoom | probe |
| Focus | absolute 0..255, auto supported (auto on by default) | probe |
| Exposure | −11..−2, auto | probe |
| White balance | 2000..7500 K, auto | probe |
| Brightness/contrast/saturation/sharpness | 0..255 (128); gain 0..255; backlight comp 0..1 | probe |
| IR remote presets | 3 on the remote (hold 3 s to save) = camera slots 1–3 above | Logitech setup guide |

(The older **PTZ Pro** is believed to be 046D:0853 — unverified.)

## Windows UVC control cheat-sheet
- `IAMCameraControl` ids 0–6: Pan, Tilt, Roll, Zoom, Exposure, Iris, Focus (absolute)
- `KSPROPERTY_CAMERACONTROL_*` ids: 9 PANTILT, 10 PAN_RELATIVE, 11 TILT_RELATIVE,
  13 ZOOM_RELATIVE, 16 FOCUS_RELATIVE, 17 PANTILT_RELATIVE (two values)
- Flags: AUTO 0x1, MANUAL 0x2, RELATIVE 0x10. Which flags a driver wants for the relative
  ids varies — `UvcCamera._set_relative_prop` discovers it; `probe_camera_move` reports it.
- Relative value = signed speed; **0 = stop**. A driver/camera that never receives 0 keeps
  moving to the end stop (the bug in the old controller).
- usbvideo.sys converts UVC units; DirectShow pan/tilt are usually whole degrees.

## Probe log
| Date | File | Notes |
|---|---|---|
| 2026-11-28 14:44 | probe-20261128-144434/-144505 | BindToObject(IBaseFilter) E_NOINTERFACE; enumeration OK |
| 2026-11-28 14:58 | probe-20261128-145804 | dshow-unk / dshow-manual open OK; pan absolute unsupported |
| 2026-11-28 15:02 | probe-20261128-150230 | movement + video: flags 0x12/0x10/0 stop, 0x2 runs away; single speed |
| 2026-11-28 18:02 | ksdirect-latest.txt | PANTILT_RELATIVE not found at any level (1168/1170) → software diagonals |
| 2026-11-28 18:12 | motiontest (diag + zoom) | diagonal share smooth; zoom stop errors huge below ~475 (old knots) |
| 2026-11-28 18:18 | zoomcal-latest / console | magnification table, glide curves, sticky zone found |
| 2026-11-28 18:26 | xutest-latest.txt | Logitech XU on node 6: 8 camera presets work (zoom restored) |
| 2026-11-28 18:37 | xutest-latest.txt | preset recall within 0.6–3 px, 3.5–4.5 s |
| 2026-11-28 18:39 | motiontest-latest.txt | diagonals re-confirmed; zoom with 0.2 s hop gap (more pause, fewer overshoots) |
| 2026-11-28 18:45 | xuprobe-latest.txt, last-zoomquick-console.txt | no live read-back in any XU; start-delay can't cancel a zone move |
| 2026-11-28 18:47 | ptprobe-latest.txt | peripheral XU values constant during pan/tilt/zoom |
| 2026-12-11 14:27–14:50 | feeltest-latest.txt, last-feeltest-console.txt | taps, XU steps, fast diagonals (smooth!), small zoom steps, pan sweep (speed-up after ~2 s) |

