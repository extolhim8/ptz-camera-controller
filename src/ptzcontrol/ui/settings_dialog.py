"""Settings dialog, generated from the config dataclasses + the FIELDS metadata below.

Every setting explains itself: under each control there is always-visible text with what it does,
what low / high values (or the chosen option) mean, and the recommended value.

To expose a new setting: add it to config.py, then add one ``(section, field, options)`` line to a
group in FIELDS. "Recommended" is always the default in config.py, so it can't go out of date.

Options
    label     short name in plain English
    tip       the explanation under the control (and the hover help); simple <b>/<i> is fine
    why       a few words after "Recommended: <value>"
    rec       text to show instead of the default value after "Recommended:" (e.g. empty texts)
    adv       hidden until "Show advanced settings" is ticked
    choices   [(stored value, readable name, what this choice means), ...]
    min, max, step   in config units;   scale = config units -> shown units (100 for %)
    unit      shown after the number (" ms", " %");   zero = word shown instead of 0 ("never")
    levels    [(up to this shown value, what it means), ...] -> "Now: ..." in the explanation
    slider    show a slider next to the number
    show_if   (section, field, (values, ...)): only show the row while another setting has that value
    personal  depends on this PC: never counted as "different from the recommended value"
    optional  a limit that can be off (None);   start = first value when switched on
    kind      special editors: camera, video_device, obs_source, screen_rect
"""
from __future__ import annotations

import copy
import dataclasses
import logging
import re
from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractSpinBox, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QSlider, QTabWidget, QToolButton, QVBoxLayout,
                               QWidget)

from ..config import AppConfig
from . import style

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

log = logging.getLogger(__name__)

CONTROL_W = 344          # width of the column with the controls (so all rows line up)
LIMIT_MIN, LIMIT_MAX = -100_000, 100_000

GROUP_NOTES: dict[str, str] = {}


def _group(title: str, rows: list, note: str = "") -> list:
    """Rows shown together under one heading (with an optional line of text below the heading)."""
    for _section, _name, opts in rows:
        opts["group"] = title
    if note:
        GROUP_NOTES[title] = note
    return rows


_AUTO = ("auto", "Automatic", "The app picks what suits your camera.")
_FROM_OBS = ("video", "source", ("obs",))

