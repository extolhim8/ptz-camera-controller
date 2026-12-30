# PTZ Controller — user guide

The same text is in the app: press **?** on the panel.

## Start
Double-click `run.bat` (or `PTZController.exe` in the portable build). A small "Starting PTZ
Controller…" window shows right away while the app loads; then a small panel floats over every
app. Drag its title to move it, drag the bottom-right corner to resize it, **▾** makes it compact
(a much smaller window with the pad, step, zoom and STOP), **✕** hides it to the tray, **⏻** quits.

**Starting the app never moves the camera** — no pan, tilt, zoom or focus change. Auto Track and
Auto Zoom always start off and no preset is recalled. Only your first touch moves it.

## Move the camera: click or hold
- **Click** an arrow (on the pad or a keyboard arrow key) = **one small step**. The **Step**
  slider sets how big a step is: **1** = the smallest step the camera can make (measured: about
  0.6 % of the picture width left/right, about 3 % of the height up/down).
- **Hold** an arrow = the camera keeps moving until you let go. It starts after a quarter of a
  second, so a click never turns into a slide (Settings › Moving › *Click or hold*).
- **Diagonals** (the corner arrows) move smoothly in both directions at once.
- The PTZ Pro 2 has **one pan/tilt speed** (camera hardware, no speed control) and it **speeds up
  by itself after about 2 seconds** of holding (about 2× faster), whatever app controls it. For
  calm on-air moves: hold in shorter pieces, or use presets.
- **STOP** (Space / Esc) stops everything and turns Auto Track off.

## Zoom
- **Click** − or + (or one mouse-wheel notch on the joystick) = one small zoom step (6 %).
- **Hold** − / + to keep zooming, without pauses. After you let go it rests within about half a
  second (below about 4.7× the PTZ Pro 2 cannot stop a moving zoom at once, so there the app zooms
  in short moves that flow into each other).
- **Smoothest: the slider.** The camera starts while you drag and goes to exactly where you let
  go, in one move. The white handle is where you want it, the blue marker is where the lens is
  now. The camera needs up to 8 seconds from one end to the other; no app can make it faster.

## Presets
- **Click** = go there. **Hold** (or Ctrl+click) = save the current view. Right-click = rename,
  replace, clear.
- On the PTZ Pro 2 presets are stored **inside the camera** (8 slots) and come back exactly.
  Presets 1–3 are the same slots as the IR remote's preset buttons.

## Auto Track — one camera, together with OBS
You do **not** need a second camera. OBS keeps showing the PTZ camera as usual; PTZ Controller
takes small snapshots of that OBS source (via OBS's WebSocket) to see where people are, and moves
the same camera.

1. **Once, in OBS:** Tools › WebSocket Server Settings › tick *Enable WebSocket server* › OK.
   (Port and password are read from OBS automatically.)
2. In PTZ Controller: ⚙ Settings › Tracking video › *Tracker video from* = **OBS** (default).
   The OBS source that uses the PTZ Pro 2 is found automatically.
3. OBS must be open and the camera source must be visible in a scene.
4. Press **▣** for the preview, **click the person** to follow (or ◀ ▶), then **Auto Track**.
   **Auto Zoom** keeps them framed (shot size in Settings › Auto Track).
5. Any manual control pauses tracking for a moment; STOP turns it off.

**How fast can it follow?** The camera is the limit: the PTZ Pro 2 pans slowly for the first
~2 seconds and only then about 2.5x faster, whatever app controls it. Auto Track keeps up with
walking and with running across a stage; someone running close in front of the camera is too fast
for it. What helps: a wider shot (zoom out), and a camera further away. More *pictures per second*
(Settings › Tracking video) hardly helps. *How quickly it reacts* and *Run after them* are in
Settings › Auto Track.

Don't choose *direct* or the PTZ camera as *device* while OBS or Zoom uses it — Windows lets only
one app open a camera's picture ("in use by another app").

## Other streaming apps (Streamlabs, Meld Studio, StreamYard, Restream, vMix, Zoom)
**Moving, zooming and presets work with any app** that shows the camera: camera control is a
separate channel from the picture (confirmed with OBS holding the picture).

Auto Track needs a copy of the picture. OBS is the easiest (automatic). Otherwise:

| App | How Auto Track gets the picture |
|---|---|
| **Streamlabs Desktop** | Turn on its *Virtual Webcam* with the output type set to the PTZ camera **source**; in PTZ Controller choose *device* and that virtual webcam. Or *screen* and drag around the camera in the Streamlabs preview. (Streamlabs has no picture API like OBS.) |
| **Meld Studio** | Its virtual camera sends the whole scene: fine when the PTZ camera fills the scene (*device*). Otherwise *screen* on the Meld preview. |
| **StreamYard / Restream** (browser) | The browser takes the camera for itself. Let **OBS** open the PTZ camera, pick **OBS Virtual Camera** as the camera in StreamYard/Restream (both support it), keep Auto Track on **OBS**. |
| **vMix** | Send the camera input over NDI, select it in *NDI Webcam Input*, then *device* = *NDI Webcam Video 1*. |
| **Zoom / Teams** | Use **OBS Virtual Camera** as their camera; Auto Track stays on OBS. |

Windows 11 also has *Settings › Bluetooth & devices › Cameras › PTZ Pro 2 › Advanced camera
options › Let multiple apps use the camera*. It may let two apps open the camera picture, but OBS
uses an older camera interface that Microsoft says may not take part — not tested yet.

## Settings
Every setting explains itself in ⚙ Settings: the grey text under it says what it does, what
low/high values mean and the recommended value. **↺** puts one setting back to the recommended
value; *Restore recommended values on this page* does the whole page. Technical settings are
hidden until you tick *Show advanced settings*.

## Messages you may see
| Message | What to do |
|---|---|
| Can't reach OBS / WebSocket server is turned off | OBS › Tools › WebSocket Server Settings › Enable |
| No OBS source shows the PTZ camera | Add the camera to a scene in OBS, or pick the source in Settings › Tracking video |
| OBS source is black | Make sure the camera source is showing; untick *Deactivate when not showing* |
| Can't open the camera picture — another app is using it | Use *OBS* as the tracker video source |
