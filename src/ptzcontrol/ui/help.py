"""Quick guide window (the "?" button). Plain words for volunteers; mirrors docs/USER_GUIDE.md."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

GUIDE = """
<h3>PTZ Controller — quick guide</h3>

<h4>Move the camera: click or hold</h4>
<ul>
<li><b>Click</b> an arrow (pad, keyboard arrow key) = <b>one small step</b>. The <b>Step</b> slider sets how big:
<b>1</b> = the smallest step the camera can make (best for fine framing).</li>
<li><b>Hold</b> an arrow = the camera keeps moving until you let go (it starts after a quarter second,
so a click never turns into a slide).</li>
<li><b>Diagonals</b> (the corner arrows) move smoothly in both directions at once.</li>
<li>The PTZ Pro 2 has <b>one pan/tilt speed</b> (camera hardware) and it <b>speeds up by itself</b> after
about 2 seconds of holding. For calm moves on air: hold in shorter pieces, or use presets.</li>
<li><b>STOP</b> (or Space / Esc) stops everything and turns Auto Track off.</li>
</ul>

<h4>Zoom</h4>
<ul>
<li><b>Click</b> − or + (or one mouse-wheel notch on the joystick) = one small zoom step.</li>
<li><b>Hold</b> − / + to keep zooming, without pauses. After you let go it rests within about half a second
(below about 4.7× the PTZ Pro 2 can't stop a moving zoom at once, so the app zooms there in short moves
that flow into each other).</li>
<li><b>Smoothest: the slider.</b> The camera starts while you drag and goes to exactly where you let go, in
one move. The white handle = where you want it, the blue marker = where the lens is now. The camera needs
up to 8 seconds from one end to the other; no app can make it faster.</li>
</ul>

<h4>Presets</h4>
<ul>
<li><b>Click</b> a preset to go there. <b>Hold</b> it (or Ctrl+click) to save the current view.</li>
<li>Presets are stored <b>inside the camera</b>, so they come back exactly. Presets 1–3 are the same as the
IR remote's preset buttons. Right-click a preset to rename or clear it.</li>
</ul>

<h4>Starting the app</h4>
<p>Starting PTZ Controller <b>never moves the camera</b> — no pan, tilt, zoom or focus change. Auto Track
and Auto Zoom always start off. Only your first touch moves it.</p>

<h4>Auto Track — you only need ONE camera</h4>
<p>OBS keeps showing the PTZ camera as usual. PTZ Controller takes small snapshots of that OBS source
(through OBS's WebSocket) to see where people are, and moves the same camera. Nothing else opens the camera.</p>
<ol>
<li><b>Once:</b> in OBS, Tools › WebSocket Server Settings › tick <i>Enable WebSocket server</i> › OK.
The app reads the port and password from OBS by itself.</li>
<li>⚙ Settings › Tracking video: <i>Tracker video from</i> = <b>OBS</b> (the default). The app finds the OBS
source that shows the PTZ Pro 2 automatically.</li>
<li>OBS must be open and the camera source must be showing in a scene.</li>
<li>Press <b>▣</b> to open the preview and <b>click the person</b> to follow (or use ◀ ▶), then press
<b>Auto Track</b>. <b>Auto Zoom</b> also keeps them framed.</li>
<li>Touching any manual control pauses tracking for a moment — you are always in charge.</li>
</ol>
<p><b>Following someone fast?</b> The PTZ Pro 2 itself is slow for the first 2 seconds of a move. Zoom out a
bit: in a wider shot it has more time to catch up.</p>
<p><b>Don't</b> choose <i>direct</i> or the camera itself as <i>device</i> while OBS or Zoom uses the camera —
Windows lets only one app open a camera's picture.</p>

<h4>Other streaming apps</h4>
<p><b>Moving, zooming and presets work with any app</b> that shows the camera (camera control is separate
from the picture). Auto Track needs a copy of the picture:</p>
<ul>
<li><b>Streamlabs Desktop:</b> turn on its Virtual Webcam with the output set to the PTZ camera
<i>source</i>, then Settings › Tracking video = <i>device</i> and pick that virtual webcam.
Or use <i>screen</i> and drag around the camera in the Streamlabs preview.</li>
<li><b>Meld Studio:</b> its virtual camera sends the whole scene — fine when the PTZ camera fills the
scene. Otherwise use <i>screen</i> on the Meld preview.</li>
<li><b>StreamYard / Restream</b> (in the browser): let <b>OBS</b> open the PTZ camera, choose <i>OBS Virtual
Camera</i> as the camera in StreamYard/Restream (both support it), and keep Auto Track on <i>OBS</i>.</li>
<li><b>vMix:</b> send the camera input over NDI, select it in NDI Webcam Input, then <i>device</i> =
<i>NDI Webcam Video 1</i>.</li>
<li><b>Zoom / Teams:</b> use <i>OBS Virtual Camera</i> as their camera; Auto Track stays on OBS.</li>
</ul>

<h4>Window</h4>
<ul>
<li>Drag the title to move the panel. Drag the bottom-right corner to resize.
<b>▾</b> = compact: a much smaller window with the pad, step, zoom and STOP (it remembers its own size). <b>✕</b> hides to the tray, <b>⏻</b> quits.</li>
<li>Every setting explains itself in ⚙ Settings (the grey text under it); ↺ puts back the recommended value.</li>
</ul>
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PTZ Controller — Quick guide")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        lay = QVBoxLayout(self)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setHtml(GUIDE)
        lay.addWidget(view)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.close)
        bb.accepted.connect(self.close)
        lay.addWidget(bb)
        self.resize(520, 600)