FIELDS: dict[str, list[tuple[str, str, dict]]] = {
    # ------------------------------------------------------------------------------------ Camera
    "Camera": [
        *_group("Your camera", [
            ("camera", "device", dict(
                label="Camera to control", kind="camera", personal=True,
                tip="Which camera this app moves. Leave it empty and the app uses the first PTZ camera it "
                    "finds. Choose a name only if you have more than one PTZ camera.",
                rec="leave it empty (found automatically).")),
        ]),
        *_group("Direction", [
            ("camera", "invert_pan", dict(
                label="Swap left and right",
                tip="Turn this on if the camera goes right when you press left.",
                why="only turn it on if the directions are wrong.")),
            ("camera", "invert_tilt", dict(
                label="Swap up and down",
                tip="Turn this on if the camera goes down when you press up, for example when it hangs "
                    "upside down from the ceiling.",
                why="only turn it on if the directions are wrong.")),
        ]),
        *_group("How the app talks to the camera", [
            ("camera", "backend", dict(
                label="Camera type", adv=True, why="finds the PTZ Pro 2 by itself.",
                choices=[("auto", "Find it automatically", "The app looks for a PTZ camera on this PC."),
                         ("uvc", "USB camera on Windows", "Only looks for USB cameras, like the PTZ Pro 2."),
                         ("mock", "Pretend camera (practice)",
                          "No real camera moves. For trying the app without the camera.")])),
            ("camera", "pan_tilt_mode", dict(
                label="Left / right / up / down", adv=True, why="right for the PTZ Pro 2.",
                choices=[_AUTO,
                         ("relative", "Run the camera's motor",
                          "The motor runs until it gets a STOP. The PTZ Pro 2 can only do it this way."),
                         ("absolute", "Go to positions",
                          "Moves in small position steps. Only for cameras that report where they point "
                          "(not the PTZ Pro 2).")])),
            ("camera", "zoom_mode", dict(
                label="Zoom", adv=True, why="right for the PTZ Pro 2.",
                choices=[_AUTO,
                         ("relative", "Run the zoom motor",
                          "The zoom runs until it gets a STOP. The PTZ Pro 2 can't do this."),
                         ("absolute", "Go to an exact zoom", "The PTZ Pro 2 works this way.")])),
            ("camera", "focus_mode", dict(
                label="Focus", adv=True, why="right for the PTZ Pro 2.",
                choices=[_AUTO,
                         ("relative", "Run the focus motor", "Only for cameras that support it."),
                         ("absolute", "Go to an exact focus", "The PTZ Pro 2 works this way.")])),
        ], note="Change these only if a camera doesn't react. Automatic is right for almost every camera."),
    ],
    # ------------------------------------------------------------------------------------ Moving
    "Moving": [
        *_group("Click or hold", [
            ("motion", "speed", dict(
                label="Step (how far one click moves)", min=1, max=100, slider=True,
                tip="Same as the Step slider on the main panel. On the PTZ Pro 2 it sets how far <b>one "
                    "click</b> moves: 1 = smallest step, 100 = biggest. Holding always moves at the camera's "
                    "one fixed speed. (On other cameras this is the moving speed.)",
                why="use 1 for very fine framing.",
                levels=[(10, "a tiny step"), (35, "a small step"), (65, "a medium step"), (100, "a big step")])),
            ("motion", "tap_hold_ms", dict(
                label="A click is shorter than", min=0, max=1000, step=50, unit=" ms", zero="off",
                tip="A <b>shorter</b> press is a click = one small step. A <b>longer</b> press keeps moving until "
                    "you let go. Higher = easier to click, but holding starts later. 0 = always move at once.",
                why="a quarter of a second.",
                levels=[(0, "every press moves at once"), (199, "only very quick presses are clicks"),
                        (350, "a normal click is one step"), (1000, "holding starts late")])),
        ]),
        *_group("Diagonals", [
            ("motion", "diagonal_mode", dict(
                label="Corner arrows", why="measured on the PTZ Pro 2.",
                choices=[("smooth", "Smooth diagonal",
                          "Moves both ways at once: a real diagonal."),
                         ("dominant", "One direction at a time",
                          "Only the direction you push the most moves: left/right or up/down, never both.")])),
            ("motion", "diagonal_cycle_ms", dict(
                label="Diagonal rhythm", min=40, max=300, step=10, unit=" ms", adv=True,
                tip="For the smooth diagonal the app switches between left/right and up/down this quickly. "
                    "Lower = both directions start together. Higher = one may start a little before the other.",
                why="measured on the PTZ Pro 2.")),
        ]),
        *_group("Size of a click step", [
            ("motion", "step_min_ms", dict(
                label="Smallest step (Step at 1)", min=40, max=1000, step=10, unit=" ms", adv=True,
                tip="How long the motor runs for one click when the Step slider is at 1. Below about 60 ms the "
                    "PTZ Pro 2 often doesn't move at all.",
                why="always gives the PTZ Pro 2's smallest step.")),
            ("motion", "step_max_ms", dict(
                label="Biggest step (Step at 100)", min=50, max=2000, step=50, unit=" ms", adv=True,
                tip="How long the motor runs for one click when the Step slider is at 100. Higher = bigger jumps.",
                why="half a second.")),
            ("motion", "min_move_ms", dict(
                label="Shortest nudge", min=0, max=500, step=10, unit=" ms", adv=True,
                tip="One click on focus Near / Far (and on the arrows of cameras with adjustable speed) lasts at "
                    "least this long. Higher = a bigger nudge.",
                why="a small, visible nudge.")),
        ]),
        *_group("Safety", [
            ("motion", "hold_timeout_ms", dict(
                label="Emergency stop after", min=150, max=2000, step=50, unit=" ms", adv=True,
                tip="If the controls stop answering while the camera is moving (for example the PC freezes for a "
                    "moment), the camera is stopped after this time. Lower = stops sooner, but a busy PC may "
                    "interrupt normal moves.",
                why="quick and reliable.")),
            ("motion", "double_stop", dict(
                label="Send STOP twice", adv=True,
                tip="Every stop is sent two times, in case one gets lost on the way to the camera.",
                why="please keep this on.")),
            ("motion", "hard_stop", dict(
                label="Hold the position after a stop", adv=True,
                tip="After a stop, also tell the camera to stay exactly where it is. Only for cameras that report "
                    "their position. It does nothing on the PTZ Pro 2.",
                why="not needed for the PTZ Pro 2.")),
        ]),
        *_group("Short pulses", [
            ("motion", "tracker_pulse_below", dict(
                label="Auto Track: pulses below", min=0, max=1, step=0.05, scale=100, unit=" %", zero="off",
                adv=True,
                tip="When Auto Track needs less speed than this, it moves in short pulses. Higher = more gentle "
                    "pulses. Lower = more full-speed moves. 0 = never pulse.",
                why="gentle small corrections.")),
            ("motion", "manual_pulse_below", dict(
                label="Your own moves: pulses below", min=0, max=1, step=0.05, scale=100, unit=" %", zero="off",
                adv=True,
                tip="The same for moves you make yourself. It imitates a slower speed, but the picture moves in "
                    "small jerks.",
                why="your moves stay smooth.")),
            ("motion", "pulse_period_ms", dict(
                label="Time from pulse to pulse", min=80, max=1000, step=10, unit=" ms", adv=True,
                tip="One pulse and the pause after it. Lower = finer. Higher = slower, and easier to see as steps.",
                why="four pulses a second.")),
            ("motion", "pulse_min_on_ms", dict(
                label="Shortest pulse", min=20, max=500, step=10, unit=" ms", adv=True,
                tip="The motor runs at least this long each time. Too low and the PTZ Pro 2 doesn't move at all.",
                why="just enough to move.")),
        ], note="For cameras with one fixed speed, like the PTZ Pro 2: a slow move is made by switching the motor "
                "on and off quickly."),
        *_group("Cameras with adjustable speed", [
            ("motion", "joystick_gamma", dict(
                label="Joystick / gamepad feel", min=1, max=3, step=0.1, adv=True, slider=True,
                tip="1 = the speed follows the stick evenly. Higher = finer control near the middle, full speed "
                    "only at the edge.",
                why="a little finer near the middle.")),
            ("motion", "precision_zoom_scaling", dict(
                label="Slow down when zoomed in", adv=True,
                tip="Moves slower when zoomed in, so the picture doesn't rush by.",
                why="calmer when zoomed in.")),
            ("motion", "precision_min_factor", dict(
                label="Speed at full zoom", min=0.05, max=1, step=0.05, scale=100, unit=" %", adv=True,
                tip="How much speed is left at full zoom when the setting above is on. Lower = slower.",
                why="about a third of the normal speed.")),
            ("motion", "preset_transition_s", dict(
                label="Time to reach a preset", min=0, max=10, step=0.5, unit=" s", zero="fastest", adv=True,
                tip="For cameras that can't store presets themselves: more seconds = a slow glide to the preset. "
                    "0 = as fast as the camera can.",
                why="the camera's own speed.")),
        ], note="These change nothing on the PTZ Pro 2: it has one fixed speed and keeps its presets inside the "
                "camera."),
        *_group("How far the camera may turn", [
            ("motion", "pan_min", dict(label="Furthest left", optional=True, adv=True,
                                       tip="The camera stops turning left at this position.")),
            ("motion", "pan_max", dict(label="Furthest right", optional=True, adv=True,
                                       tip="The camera stops turning right at this position.")),
            ("motion", "tilt_min", dict(label="Lowest", optional=True, adv=True,
                                        tip="The camera stops moving down at this position.")),
            ("motion", "tilt_max", dict(label="Highest", optional=True, adv=True,
                                        tip="The camera stops moving up at this position.")),
        ], note="Only for cameras that report where they point. The PTZ Pro 2 doesn't, so these do nothing on it. "
                "The numbers are the camera's own units."),
    ],
    # -------------------------------------------------------------------------------------- Zoom
    "Zoom": [
        *_group("Clicking − / +", [
            ("motion", "zoom_tap_pct", dict(
                label="One zoom click", min=0, max=50, step=1.0, unit=" %", zero="off",
                tip="One click on zoom − / + (or one notch of the mouse wheel on the joystick) zooms this much. "
                    "Lower = finer. Higher = bigger jumps. 0 = no click step: every press zooms until you let go.",
                why="a small, calm step.",
                levels=[(0, "every press zooms at once"), (3, "a very fine step"), (10, "a small step"),
                        (20, "a clear step"), (50, "a big jump")])),
        ]),
        *_group("Holding − / + near the widest view", [
            ("motion", "zoom_hop_s", dict(
                label="Stops within", min=0.3, max=1.5, step=0.1, unit=" s", adv=True,
                tip="After you let go, or press STOP, the zoom rests after about this long. Lower = stops sooner. "
                    "Raise it only if you see small hesitations while zooming.",
                why="quick to stop and still smooth (measured on the PTZ Pro 2).")),
        ], note="Below about 4.7× zoom the PTZ Pro 2 can't stop a zoom that is already moving. So there the app zooms "
                "in many short moves that flow into each other."),
        *_group("Zoom limits", [
            ("motion", "zoom_min", dict(
                label="Widest zoom allowed", optional=True, adv=True, start=100,
                tip="Zoom − and Auto Zoom stop here. On the PTZ Pro 2: 100 = widest view, 1000 = closest.")),
            ("motion", "zoom_max", dict(
                label="Closest zoom allowed", optional=True, adv=True, start=1000,
                tip="Zoom + and Auto Zoom stop here. Example for the PTZ Pro 2: 600 = about 6× closer.")),
        ]),
        *_group("Zoom and focus speed", [
            ("motion", "focus_speed", dict(
                label="Focus speed (Near / Far)", min=1, max=100, unit=" %", adv=True, slider=True,
                tip="How fast the Near and Far buttons change the focus. Lower = finer. Higher = faster.",
                why="slow enough to find the sharp point.")),
            ("motion", "abs_full_sweep_s", dict(
                label="Time from end to end", min=0.5, max=30, step=0.5, unit=" s", adv=True,
                tip="How long Auto Zoom and the focus buttons need for the whole range at 100 % speed. Lower = "
                    "faster. (Also left/right/up/down on cameras that move to positions.)",
                why="calm, but not too slow.")),
            ("motion", "zoom_speed", dict(
                label="Zoom speed", min=1, max=100, unit=" %", adv=True, slider=True,
                tip="Only for cameras with adjustable zoom speed. Lower = slower. The PTZ Pro 2 always zooms at "
                    "its own speed.",
                why="makes no difference on the PTZ Pro 2.")),
        ]),
    ],
    # -------------------------------------------------------------------------------- Auto Track
    "Auto Track": [
        *_group("Who to follow", [
            ("tracking", "auto_pick", dict(
                label="Choose a person by itself",
                tip="<b>On:</b> when Auto Track starts and nobody is selected, the app picks someone with the rule "
                    "below. <b>Off:</b> it waits until you click a person in the tracking preview.",
                why="you can still click someone else at any time.")),
            ("tracking", "select_policy", dict(
                label="Who it picks", why="best for a speaker on a stage.",
                show_if=("tracking", "auto_pick", (True,)),
                choices=[("largest_center", "Biggest person near the middle",
                          "Usually the speaker: someone large in the picture and not at the edge."),
                         ("largest", "Biggest person anywhere",
                          "Whoever looks largest, even at the side. Often the person closest to the camera."),
                         ("center", "Person closest to the middle",
                          "Whoever is nearest to the middle, even if small. Point the camera at them first.")])),
        ]),
        *_group("Framing", [
            ("tracking", "headroom", dict(
                label="Eye height in the picture", min=0.1, max=0.6, step=0.01, scale=100, unit=" %", slider=True,
                tip="Where the person's eyes should be, counted from the top of the picture. Lower = less empty "
                    "space above the head. 50 % = the middle.",
                why="eyes in the upper third.",
                levels=[(17, "very little space above the head"), (36, "the classic look"),
                        (45, "a lot of space above the head"), (60, "eyes near the middle")])),
            ("tracking", "zoom_target_height", dict(
                label="Auto Zoom: shot size", min=0.2, max=1.0, step=0.05, scale=100, unit=" %", slider=True,
                tip="How tall the person should be in the picture. 30 % = wide, good when they walk around. "
                    "55 % = medium, good for a speaker. 80 % = close.",
                why="good for a speaker.",
                levels=[(39, "a wide shot"), (65, "a medium shot"), (85, "a close shot"),
                        (100, "a very close shot")])),
            ("tracking", "auto_zoom_min", dict(
                label="Auto Zoom: widest allowed", min=0, max=1, step=0.05, scale=100, unit=" %", slider=True,
                tip="Auto Zoom never goes wider than this. 0 % = the widest view. Raise it if you see too much of "
                    "the room.",
                why="the camera's widest view.")),
            ("tracking", "auto_zoom_max", dict(
                label="Auto Zoom: closest allowed", min=0, max=1, step=0.05, scale=100, unit=" %", slider=True,
                tip="Auto Zoom never goes closer than this. 100 % = full zoom. Lower it for a calmer picture.",
                why="about 8× on the PTZ Pro 2.")),
        ]),
        *_group("How the camera follows", [
            ("tracking", "max_speed", dict(
                label="Top follow speed", min=0.05, max=1, step=0.05, scale=100, unit=" %", slider=True,
                tip="The fastest Auto Track may move. Lower = calmer. The PTZ Pro 2 has only one speed: keep this at "
                    "50 % or more, below that it moves in short pulses and can't keep up.",
                why="the PTZ Pro 2's full speed.")),
            ("tracking", "gain", dict(
                label="How quickly it reacts", min=0.2, max=5, step=0.1, unit=" ×", slider=True,
                tip="Lower = calm: small steps of the person don't move the camera. Higher = follows sooner and keeps "
                    "them closer to the middle, but the camera moves more often.",
                why="calm, but keeps up.",
                levels=[(0.9, "slow and calm"), (2.0, "normal"), (3.0, "quick"), (5.0, "very quick")])),
            ("tracking", "chase_s", dict(
                label="Run after them", min=0, max=5, step=0.5, unit=" s", zero="don't",
                tip="If the person runs out of the picture, the camera keeps going that way for this long to catch "
                    "up. 0 = it stops at once.",
                why="catches up with a runner, without wandering off.")),
            ("motion", "manual_override_s", dict(
                label="Wait after you touch a control", min=0, max=10, step=0.5, unit=" s", zero="don't wait",
                tip="When you move the camera yourself, Auto Track waits this long before it moves again. Higher = "
                    "more time for you. (STOP always turns Auto Track off.)",
                why="enough for a small correction.")),
            ("tracking", "accel", dict(
                label="Soft starts", min=0.2, max=10, step=0.1, adv=True, slider=True,
                tip="How quickly a move builds up. 1 = very soft, 10 = full speed almost at once. Only for cameras "
                    "with adjustable speed: the PTZ Pro 2 starts softly by itself.",
                why="smooth without falling behind.")),
            ("tracking", "lead_s", dict(
                label="Look ahead", min=0, max=1, step=0.05, unit=" s", adv=True,
                tip="The picture arrives a little late and the motors need a moment, so Auto Track aims at where the "
                    "person will be this much later. Raise it if the camera always lags behind, lower it if it "
                    "swings past the person.",
                why="fits OBS with the PTZ Pro 2.")),
            ("tracking", "deadzone_x", dict(
                label="Calm zone left / right", min=0, max=0.4, step=0.01, scale=100, unit=" %", adv=True,
                slider=True,
                tip="While the person stays this close to the middle, the camera doesn't move. Higher = calmer. "
                    "Lower = the person stays more exactly in the middle.",
                why="small sways don't move the camera.")),
            ("tracking", "deadzone_y", dict(
                label="Calm zone up / down", min=0, max=0.4, step=0.01, scale=100, unit=" %", adv=True, slider=True,
                tip="The same for up and down, for example when the person nods or leans. Higher = calmer.",
                why="nodding doesn't move the camera.")),
        ]),
        *_group("If the person disappears", [
            ("tracking", "reacquire_s", dict(
                label="Look for the same person", min=0, max=120, step=1, unit=" s", zero="don't look",
                tip="If the person walks behind someone or out of the picture, the camera waits and looks for the "
                    "<b>same</b> person (by the colours of their clothes) this long. Higher = more patient.",
                why="long enough to pass behind someone.")),
            ("tracking", "repick_after_lost_s", dict(
                label="Follow someone else after", min=0, max=120, step=1, unit=" s", zero="never",
                show_if=("tracking", "auto_pick", (True,)),
                tip="<b>never</b> (0) is the safest: Auto Track can't jump to another person. With a number, it "
                    "picks a new person after that many seconds.",
                why="you decide who is followed.")),
            ("tracking", "lost_home_s", dict(
                label="Go to preset 1 after", min=0, max=300, step=5, unit=" s", zero="never",
                tip="If the person isn't found for this long, the camera goes to your preset 1. Useful when "
                    "preset 1 is a wide view of the stage. 0 = never.",
                why="the camera stays where it is.")),
            ("tracking", "lost_zoom_out_s", dict(
                label="Zoom out to search after", min=0, max=60, step=1, unit=" s", zero="never", adv=True,
                tip="With Auto Zoom on: when the person is gone this long, zoom out slowly to find them again. "
                    "Higher = waits longer first. 0 = never.",
                why="finds them again sooner.")),
            ("tracking", "search_zoom", dict(
                label="How far to zoom out", min=0, max=1, step=0.05, scale=100, unit=" %", adv=True, slider=True,
                tip="Where that zoom-out stops. 0 % = the widest view, 100 % = full zoom.",
                why="almost the widest view.")),
        ]),
        *_group("Auto Zoom fine-tuning", [
            ("tracking", "zoom_deadzone", dict(
                label="Allowed size difference", min=0.02, max=0.4, step=0.01, scale=100, unit=" %", adv=True,
                slider=True,
                tip="The person may be this much bigger or smaller than the shot size before Auto Zoom reacts. "
                    "Higher = zooms less often.",
                why="no constant zooming.")),
            ("tracking", "zoom_gain", dict(
                label="How quickly Auto Zoom reacts", min=0.1, max=3, step=0.1, unit=" ×", adv=True, slider=True,
                tip="Lower = slow and calm. Higher = corrects the size faster.",
                why="calm.")),
            ("tracking", "zoom_max_speed", dict(
                label="Top Auto Zoom speed", min=0.05, max=1, step=0.05, scale=100, unit=" %", adv=True, slider=True,
                tip="The fastest Auto Zoom may zoom. Lower = calmer. Higher = catches up faster.",
                why="easy on the eyes.")),
        ]),
        *_group("Finding people in the picture", [
            ("tracking", "detector", dict(
                label="Person finder", adv=True, why="fine on most laptops.",
                choices=[("yolox_tiny", "Accurate", "Better at finding people who are small or far away."),
                         ("yolox_nano", "Fast", "Easier on the computer, but misses people far away. For slow "
                                                "computers.")])),
            ("tracking", "confidence", dict(
                label="How sure it must be", min=0.1, max=0.95, step=0.05, scale=100, unit=" %", adv=True,
                slider=True,
                tip="Higher = fewer mistakes (like a banner taken for a person), but it may miss people. Lower = "
                    "finds more people, and makes more mistakes.",
                why="a good balance.")),
            ("tracking", "min_person_height", dict(
                label="Ignore people smaller than", min=0, max=0.8, step=0.01, scale=100, unit=" %", adv=True,
                slider=True,
                tip="People shorter than this part of the picture height are ignored. Raise it if people far in "
                    "the back get picked.",
                why="only ignores very small people.")),
            ("tracking", "appearance_threshold", dict(
                label="Same-person check", min=0.2, max=0.9, step=0.05, scale=100, unit=" %", adv=True, slider=True,
                tip="How different the clothes may look and still count as the same person. Lower = stricter, less "
                    "chance of a mix-up. Higher = finds the person again more easily.",
                why="a good balance.")),
        ]),
    ],
    # ---------------------------------------------------------------------------- Tracking video
    "Tracking video": [
        *_group("Where the picture comes from", [
            ("video", "source", dict(
                label="Tracker video from", why="OBS keeps the camera, and there is nothing else to set up.",
                choices=[("obs", "OBS", "Takes small snapshots of the camera from OBS. OBS must be open."),
                         ("device", "Video device (virtual camera, NDI)",
                          "Uses a virtual camera such as OBS Virtual Camera or NDI Webcam Video 1. Good when "
                          "you use another streaming app."),
                         ("screen", "Screen region (part of my screen)",
                          "Watches the part of the screen where you see the camera. Works with any app, but "
                          "that part must stay visible."),
                         ("none", "Nothing (Auto Track off)",
                          "Auto Track and Auto Zoom can't work. Everything else does."),
                         ("direct", "PTZ camera directly (blocks OBS!)",
                          f"<span style='color:{style.WARN}'><b>Careful:</b> OBS and Zoom can't show the camera "
                          "while this is used.</span> Only choose it when no other app needs the camera picture."),
                         ("mock", "Practice video (pretend people)",
                          "A drawn stage with pretend people, for trying Auto Track. Not your camera.")])),
            ("video", "obs_source", dict(
                label="OBS source", kind="obs_source", personal=True, show_if=_FROM_OBS,
                tip="The name your PTZ camera has in OBS (in the Sources list). Leave it empty and the app finds "
                    "it. If it finds the wrong one, press <b>List OBS sources</b> and choose it.",
                rec="leave it empty (found automatically).")),
            ("video", "obs_password", dict(
                label="OBS password", password=True, personal=True, show_if=_FROM_OBS, hint="(read from OBS)",
                tip="Only needed when OBS runs on another computer. On this PC the app reads it from OBS.",
                rec="leave it empty.")),
            ("video", "device_name", dict(
                label="Video device", kind="video_device", personal=True,
                show_if=("video", "source", ("device",)),
                tip="The virtual camera that shows your PTZ camera. Don't choose the PTZ camera itself: then OBS "
                    "and Zoom can't use it.",
                rec="OBS Virtual Camera or NDI Webcam Video 1.")),
            ("video", "screen_rect", dict(
                label="Screen region", kind="screen_rect", personal=True,
                show_if=("video", "source", ("screen",)),
                tip="Press <b>Pick…</b> and drag a box around the camera picture, for example the OBS preview. "
                    "Don't cover or move that window afterwards.",
                rec="only the camera picture, without the buttons and menus around it.")),
        ]),
        *_group("OBS connection", [
            ("video", "obs_host", dict(
                label="OBS computer", adv=True, show_if=_FROM_OBS,
                tip="<b>localhost</b> means OBS on this PC. For another computer, type its network address, for "
                    "example 192.168.1.20.",
                why="OBS on this PC.")),
            ("video", "obs_port", dict(
                label="OBS port", min=1, max=65535, adv=True, show_if=_FROM_OBS,
                tip="The number shown in OBS › Tools › WebSocket Server Settings. On this PC the app reads it "
                    "from OBS.",
                why="the number OBS normally uses.")),
        ]),
        *_group("How closely it looks", [
            ("video", "width", dict(
                label="Picture size for tracking", min=320, max=1280, step=32, unit=" px", adv=True,
                tip="The width of the snapshots. Bigger = finds people who are further away, but the computer works "
                    "harder. It doesn't change your stream.",
                why="enough for a normal stage.")),
            ("video", "fps", dict(
                label="Pictures per second", min=2, max=30, step=1, slider=True,
                tip="How often Auto Track looks for the person. Higher = a little sooner, but the computer works "
                    "harder while you stream. It can't make the camera itself faster. The tracking preview shows "
                    "the real number.",
                why="more hardly helps, the camera is the slower part.")),
        ]),
    ],
    # ---------------------------------------------------------------------------- Window & keys
    "Window & keys": [
        *_group("The control panel", [
            ("ui", "always_on_top", dict(
                label="Keep the panel on top",
                tip="The panel stays above OBS, ProPresenter, EasyWorship and other windows.",
                why="STOP is always within reach.")),
            ("ui", "no_focus_steal", dict(
                label="Leave the keyboard to other apps",
                tip="On: clicking the panel doesn't interrupt typing or the slide keys in your presentation app. "
                    "But then the arrow keys and Space (STOP) don't work for the panel.",
                why="turn it on if clicking the panel disturbs your slides.")),
            ("ui", "opacity", dict(
                label="Panel while you use it", min=0.3, max=1, step=0.01, scale=100, unit=" %", slider=True,
                tip="How solid the panel looks with the mouse on it. 100 % = solid. Lower = more see-through.",
                why="easy to read.")),
            ("ui", "idle_opacity", dict(
                label="Panel when the mouse is away", min=0.2, max=1, step=0.01, scale=100, unit=" %", slider=True,
                tip="How solid it looks the rest of the time. Lower = you can see what is behind the panel.",
                why="almost solid.")),
            ("ui", "preset_slots", dict(
                label="Number of preset buttons", min=1, max=12,
                tip="How many preset buttons the panel shows. The PTZ Pro 2 can keep 8 presets in the camera.",
                why="two rows of three.")),
        ]),
        *_group("Keys and gamepad", [
            ("ui", "global_hotkeys", dict(
                label="Shortcuts that work everywhere",
                tip="Control the camera while another app is in front. Hold <b>Ctrl + Alt</b> and press: arrows = "
                    "move, Page Up / Page Down = zoom, 1–9 = presets, Space = STOP, T = Auto Track, "
                    "Z = Auto Zoom.",
                why="turn it on if you want it. Other apps may use the same keys.")),
            ("ui", "gamepad", dict(
                label="Gamepad (Xbox type)",
                tip="Left stick = move, right stick = zoom, triggers = focus, <b>B = STOP</b>, A = Auto Track, "
                    "Y = Auto Zoom, X = next person, D-pad = presets 1–4.",
                why="does nothing until you plug one in.")),
        ]),
    ],
    # ---------------------------------------------------------------------------------- Startup
    "Startup": [
        *_group("When PTZ Controller starts", [
            ("startup", "start_minimized", dict(
                label="Start hidden",
                tip="On: only the small icon near the Windows clock appears. Click it to show the panel.",
                why="the panel is ready right away.")),
            ("startup", "show_preview", dict(
                label="Open the tracking preview",
                tip="On: the tracking preview window opens too, so you can click the person to follow.",
                why="turn it on if you use Auto Track every time.")),
        ]),
    ],
}

