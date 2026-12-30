PTZ Controller - portable version
=================================

INSTALL ON ANOTHER PC (no Python needed)
1. Copy the zip to the PC (USB stick, Google Drive, ...).
2. Right-click the zip > "Extract All..." (don't run it from inside the zip).
   Put the folder somewhere permanent, e.g. C:\PTZController or the Desktop.
3. Open the folder and double-click PTZController.exe.
   A small "Starting PTZ Controller..." window shows while it loads. The very first
   start on a PC can take 10-30 seconds (Windows and the antivirus check the files);
   later starts are faster.
   If Windows says "Windows protected your PC": click "More info" > "Run anyway"
   (the app isn't code-signed; this happens once).
4. Plug in the PTZ Pro 2 (USB). The panel shows a green dot when it's connected.
   Starting the app never moves the camera.

UPDATE TO A NEWER VERSION (keep your settings)
1. Quit PTZ Controller (the power button on the panel, or tray icon > Quit).
2. Extract the new zip to a NEW folder (e.g. C:\PTZController-v0.3.0).
3. Copy the "data" folder from the old PTZ Controller folder into the new folder
   (say "Replace" if asked). It holds your settings and preset names.
4. Start PTZController.exe from the new folder. Delete the old folder when happy.
   (The presets' camera positions are stored INSIDE the camera, so they are kept anyway.)

AUTO TRACK WITH OBS ON THAT PC (one camera is enough)
- In OBS: Tools > WebSocket Server Settings > tick "Enable WebSocket server" > OK.
- Have a source in OBS that shows the PTZ Pro 2 (Video Capture Device).
- In PTZ Controller: Settings > Tracking video > "Tracker video from" = OBS (default).
  Port, password and the right OBS source are found automatically.
- Streamlabs, Meld Studio, StreamYard, Restream, vMix, Zoom: see "?" on the panel >
  "Other streaming apps".

GOOD TO KNOW
- Click an arrow = one small step; hold = keep moving. Same for zoom - and +.
- Settings, preset names and logs are saved inside this folder (data\). Copy the
  whole folder to take your settings along.
- Press "?" on the panel for the quick guide.
- Only one app can open a camera's picture: let OBS have it, and keep
  "Tracker video from" = OBS.

IF IT DOESN'T START
- Install the Microsoft Visual C++ Redistributable (x64):
  https://aka.ms/vs/17/release/vc_redist.x64.exe  then try again.
- Look at data\logs\ptz.log inside this folder.
