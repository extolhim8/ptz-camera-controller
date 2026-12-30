"""PTZ Controller - smooth, safe PTZ camera control with auto-tracking.

Package layout (see docs/ARCHITECTURE.md):
    camera/    hardware backends (UVC DirectShow on Windows, mock simulator)
    motion/    MotionController - the ONLY thing that talks to a camera
    video/     non-exclusive frame sources for tracking (OBS, NDI webcam, screen...)
    tracking/  person detector, multi-object tracker, target lock, auto-framing
    ui/        PySide6 floating panel, preview window, settings
"""

__version__ = "0.3.1"
APP_NAME = "PTZ Controller"
APP_ID = "PTZController"