# Text at the top of a page: (style name, html)
PAGE_INTRO: dict[str, list[tuple[str, str]]] = {
    "Auto Track": [("PageInfo", "Turn Auto Track and Auto Zoom on and off with the buttons on the main panel. "
                                "These settings decide how they behave.")],
    "Tracking video": [
        ("PageInfo", "<b>Auto Track uses the same camera as OBS.</b> You don't need a second camera: the app takes "
                     "small snapshots of the OBS source that shows the PTZ camera, so OBS and Zoom keep working. "
                     "OBS must be open, and once in OBS: Tools › WebSocket Server Settings › tick <i>Enable "
                     "WebSocket server</i>. The app finds the port, password and source by itself."),
        ("PageInfo", "Using Streamlabs, Meld Studio, StreamYard or Restream instead of OBS? See the <b>?</b> "
                     "guide › Other streaming apps.")],
    "Startup": [("SafeNote", "<b>For safety the camera never moves when PTZ Controller starts:</b> Auto Track and "
                             "Auto Zoom start off, no preset is recalled, focus is left as it is.")],
}

# Page names used by other parts of the app and by older messages
TAB_ALIASES = {"motion": "Moving", "tracking": "Auto Track", "video": "Tracking video",
               "video source": "Tracking video", "interface": "Window & keys"}


