Unattended (no "press any key") versions of the root .bat files.
For test runs that nobody has to watch. Results go to data\logs\ (last-*-console.txt, probe-latest.json, ptz.log).

| Script | What it does (camera moves unless noted) | Result file |
|---|---|---|
| probe.bat / probe_move.bat / probe_speed.bat / probe_calib.bat | capability probe / move tests / speed / old zoom timing | probe-latest.json, last-probe*-console.txt |
| ks_direct.bat | raw KS property tests (combined PANTILT_RELATIVE) | ksdirect-latest.txt |
| motion_test.bat | diagonals (share vs dominant) + zoom release accuracy, video-measured, ~6 min | motiontest-latest.txt/.csv |
| zoom_cal.bat | zoom magnification table + glide curves + interrupt tests, ~6 min | zoomcal-latest.json, last-zoomcal-console.txt |
| zoom_test.bat | zoom release accuracy with the app's logic + interrupt tests, ~8 min | last-zoomtest-console.txt |
| xu_test.bat | Logitech camera presets (slot 8 only) round trip, ~1.5 min (`--steps` for step moves) | xutest-latest.txt |
| zoom_quick.bat | read-only XU probe + start-delay cancel test, ~2 min | xuprobe-latest.txt, last-zoomquick-console.txt |
| pt_probe.bat | read-only: do XU values follow pan/tilt? ~25 s | ptprobe-latest.txt |
| run_debug.bat | the app with debug logging | ptz.log |

All need the camera video free (close OBS/Zoom/Camera app) except probe.bat and run_debug.bat.
