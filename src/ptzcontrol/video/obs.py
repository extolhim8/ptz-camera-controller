"""OBS helpers: read OBS's own WebSocket settings, find the source that shows the PTZ camera,
and turn connection errors into instructions a volunteer can follow.

The tracker reads the camera picture *through OBS* (small screenshots of one OBS source via
the OBS WebSocket), so OBS keeps the camera and nothing else has to open it.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}
CAMERA_KINDS = {"dshow_input", "av_capture_input", "v4l2_input", "macos_avcapture"}

HOW_TO_ENABLE = ("In OBS: Tools › WebSocket Server Settings › tick “Enable WebSocket server” › OK.")


class OBSSetupError(RuntimeError):
    """An error with a plain-language fix in its message."""


@dataclass
class OBSLocal:
    enabled: bool
    port: int
    auth: bool
    password: str
    path: Path


def obs_config_dirs() -> list[Path]:
    out = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(Path(appdata) / "obs-studio")
    home = Path.home()
    out += [home / "Library" / "Application Support" / "obs-studio", home / ".config" / "obs-studio"]
    return out


def read_local_settings() -> Optional[OBSLocal]:
    """OBS 28+ keeps its WebSocket settings in plugin_config/obs-websocket/config.json."""
    for base in obs_config_dirs():
        p = base / "plugin_config" / "obs-websocket" / "config.json"
        if not p.exists():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            log.debug("unreadable %s", p)
            continue
        return OBSLocal(enabled=bool(d.get("server_enabled", False)), port=int(d.get("server_port", 4455) or 4455),
                        auth=bool(d.get("auth_required", True)), password=str(d.get("server_password", "") or ""),
                        path=p)
    return None


def connection_params(host: str, port: int, password: str) -> tuple[str, int, str, Optional[OBSLocal]]:
    """Fill port/password from OBS's own settings when OBS runs on this PC and none were typed."""
    local = read_local_settings() if (host or "").lower() in LOCAL_HOSTS else None
    host = host or "localhost"
    if local is not None:
        if not password and local.auth:
            password = local.password
        if port in (0, 4455) and local.port:
            port = local.port
    return host, port, password, local


def friendly_error(e: BaseException, local: Optional[OBSLocal]) -> OBSSetupError:
    text = f"{type(e).__name__}: {e}"
    low = text.lower()
    if isinstance(e, ConnectionRefusedError) or "10061" in low or "refused" in low:
        if local is not None and not local.enabled:
            return OBSSetupError("OBS's WebSocket server is turned off. " + HOW_TO_ENABLE)
        return OBSSetupError("Can't reach OBS. Is OBS open? If it is: " + HOW_TO_ENABLE)
    if "auth" in low or "identif" in low or "password" in low or "4009" in low:
        return OBSSetupError("OBS refused the password. In Settings › Tracking video leave “OBS password” "
                             "empty — the app then reads it from OBS by itself.")
    if "timed out" in low or "timeout" in low:
        return OBSSetupError("OBS didn't answer in time. Is OBS busy or frozen? Try again in a moment.")
    return OBSSetupError(f"OBS connection problem: {e}")


def find_camera_source(client, camera_hint: str) -> Optional[str]:
    """Name of the OBS input showing the camera called ``camera_hint`` (e.g. "PTZ Pro 2")."""
    inputs = client.get_input_list().inputs
    cams = [i["inputName"] for i in inputs if i.get("inputKind") in CAMERA_KINDS]
    hint = (camera_hint or "").lower()
    if hint:
        for name in cams:
            try:
                st = client.get_input_settings(name).input_settings or {}
            except Exception:  # noqa: BLE001
                continue
            dev = str(st.get("video_device_id") or st.get("device") or st.get("device_name") or "").lower()
            if hint in dev:
                return name
    if len(cams) == 1:
        return cams[0]
    return None