# ------------------------------------------------------------------------------------ small widgets
class RegionPicker(QWidget):
    """Full-screen translucent overlay: drag a rectangle to choose a screen region."""
    picked = Signal(list)
    closed = Signal()

    def __init__(self):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setWindowModality(Qt.ApplicationModal)      # or the (modal) Settings window blocks the mouse
        self.setAttribute(Qt.WA_TranslucentBackground)
        geo = QRect()
        for s in QGuiApplication.screens():
            geo = geo.united(s.geometry())
        self.setGeometry(geo)
        self._a = self._b = None
        self.setCursor(Qt.CrossCursor)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))
        p.setPen(QColor("white"))
        p.drawText(self.rect().adjusted(0, 40, 0, 0), Qt.AlignHCenter | Qt.AlignTop,
                   "Drag around the video (e.g. OBS preview). Esc to cancel.")
        if self._a and self._b:
            r = QRect(self._a, self._b).normalized()
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            p.fillRect(r, Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.setPen(QPen(QColor("#3d8bfd"), 2))
            p.drawRect(r)

    def mousePressEvent(self, e):
        self._a = self._b = e.position().toPoint()

    def mouseMoveEvent(self, e):
        self._b = e.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, e):
        if self._a is None:
            return
        r = QRect(self._a, e.position().toPoint()).normalized()
        g = r.translated(self.geometry().topLeft())
        self.close()
        if r.width() > 20 and r.height() > 20:
            self.picked.emit([g.x(), g.y(), g.width(), g.height()])

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()

    def closeEvent(self, e):
        super().closeEvent(e)
        self.closed.emit()


