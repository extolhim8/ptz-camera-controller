import json

from ptzcontrol.video import obs


def test_reads_obs_websocket_settings(tmp_path, monkeypatch):
    d = tmp_path / "obs-studio" / "plugin_config" / "obs-websocket"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"server_enabled": True, "server_port": 4466,
                                               "auth_required": True, "server_password": "s3cret"}))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    host, port, pw, local = obs.connection_params("localhost", 4455, "")
    assert (host, port, pw) == ("localhost", 4466, "s3cret") and local.enabled
    # a typed password wins; remote hosts never use the local file
    assert obs.connection_params("localhost", 4455, "typed")[2] == "typed"
    assert obs.connection_params("192.168.1.9", 4455, "")[2] == ""


def test_friendly_errors():
    off = obs.OBSLocal(enabled=False, port=4455, auth=True, password="", path=None)
    e = obs.friendly_error(ConnectionRefusedError(10061, "refused"), off)
    assert "turned off" in str(e) and "Tools" in str(e)
    e = obs.friendly_error(ConnectionRefusedError(10061, "refused"), None)
    assert "Is OBS open" in str(e)


class _Resp:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class FakeOBS:
    def get_input_list(self):
        return _Resp(inputs=[{"inputName": "Upper Cam", "inputKind": "dshow_input"},
                             {"inputName": "Lower Cam", "inputKind": "dshow_input"},
                             {"inputName": "Slides", "inputKind": "window_capture"}])

    def get_input_settings(self, name):
        dev = {"Upper Cam": "c922 Pro Stream Webcam:\\\\?\\usb#vid_046d&pid_085c",
               "Lower Cam": "PTZ Pro 2:\\\\?\\usb#vid_046d&pid_085f"}[name]
        return _Resp(input_settings={"video_device_id": dev})


def test_finds_the_obs_source_showing_the_ptz():
    assert obs.find_camera_source(FakeOBS(), "PTZ Pro 2") == "Lower Cam"
    assert obs.find_camera_source(FakeOBS(), "Nonexistent") is None