class _WheelScrollsPage(QObject):
    """The mouse wheel scrolls the page; it never changes a setting the pointer happens to be over."""

    def eventFilter(self, _obj, e) -> bool:
        if e.type() == QEvent.Wheel:
            e.ignore()
            return True
        return False


class Switch(QCheckBox):
    """On / Off switch with the word next to it."""
    W, H = 38, 20

    def __init__(self, on: bool = False, words: tuple = ("On", "Off")):
        super().__init__()
        self._words = words
        self.setChecked(on)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(self.W + 14 + max(fm.horizontalAdvance(w) for w in self._words), max(26, fm.height() + 6))

    minimumSizeHint = sizeHint

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        track = QRectF(1, (self.height() - self.H) / 2, self.W - 2, self.H)
        p.setPen(QPen(QColor(style.TEXT if self.hasFocus() else style.ACCENT if on else style.MUTED), 1.3))
        p.setBrush(QColor(style.ACCENT if on else style.RAISED))
        p.drawRoundedRect(track, self.H / 2, self.H / 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white" if on else style.MUTED))
        cx = track.right() - self.H / 2 if on else track.left() + self.H / 2
        p.drawEllipse(QPointF(cx, track.center().y()), self.H / 2 - 4, self.H / 2 - 4)
        p.setPen(QColor(style.TEXT))
        p.drawText(self.rect().adjusted(self.W + 8, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft,
                   self._words[0] if on else self._words[1])


class Dropdown(QComboBox):
    """Combo box with a clearly visible arrow on the dark background."""

    def __init__(self, editable: bool = False):
        super().__init__()
        self.setObjectName("SettingCombo")
        self.setEditable(editable)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)
        self.setMaxVisibleItems(14)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(style.TEXT), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 14, self.height() / 2
        p.drawPolyline(QPolygonF([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)]))


class NumberEdit(QWidget):
    """[slider]  [−] 250 ms [+]   in shown units; ``value()`` is in config units."""
    changed = Signal()

    def __init__(self, value, is_int: bool, opts: dict):
        super().__init__()
        self._is_int = is_int
        self._scale = opts.get("scale", 1)
        step = round(float(opts.get("step", 1 if is_int else 0.1)) * self._scale, 6)
        lo, hi = (round(float(opts.get(k, d)) * self._scale, 6) for k, d in (("min", 0), ("max", 1000)))
        self._decimals = 0 if step == int(step) else (1 if round(step * 10, 6) == int(round(step * 10, 6)) else 2)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self.spin = QDoubleSpinBox()
        self.spin.setObjectName("SettingNumber")
        self.spin.setAlignment(Qt.AlignCenter)
        self.spin.setDecimals(self._decimals)
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(step)
        self.spin.setSuffix(opts.get("unit", ""))
        if opts.get("zero") and lo == 0:
            self.spin.setSpecialValueText(opts["zero"])
        self.spin.setFixedSize(88, 28)               # its own tiny arrows are hidden (style.py): use − / +
        self.slider: Optional[QSlider] = None
        if opts.get("slider"):
            self.slider = QSlider(Qt.Horizontal)
            self.slider.setRange(0, int(round((hi - lo) / step)))
            self.slider.setPageStep(max(1, self.slider.maximum() // 10))
            self.slider.valueChanged.connect(lambda n: self.spin.setValue(lo + n * step))
            lay.addWidget(self.slider, 1)
            lay.addSpacing(8)
        for text, fn in (("−", self.spin.stepDown), ("+", self.spin.stepUp)):
            b = QToolButton()
            b.setObjectName("StepButton")
            b.setText(text)
            b.setAutoRepeat(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(28, 28)
            b.clicked.connect(fn)
            if text == "+":
                lay.addWidget(self.spin)
            lay.addWidget(b)
        if self.slider is None:
            lay.addStretch(1)
        self._lo, self._step = lo, step
        self.spin.valueChanged.connect(self._spin_changed)
        self.set_value(value)

    def _spin_changed(self, v: float) -> None:
        if self.slider is not None:
            self.slider.blockSignals(True)
            self.slider.setValue(int(round((v - self._lo) / self._step)))
            self.slider.blockSignals(False)
        self.changed.emit()

    def set_value(self, value) -> None:
        self._raw = value                       # keep the exact stored value while the user doesn't touch it
        self.spin.setValue(float(value) * self._scale)
        self._raw_shown = self.spin.value()
        self._spin_changed(self._raw_shown)

    def shown(self) -> float:
        return round(self.spin.value(), self._decimals)

    def value(self):
        if self.spin.value() == self._raw_shown:
            return self._raw
        v = self.shown() / self._scale
        return int(round(v)) if self._is_int else v


class LimitEdit(QWidget):
    """Optional limit: a switch, and a number that only counts while the switch is on (else None)."""
    changed = Signal()

    def __init__(self, value: Optional[int], start: int):
        super().__init__()
        self._start = start
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.switch = Switch(False, ("Limit", "No limit"))
        self.num = NumberEdit(start, True, dict(min=LIMIT_MIN, max=LIMIT_MAX))
        lay.addWidget(self.switch)
        lay.addWidget(self.num, 1)
        self.switch.toggled.connect(self._toggled)
        self.num.changed.connect(self.changed)
        self.set_value(value)

    def _toggled(self, on: bool) -> None:
        self.num.setVisible(on)
        self.changed.emit()

    def set_value(self, value: Optional[int]) -> None:
        self.num.set_value(self._start if value is None else int(value))
        self.switch.setChecked(value is not None)
        self._toggled(value is not None)

    def value(self) -> Optional[int]:
        return int(self.num.value()) if self.switch.isChecked() else None


@dataclasses.dataclass(eq=False)
class _Row:
    """One setting on a page. ``get`` / ``set`` use config values."""
    page: str
    section: str
    name: str
    opts: dict
    default: object
    get: Callable[[], object]
    set: Callable[[object], None]
    frame: Optional[QWidget] = None
    help: Optional[QLabel] = None
    reset: Optional[QToolButton] = None
    shown: Optional[Callable[[], float]] = None      # number as shown (for "levels")

    @property
    def adv(self) -> bool:
        return bool(self.opts.get("adv"))

    def is_default(self) -> bool:
        v, d = self.get(), self.default
        if isinstance(d, float) and isinstance(v, (int, float)):
            return abs(v - d) < 1e-6
        return v == d


# ------------------------------------------------------------------------------------------ dialog
class SettingsDialog(QDialog):
    def __init__(self, app: "App", tab: str = ""):
        super().__init__(None)
        self.app = app
        self.setWindowTitle("PTZ Controller — Settings")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.cfg: AppConfig = copy.deepcopy(app.cfg)
        self._picker = None
        self._ready = False
        self._rows: list[_Row] = []
        self._groups: list[tuple[QFrame, list[_Row]]] = []
        self._footers: dict[str, tuple[QLabel, QPushButton]] = {}
        self._no_wheel = _WheelScrollsPage(self)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(self._text("The grey text explains each setting.  ↺ puts back the recommended value.",
                                 "PageInfo"), 1)
        top.addWidget(QLabel("Show advanced settings"))
        self.chk_adv = Switch(False, ("On", "Off"))
        self.chk_adv.setToolTip("Technical settings for other cameras and fine-tuning.\n"
                                "You normally don't need them for the PTZ Pro 2.")
        top.addWidget(self.chk_adv)
        lay.addLayout(top)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("SettingsTabs")
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        lay.addWidget(self.tabs, 1)
        for name, fields in FIELDS.items():
            self.tabs.addTab(self._page(name, fields), name.replace("&", "&&"))
        self._select_tab(tab)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(self._apply)
        buttons.button(QDialogButtonBox.Apply).setToolTip("Use the new settings now and keep this window open")
        lay.addWidget(buttons)

        self._ready = True
        for row in self._rows:
            self._refresh_row(row)
        self.chk_adv.toggled.connect(self._show_advanced)
        self._show_advanced(False)
        app.cameraState.connect(self._refresh_camera)
        screen = QGuiApplication.primaryScreen()
        room = screen.availableGeometry().height() - 50 if screen is not None else 720
        self.setMinimumSize(660, 360)
        self.resize(690, max(420, min(720, room)))

    def _select_tab(self, tab: str) -> None:
        want = TAB_ALIASES.get(tab.lower(), tab).lower()
        for i, name in enumerate(FIELDS):
            if want and name.lower().startswith(want):
                self.tabs.setCurrentIndex(i)
                return

    # ------------------------------------------------------------------ building a page
    def _page(self, name: str, fields: list) -> QWidget:
        page = QWidget()
        page.setObjectName("SettingsPage")
        col = QVBoxLayout(page)
        col.setContentsMargins(2, 10, 8, 10)
        col.setSpacing(12)
        for obj_name, text in PAGE_INTRO.get(name, []):
            col.addWidget(self._text(text, obj_name))
        by_group: dict[str, list] = {}
        for section, fname, opts in fields:
            by_group.setdefault(opts.get("group", ""), []).append((section, fname, opts))
        for title, items in by_group.items():
            box, inner = self._section(title, GROUP_NOTES.get(title, ""))
            if title == "Your camera":
                self.conn_lbl = self._text("", "Connection")
                inner.addWidget(self.conn_lbl)
            rows = []
            for section, fname, opts in sorted(items, key=lambda it: bool(it[2].get("adv"))):   # basic first
                row = self._build_row(name, section, fname, opts)
                if row is not None:
                    inner.addWidget(row.frame)
                    rows.append(row)
            self._rows += rows
            self._groups.append((box, rows))
            col.addWidget(box)
        if name == "Camera":
            self._caps_box, inner = self._section("What the app found", "Technical details of the connected "
                                                                        "camera. Useful when you ask for help.")
            self.caps_lbl = self._text("", "Help")
            self.caps_lbl.setTextFormat(Qt.PlainText)
            self.caps_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            inner.addWidget(self.caps_lbl)
            col.addWidget(self._caps_box)
            self._refresh_camera()
        col.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("SettingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)

        tab = QWidget()
        tab.setObjectName("SettingsPage")
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(scroll, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(4, 0, 0, 0)
        status = QLabel("")
        status.setObjectName("Help")
        btn = QPushButton("Restore recommended values on this page")
        btn.setAutoDefault(False)
        btn.setToolTip("Puts the settings on this page back to their recommended values, also the advanced ones.\n"
                       "(Which camera, OBS source or screen region you chose stays as it is.)\n"
                       "Nothing changes until you press OK or Apply. Cancel keeps your old settings.")
        btn.clicked.connect(lambda: self._restore_page(name))
        foot.addWidget(status, 1)
        foot.addWidget(btn)
        lay.addLayout(foot)
        self._footers[name] = (status, btn)
        return tab

    @staticmethod
    def _text(text: str, obj_name: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName(obj_name)
        lab.setWordWrap(True)
        return lab

    def _section(self, title: str, note: str = "") -> tuple[QFrame, QVBoxLayout]:
        box = QFrame()
        box.setObjectName("Section")
        inner = QVBoxLayout(box)
        inner.setContentsMargins(14, 10, 10, 12)
        inner.setSpacing(12)
        head = QVBoxLayout()
        head.setSpacing(3)
        head.addWidget(self._text(title, "GroupTitle"))
        if note:
            head.addWidget(self._text(note, "Help"))
        inner.addLayout(head)
        return box, inner

    def _build_row(self, page: str, section: str, fname: str, opts: dict) -> Optional[_Row]:
        obj = getattr(self.cfg, section)
        if not hasattr(obj, fname):              # a mistake here must not lock the user out of Settings
            log.error("Settings page '%s': %s.%s is not in config.py", page, section, fname)
            return None
        default = next(f.default for f in dataclasses.fields(obj) if f.name == fname)
        row = _Row(page, section, fname, opts, default, get=lambda: None, set=lambda _v: None)
        editor, signals = self._editor(row, getattr(obj, fname))

        row.frame = QWidget()
        row.frame.setObjectName("SettingRow")
        lay = QVBoxLayout(row.frame)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        line = QHBoxLayout()
        line.setSpacing(8)
        label = self._text(opts.get("label", fname), "SettingLabel")
        line.addWidget(label, 1)
        editor.setFixedWidth(CONTROL_W)
        line.addWidget(editor)
        row.reset = QToolButton()
        row.reset.setObjectName("ResetButton")
        row.reset.setText("↺")
        row.reset.setFixedSize(28, 28)
        policy = row.reset.sizePolicy()
        policy.setRetainSizeWhenHidden(True)     # rows stay lined up
        row.reset.setSizePolicy(policy)
        row.reset.setToolTip("Put back the recommended value: " + self._value_text(row, default)
                             if not opts.get("rec") else "Clear")
        row.reset.clicked.connect(lambda: row.set(default))
        line.addWidget(row.reset)
        lay.addLayout(line)
        row.help = self._text("", "Help")
        lay.addWidget(row.help)
        tip = f"<qt>{self._meaning(opts)}</qt>"
        label.setToolTip(tip)
        editor.setToolTip(tip)
        for child in [editor, *editor.findChildren(QWidget)]:
            if isinstance(child, (QComboBox, QAbstractSpinBox, QSlider)):
                child.setFocusPolicy(Qt.StrongFocus)
                child.installEventFilter(self._no_wheel)
        for sig in signals:
            sig.connect(lambda *_a: self._changed(row))
        return row

    # ------------------------------------------------------------------ explanations
    @staticmethod
    def _meaning(opts: dict) -> str:
        """Hover help: the explanation, and for dropdowns what every choice means."""
        parts = [opts["tip"]] if opts.get("tip") else []
        parts += [f"<b>{label}:</b> {text}" for _v, label, text in opts.get("choices", [])]
        return "<br>".join(parts)

    @staticmethod
    def _value_text(row: _Row, value) -> str:
        """A config value the way the dialog shows it: 0.55 -> '55 %', 'smooth' -> 'Smooth diagonal'."""
        o = row.opts
        for v, label, _text in o.get("choices", []):
            if v == value:
                return label
        if isinstance(value, bool):
            return "On" if value else "Off"
        if value is None:
            return "No limit" if o.get("optional") else "empty"
        if isinstance(value, (int, float)):
            if value == 0 and o.get("zero"):
                return f"{o['zero']} (0)"
            return f"{round(value * o.get('scale', 1), 4):g}{o.get('unit', '')}"
        return str(value) or "empty"

    def _help_html(self, row: _Row) -> str:
        o = row.opts
        text = o.get("tip", "")
        if "choices" in o:
            chosen = next((t for v, _l, t in o["choices"] if v == row.get()), "")
            text = f"{text} {chosen}".strip()
        now = ""
        if o.get("levels") and row.shown is not None:
            shown = row.shown()
            now = next((t for upto, t in o["levels"] if shown <= upto + 1e-6), o["levels"][-1][1])
            now = f"<span style='color:{style.TEXT}'>Now: {now}.</span>&nbsp;&nbsp; "
        rec = o.get("rec")
        if rec is None:
            rec = self._value_text(row, row.default)
            rec = f"{rec} — {o['why']}" if o.get("why") else f"{rec}."
        html = f"{text}<br>{now}<span style='color:{style.GOOD}'>Recommended:</span> {rec}"
        return re.sub(r"(?<=\d) (?=[%×]|ms\b|s\b|px\b)", "\u00a0", html)     # never split "50 %" over two lines

    # ------------------------------------------------------------------ keeping everything in step
    def _changed(self, row: _Row) -> None:
        if not self._ready:
            return
        self._refresh_row(row)
        key = (row.section, row.name)
        if any(r.opts.get("show_if", ())[:2] == key for r in self._rows):
            self._update_visibility()
        self._refresh_footer(row.page)

    def _refresh_row(self, row: _Row) -> None:
        html = self._help_html(row)
        if row.help.text() != html:
            row.help.setText(html)
        row.reset.setVisible(not row.is_default())

    def _refresh_footer(self, page: str) -> None:
        status, btn = self._footers[page]
        diff = [r for r in self._rows if r.page == page and not r.opts.get("personal")
                and self._applies(r) and not r.is_default()]
        hidden = 0 if self.chk_adv.isChecked() else sum(r.adv for r in diff)
        if not diff:
            text = "Everything here has the recommended value."
        else:
            text = "1 setting is" if len(diff) == 1 else f"{len(diff)} settings are"
            text += " different from recommended"
            text += f" ({hidden} advanced)." if hidden else "."
        status.setText(text)
        btn.setEnabled(bool(diff))

    def _applies(self, row: _Row) -> bool:
        """False while another setting makes this one meaningless (e.g. OBS password without OBS)."""
        cond = row.opts.get("show_if")
        if not cond:
            return True
        other = next((r for r in self._rows if (r.section, r.name) == cond[:2]), None)
        return other is None or other.get() in cond[2]

    def _update_visibility(self) -> None:
        adv = self.chk_adv.isChecked()
        for box, rows in self._groups:
            any_row = False
            for row in rows:
                show = self._applies(row) and (adv or not row.adv)
                row.frame.setVisible(show)
                any_row = any_row or show
            box.setVisible(any_row)
        self._caps_box.setVisible(adv)

    def _show_advanced(self, _on: bool) -> None:
        self._update_visibility()
        for page in self._footers:
            self._refresh_footer(page)

    def _restore_page(self, page: str) -> None:
        for row in self._rows:
            if row.page == page and not row.opts.get("personal") and not row.is_default():
                row.set(row.default)
        self._footers[page][0].setText("Done. Press OK or Apply to use them.")

    # ------------------------------------------------------------------ editors
    def _caps_text(self) -> str:
        st = self.app.ctrl.state
        if not st.connected or st.caps is None:
            return st.error or "No camera connected"
        modes = ", ".join(f"{a.value}: {m}" for a, m in st.modes.items() if m)
        return f"{st.model}\n{st.caps.summary()}\nmodes → {modes}"

    def _refresh_camera(self, _state=None) -> None:
        st = self.app.ctrl.state
        if st.connected:
            text = f"<span style='color:{style.GOOD}'>●</span>&nbsp; Connected: <b>{st.model}</b>"
        else:
            text = f"<span style='color:{style.BAD}'>●</span>&nbsp; No camera connected. Check the USB cable and power."
        for lab, new in ((self.conn_lbl, text), (self.caps_lbl, self._caps_text())):
            if lab.text() != new:
                lab.setText(new)

    def _editor(self, row: _Row, val) -> tuple[QWidget, list]:
        """Build the control for a row, fill in row.get / row.set; returns (widget, change signals)."""
        opts, default, kind = row.opts, row.default, row.opts.get("kind")

        def text_row(w, signals):
            """Widgets that hold text: combo boxes with free text, and line edits."""
            is_combo = isinstance(w, QComboBox)
            row.get = lambda: (w.currentText() if is_combo else w.text()).strip()
            row.set = w.setCurrentText if is_combo else w.setText
            return signals

        if kind in ("camera", "video_device"):
            names = self.app.list_camera_names() if kind == "camera" else self.app.list_video_devices()
            combo = self._text_combo(val, names, "(find it automatically)" if kind == "camera"
                                     else "(choose a virtual camera)")
            return combo, text_row(combo, [combo.currentTextChanged])
        if kind == "obs_source":
            box, hl = self._hbox()
            combo = self._text_combo(val, [], "(find it automatically)")
            btn = QPushButton("List OBS sources")
            btn.setAutoDefault(False)
            btn.setToolTip("Ask OBS for its sources (OBS must be open with the WebSocket server enabled)")

            def refresh():
                try:
                    names = self.app.list_obs_sources(self._collect().video)
                except Exception as e:  # noqa: BLE001
                    QMessageBox.warning(self, "OBS", str(e))
                    return
                cur = combo.currentText()
                combo.clear()
                combo.addItem("")
                combo.addItems(names)
                combo.setCurrentText(cur)
                combo.showPopup()
            btn.clicked.connect(refresh)
            hl.addWidget(combo, 1)
            hl.addWidget(btn)
            return box, text_row(combo, [combo.currentTextChanged])
        if kind == "screen_rect":
            box, hl = self._hbox()
            le = QLineEdit()
            le.setPlaceholderText("left, top, width, height")
            btn = QPushButton("Pick…")
            btn.setAutoDefault(False)

            def show(v):
                le.setText(", ".join(str(n) for n in v) if v else "")

            def get():
                try:
                    parts = [int(float(p)) for p in le.text().split(",") if p.strip()]
                except ValueError:
                    return None
                return parts if len(parts) == 4 else None

            def pick():
                self._picker = RegionPicker()
                self._picker.picked.connect(show)
                self._picker.closed.connect(lambda: self.setWindowOpacity(1.0))
                self.setWindowOpacity(0.0)          # don't cover the picture the user wants to pick
                self._picker.show()
                self._picker.activateWindow()
            btn.clicked.connect(pick)
            row.get, row.set = get, show
            show(val)
            hl.addWidget(le, 1)
            hl.addWidget(btn)
            return box, [le.textChanged]
        if "choices" in opts:
            combo = Dropdown()
            for value, label, _text in opts["choices"]:
                combo.addItem(label + (" (recommended)" if value == default else ""), value)
            if combo.findData(val) < 0:
                combo.addItem(str(val), val)        # hand-edited config: show it, don't lose it
            row.get = combo.currentData
            row.set = lambda v: combo.setCurrentIndex(combo.findData(v))
            row.set(val)
            return combo, [combo.currentIndexChanged]
        if opts.get("optional"):
            lim = LimitEdit(val, self._limit_start(row.name, opts.get("start", 0)))
            row.get, row.set = lim.value, lim.set_value
            return lim, [lim.changed]
        if isinstance(default, bool):
            box, hl = self._hbox()
            sw = Switch(bool(val))
            hl.addWidget(sw)
            hl.addStretch(1)
            row.get, row.set = sw.isChecked, sw.setChecked
            return box, [sw.toggled]
        if isinstance(default, (int, float)):
            num = NumberEdit(val, isinstance(default, int), opts)
            row.get, row.set, row.shown = num.value, num.set_value, num.shown
            return num, [num.changed]
        le = QLineEdit(str(val or ""))
        le.setPlaceholderText(opts.get("hint", ""))
        if opts.get("password"):
            le.setEchoMode(QLineEdit.Password)
        signals = text_row(le, [le.textChanged])
        if opts.get("password"):
            row.get = le.text                       # a password may start or end with a space
        return le, signals

    @staticmethod
    def _hbox() -> tuple[QWidget, QHBoxLayout]:
        box = QWidget()
        hl = QHBoxLayout(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        return box, hl

    @staticmethod
    def _text_combo(val: str, items: list, placeholder: str) -> Dropdown:
        combo = Dropdown(editable=True)
        combo.addItem("")
        combo.addItems(items)
        combo.setCurrentText(val)
        combo.lineEdit().setPlaceholderText(placeholder)
        return combo

    def _limit_start(self, name: str, fallback: int) -> int:
        """First value when a limit is switched on: the end of the camera's own range."""
        axis, end = name.split("_")
        caps = self.app.ctrl.state.caps
        for ax, rng in (caps.absolute.items() if caps is not None else ()):
            if ax.value == axis:
                return int(getattr(rng, end))
        return fallback

    # ------------------------------------------------------------------ apply
    def _collect(self) -> AppConfig:
        for row in self._rows:
            setattr(getattr(self.cfg, row.section), row.name, row.get())
        return self.cfg

    def _apply(self) -> None:
        self.app.apply_settings(copy.deepcopy(self._collect()))
        self._refresh_camera()

    def _ok(self) -> None:
        self._apply()
        self.accept()
