"""UVC PTZ cameras on Windows - camera *controls* only, never the video stream.

Windows exposes UVC Camera-Terminal controls (pan, tilt, zoom, focus, their RELATIVE
variants...) as Kernel Streaming (KS) properties in PROPSETID_VIDCAP_CAMERACONTROL.
There are several ways to reach them; ``UvcCamera.open()`` tries them in order and keeps
the first that works (``probe_camera.py`` reports every attempt):

    dshow        DirectShow: IMoniker::BindToObject(IBaseFilter) -> IAMCameraControl,
                 IAMVideoProcAmp, IKsControl  (classic; what OBS uses)
    dshow-ctx    same, with an explicit bind context
    dshow-manual CoCreateInstance(moniker CLSID) + IPersistPropertyBag::Load
    ks-file      CreateFile(<device interface path>) + DeviceIoControl(IOCTL_KS_PROPERTY):
                 talks to the driver directly, no DirectShow/COM at all

2026-11-28: on a Windows 11 25H2 laptop ``BindToObject`` returned E_NOINTERFACE for
the PTZ Pro 2, which is why the other strategies exist.

All methods must run on the thread that called ``open()``.
"""
from __future__ import annotations

import logging
import re
import sys
from ctypes import (POINTER, Structure, WinDLL, addressof, byref, c_int, c_long, c_ubyte, c_ulong,
                    c_ulonglong, c_void_p, get_last_error, sizeof, wintypes)
from typing import Optional

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("uvc_windows is Windows-only")

from ctypes import HRESULT  # noqa: E402  (Windows-only name)

import comtypes  # noqa: E402
from comtypes import COMMETHOD, GUID, COMError, IUnknown  # noqa: E402
from comtypes.persist import IPersistPropertyBag, IPropertyBag  # noqa: E402

from .ks_util import parse_basic_support  # noqa: E402
from .base import (Axis, CameraError, CameraInfo, Capabilities, PTZCamera, Range,  # noqa: E402
                   model_from_usb)

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- GUIDs / constants
CLSID_SystemDeviceEnum = GUID("{62BE5D10-60EB-11D0-BD3B-00A0C911CE86}")
CLSID_VideoInputDeviceCategory = GUID("{860BB310-5D01-11D0-BD3B-00A0C911CE86}")
IID_IBaseFilter = GUID("{56A86895-0AD7-11CE-B03A-0020AF0BA770}")
PROPSETID_VIDCAP_CAMERACONTROL = GUID("{C6E13370-30AC-11D0-A18C-00A0C9118956}")
PROPSETID_VIDCAP_VIDEOPROCAMP = GUID("{C6E13360-30AC-11D0-A18C-00A0C9118956}")

# KSPROPERTY_VIDCAP_CAMERACONTROL ids (ksmedia.h); 0..6 are also IAMCameraControl ids
CC_PAN, CC_TILT, CC_ROLL, CC_ZOOM, CC_EXPOSURE, CC_IRIS, CC_FOCUS = range(7)
CC_PANTILT = 9
CC_PAN_RELATIVE, CC_TILT_RELATIVE, CC_ZOOM_RELATIVE = 10, 11, 13
CC_FOCUS_RELATIVE, CC_PANTILT_RELATIVE = 16, 17

CC_NAMES = {
    0: "PAN", 1: "TILT", 2: "ROLL", 3: "ZOOM", 4: "EXPOSURE", 5: "IRIS", 6: "FOCUS",
    7: "SCANMODE", 8: "PRIVACY", 9: "PANTILT", 10: "PAN_RELATIVE", 11: "TILT_RELATIVE",
    12: "ROLL_RELATIVE", 13: "ZOOM_RELATIVE", 14: "EXPOSURE_RELATIVE", 15: "IRIS_RELATIVE",
    16: "FOCUS_RELATIVE", 17: "PANTILT_RELATIVE", 18: "FOCAL_LENGTH", 19: "AUTO_EXPOSURE_PRIORITY",
}

FLAGS_AUTO = 0x1
FLAGS_MANUAL = 0x2
FLAGS_RELATIVE = 0x10

KSPROPERTY_TYPE_GET = 0x1
KSPROPERTY_TYPE_SET = 0x2
KSPROPERTY_TYPE_SETSUPPORT = 0x100
KSPROPERTY_TYPE_BASICSUPPORT = 0x200
KSPROPERTY_TYPE_TOPOLOGY = 0x10000000          # property addressed to a topology node (KSP_NODE)

KSPROPSETID_Topology = GUID("{720D4AC0-7533-11D0-A5D6-28DB04C10000}")
KSPROPERTY_TOPOLOGY_NODES = 1
KSNODETYPE_VIDEO_CAMERA_TERMINAL = GUID("{DFF229E1-F70F-11D0-B917-00A0C9223196}")
KSNODETYPE_DEV_SPECIFIC = GUID("{941C7AC0-C559-11D0-8A2B-00A0C9255AC1}")   # UVC extension units

# Logitech "peripheral" extension unit (PTZ Pro / PTZ Pro 2 / Rally / Group / MeetUp). Interface
# facts from Logitech's public Lync/CSRK defines as used by xMRi/PTZControl and cameractrls.
XU_LOGITECH_PERIPHERAL = GUID("{FFE52D21-8030-4E2C-82D9-F587D00540BD}")
LXU_PANTILT_RELATIVE = 0x01      # 4 bytes: [0, pan steps (int8), 0, tilt steps (int8)] - step moves
LXU_PANTILT_MODE = 0x02          # 1 byte: 3 = home, 4..11 = save preset 1..8, 12..19 = go to preset 1..8
LXU_HOME = 3
LXU_SAVE_BASE = 3                # save preset n (1..8)  -> 3 + n
LXU_GOTO_BASE = 11               # go to preset n (1..8) -> 11 + n
LXU_PRESET_COUNT = 8
LOGITECH_PRESET_PIDS = {"0853", "0858", "085f", "0866", "0881", "0888", "0889"}

VPA_NAMES = {
    "brightness": 0, "contrast": 1, "hue": 2, "saturation": 3, "sharpness": 4, "gamma": 5,
    "color_enable": 6, "white_balance": 7, "backlight_compensation": 8, "gain": 9,
}

ABS_IDS = {Axis.PAN: CC_PAN, Axis.TILT: CC_TILT, Axis.ZOOM: CC_ZOOM, Axis.FOCUS: CC_FOCUS}
REL_IDS = {Axis.PAN: CC_PAN_RELATIVE, Axis.TILT: CC_TILT_RELATIVE,
           Axis.ZOOM: CC_ZOOM_RELATIVE, Axis.FOCUS: CC_FOCUS_RELATIVE}


# ----------------------------------------------------------------------------- COM interfaces
class IMoniker(IUnknown):
    _iid_ = GUID("{0000000F-0000-0000-C000-000000000046}")


class IEnumMoniker(IUnknown):
    _iid_ = GUID("{00000102-0000-0000-C000-000000000046}")


# vtable order matters: IPersist, IPersistStream, then the IMoniker methods we use
IMoniker._methods_ = [
    COMMETHOD([], HRESULT, "GetClassID", (["out"], POINTER(GUID), "pClassID")),
    COMMETHOD([], HRESULT, "IsDirty"),
    COMMETHOD([], HRESULT, "Load", (["in"], c_void_p, "pStm")),
    COMMETHOD([], HRESULT, "Save", (["in"], c_void_p, "pStm"), (["in"], c_int, "fClearDirty")),
    COMMETHOD([], HRESULT, "GetSizeMax", (["out"], POINTER(c_ulonglong), "pcbSize")),
    COMMETHOD([], HRESULT, "BindToObject", (["in"], c_void_p, "pbc"), (["in"], c_void_p, "pmkToLeft"),
              (["in"], POINTER(GUID), "riidResult"), (["out"], POINTER(POINTER(IUnknown)), "ppvResult")),
    COMMETHOD([], HRESULT, "BindToStorage", (["in"], c_void_p, "pbc"), (["in"], c_void_p, "pmkToLeft"),
              (["in"], POINTER(GUID), "riid"), (["out"], POINTER(POINTER(IUnknown)), "ppvObj")),
]

IEnumMoniker._methods_ = [
    COMMETHOD([], HRESULT, "Next", (["in"], c_ulong, "celt"),
              (["out"], POINTER(POINTER(IMoniker)), "rgelt"), (["out"], POINTER(c_ulong), "pceltFetched")),
    COMMETHOD([], HRESULT, "Skip", (["in"], c_ulong, "celt")),
    COMMETHOD([], HRESULT, "Reset"),
    COMMETHOD([], HRESULT, "Clone", (["out"], POINTER(POINTER(IEnumMoniker)), "ppenum")),
]


class ICreateDevEnum(IUnknown):
    _iid_ = GUID("{29840822-5B84-11D0-BD3B-00A0C911CE86}")
    _methods_ = [
        COMMETHOD([], HRESULT, "CreateClassEnumerator", (["in"], POINTER(GUID), "clsidDeviceClass"),
                  (["out"], POINTER(POINTER(IEnumMoniker)), "ppEnumMoniker"), (["in"], c_ulong, "dwFlags")),
    ]


def _range_methods():
    """IAMCameraControl and IAMVideoProcAmp share this exact vtable layout."""
    return [
        COMMETHOD([], HRESULT, "GetRange", (["in"], c_long, "Property"),
                  (["out"], POINTER(c_long), "pMin"), (["out"], POINTER(c_long), "pMax"),
                  (["out"], POINTER(c_long), "pSteppingDelta"), (["out"], POINTER(c_long), "pDefault"),
                  (["out"], POINTER(c_long), "pCapsFlags")),
        COMMETHOD([], HRESULT, "Set", (["in"], c_long, "Property"), (["in"], c_long, "lValue"),
                  (["in"], c_long, "Flags")),
        COMMETHOD([], HRESULT, "Get", (["in"], c_long, "Property"),
                  (["out"], POINTER(c_long), "lValue"), (["out"], POINTER(c_long), "Flags")),
    ]


class IAMCameraControl(IUnknown):
    _iid_ = GUID("{C6E13370-30AC-11D0-A18C-00A0C9118956}")
    _methods_ = _range_methods()


class IAMVideoProcAmp(IUnknown):
    _iid_ = GUID("{C6E13360-30AC-11D0-A18C-00A0C9118956}")
    _methods_ = _range_methods()


class IKsControl(IUnknown):
    _iid_ = GUID("{28F54685-06FD-11D2-B27A-00A0C9223196}")
    _methods_ = [
        COMMETHOD([], HRESULT, "KsProperty", (["in"], c_void_p, "Property"), (["in"], c_ulong, "PropertyLength"),
                  (["in"], c_void_p, "PropertyData"), (["in"], c_ulong, "DataLength"),
                  (["out"], POINTER(c_ulong), "BytesReturned")),
        COMMETHOD([], HRESULT, "KsMethod", (["in"], c_void_p, "Method"), (["in"], c_ulong, "MethodLength"),
                  (["in"], c_void_p, "MethodData"), (["in"], c_ulong, "DataLength"),
                  (["out"], POINTER(c_ulong), "BytesReturned")),
        COMMETHOD([], HRESULT, "KsEvent", (["in"], c_void_p, "Event"), (["in"], c_ulong, "EventLength"),
                  (["in"], c_void_p, "EventData"), (["in"], c_ulong, "DataLength"),
                  (["out"], POINTER(c_ulong), "BytesReturned")),
    ]


class KSIDENTIFIER(Structure):
    _fields_ = [("Set", GUID), ("Id", c_ulong), ("Flags", c_ulong)]


class KSPROPERTY_CAMERACONTROL_S(Structure):      # same layout as KSPROPERTY_VIDEOPROCAMP_S
    _fields_ = [("Property", KSIDENTIFIER), ("Value", c_long), ("Flags", c_ulong), ("Capabilities", c_ulong)]


class KSPROPERTY_CAMERACONTROL_S2(Structure):
    _fields_ = [("Property", KSIDENTIFIER), ("Value1", c_long), ("Flags", c_ulong),
                ("Capabilities", c_ulong), ("Value2", c_long)]


class KSP_NODE(Structure):
    _fields_ = [("Property", KSIDENTIFIER), ("NodeId", c_ulong), ("Reserved", c_ulong)]


class KSPROPERTY_CAMERACONTROL_NODE_S(Structure):
    _fields_ = [("NodeProperty", KSP_NODE), ("Value", c_long), ("Flags", c_ulong), ("Capabilities", c_ulong)]


class KSPROPERTY_CAMERACONTROL_NODE_S2(Structure):
    _fields_ = [("NodeProperty", KSP_NODE), ("Value1", c_long), ("Flags", c_ulong),
                ("Capabilities", c_ulong), ("Value2", c_long)]


# ----------------------------------------------------------------------------- kernel32 (ks-file)
_k32 = WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, c_void_p, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, c_void_p, wintypes.DWORD, c_void_p,
                                 wintypes.DWORD, POINTER(wintypes.DWORD), c_void_p]
_k32.DeviceIoControl.restype = wintypes.BOOL
_k32.GetOverlappedResult.argtypes = [wintypes.HANDLE, c_void_p, POINTER(wintypes.DWORD), wintypes.BOOL]
_k32.GetOverlappedResult.restype = wintypes.BOOL
_k32.CreateEventW.argtypes = [c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_k32.CreateEventW.restype = wintypes.HANDLE
_k32.ResetEvent.argtypes = [wintypes.HANDLE]
_k32.ResetEvent.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL
_k32.CancelIo.argtypes = [wintypes.HANDLE]
_k32.CancelIo.restype = wintypes.BOOL

IOCTL_KS_PROPERTY = 0x002F0003          # CTL_CODE(FILE_DEVICE_KS, 0, METHOD_NEITHER, FILE_ANY_ACCESS)
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 0x1, 0x2
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL, FILE_FLAG_OVERLAPPED = 0x80, 0x40000000
ERROR_IO_PENDING = 997
INVALID_HANDLE_VALUE = c_void_p(-1).value


class OVERLAPPED(Structure):
    _fields_ = [("Internal", c_void_p), ("InternalHigh", c_void_p), ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


class KsError(OSError):
    def __init__(self, winerror: int, msg: str):
        super().__init__(None, msg, None, winerror)


# ----------------------------------------------------------------------------- helpers
_VIDPID = re.compile(r"vid_([0-9a-f]{4}).*?pid_([0-9a-f]{4})", re.I)


def thread_init() -> None:
    """Initialise COM for the calling (worker) thread."""
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:  # already initialised with another model - fine for our use
        pass


def thread_uninit() -> None:
    try:
        comtypes.CoUninitialize()
    except OSError:
        pass


def _monikers():
    dev_enum = comtypes.CoCreateInstance(CLSID_SystemDeviceEnum, ICreateDevEnum, comtypes.CLSCTX_INPROC_SERVER)
    enum = dev_enum.CreateClassEnumerator(CLSID_VideoInputDeviceCategory, 0)
    if not enum:
        log.warning("DirectShow reports no video input devices (frozen=%s)", bool(getattr(sys, "frozen", False)))
        return
    while True:
        try:
            moniker, fetched = enum.Next(1)
        except (COMError, ValueError):
            return
        if not fetched or not moniker:
            return
        yield moniker


def _bag(moniker):
    return moniker.BindToStorage(None, None, IPropertyBag._iid_).QueryInterface(IPropertyBag)


def _read_prop(bag, name: str) -> str:
    try:
        val = bag.Read(name, pErrorLog=None)
        return "" if val is None else str(val)
    except (COMError, OSError, ValueError):
        return ""


def list_devices() -> list[CameraInfo]:
    """All DirectShow video input devices, in DirectShow/OpenCV-CAP_DSHOW index order."""
    out: list[CameraInfo] = []
    for idx, moniker in enumerate(_monikers()):
        try:
            bag = _bag(moniker)
        except COMError:
            continue
        name = _read_prop(bag, "FriendlyName") or f"Video device {idx}"
        path = _read_prop(bag, "DevicePath")
        vid = pid = ""
        m = _VIDPID.search(path)
        if m:
            vid, pid = m.group(1).lower(), m.group(2).lower()
        out.append(CameraInfo(id=path or f"index:{idx}", name=name, backend="uvc",
                              vid=vid, pid=pid, model=model_from_usb(vid, pid)))
    return out


def _find_moniker(info: CameraInfo):
    for idx, moniker in enumerate(_monikers()):
        bag = _bag(moniker)
        path = _read_prop(bag, "DevicePath") or f"index:{idx}"
        if path == info.id:
            return moniker, bag
    raise CameraError(f"device not found: {info.name}")


def _hr(e: Exception) -> str:
    code = getattr(e, "hresult", None)
    if isinstance(code, int):
        return f"hr=0x{code & 0xFFFFFFFF:08X}"
    win = getattr(e, "winerror", None)
    if isinstance(win, int):
        return f"winerror={win}"
    return type(e).__name__


# ----------------------------------------------------------------------------- transports
class _Transport:
    """Raw KS property access. Subclasses provide ``_ks(inbuf, outbuf) -> bytes returned``."""
    name = "?"
    rel_styles: tuple = ("ks",)

    def _ks(self, inbuf, outbuf) -> int:
        raise NotImplementedError

    def close(self) -> None:
        pass

    @staticmethod
    def _req(propset: GUID, prop: int, ktype: int, value: int = 0, flags: int = 0) -> KSPROPERTY_CAMERACONTROL_S2:
        # usbvideo.sys answers camera-control requests with 40 bytes (the S2 layout), so every
        # request/data buffer uses S2; Value1 sits where KSPROPERTY_CAMERACONTROL_S has Value.
        s = KSPROPERTY_CAMERACONTROL_S2()
        s.Property.Set = propset
        s.Property.Id = prop
        s.Property.Flags = ktype
        s.Value1 = int(value)
        s.Flags = flags
        return s

    # --- generic KS ops ------------------------------------------------------------
    def ks_get(self, propset: GUID, prop: int) -> tuple[int, int, int]:
        req = self._req(propset, prop, KSPROPERTY_TYPE_GET)
        out = KSPROPERTY_CAMERACONTROL_S2()
        self._ks(req, out)
        return int(out.Value1), int(out.Flags), int(out.Capabilities)

    def ks_set(self, propset: GUID, prop: int, value: int, flags: int) -> None:
        req = self._req(propset, prop, KSPROPERTY_TYPE_SET, value, flags)
        self._ks(req, req)

    def ks_set2(self, prop: int, v1: int, v2: int, flags: int) -> None:
        s = KSPROPERTY_CAMERACONTROL_S2()
        s.Property.Set = PROPSETID_VIDCAP_CAMERACONTROL
        s.Property.Id = prop
        s.Property.Flags = KSPROPERTY_TYPE_SET
        s.Value1, s.Value2, s.Flags = int(v1), int(v2), flags
        self._ks(s, s)

    def ks_range(self, propset: GUID, prop: int) -> Optional[tuple[int, int, int]]:
        req = self._req(propset, prop, KSPROPERTY_TYPE_BASICSUPPORT)
        buf = (c_ubyte * 512)()
        try:
            n = self._ks(req, buf)
        except (COMError, OSError):
            return None
        return parse_basic_support(bytes(buf)[: int(n)])

    # --- node-addressed ops (usbvideo.sys wants camera controls on the camera-terminal node) ----
    _node: Optional[int] = None
    _node_searched = False

    _topo: Optional[list] = None

    def topology(self) -> list:
        """Node type GUIDs (16 raw bytes each) of the filter's topology, in node-id order (cached)."""
        if self._topo is not None:
            return self._topo
        self._topo = []
        req = KSIDENTIFIER()
        req.Set = KSPROPSETID_Topology
        req.Id = KSPROPERTY_TOPOLOGY_NODES
        req.Flags = KSPROPERTY_TYPE_GET
        buf = (c_ubyte * 2048)()
        try:
            n = self._ks(req, buf)
        except (COMError, OSError) as e:
            log.info("topology query failed: %s", e)
            return self._topo
        raw = bytes(buf)[: int(n)]
        if len(raw) >= 8:
            count = int.from_bytes(raw[4:8], "little")
            self._topo = [raw[8 + 16 * i: 24 + 16 * i] for i in range(count) if len(raw) >= 24 + 16 * i]
        return self._topo

    def camera_node(self) -> Optional[int]:
        """Index of the KSNODETYPE_VIDEO_CAMERA_TERMINAL node (cached)."""
        if self._node_searched:
            return self._node
        self._node_searched = True
        want = bytes(KSNODETYPE_VIDEO_CAMERA_TERMINAL)
        topo = self.topology()
        self._node = next((i for i, t in enumerate(topo) if t == want), None)
        log.info("camera terminal node: %s (of %d nodes)", self._node, len(topo))
        return self._node

    # --- UVC extension units (vendor controls, addressed to their topology node) --------
    def xu_supported(self, xu: GUID, node: int) -> bool:
        req = KSP_NODE()
        req.Property.Set = xu
        req.Property.Id = 0
        req.Property.Flags = KSPROPERTY_TYPE_SETSUPPORT | KSPROPERTY_TYPE_TOPOLOGY
        req.NodeId = node
        try:
            self._ks(req, None)
            return True
        except (COMError, OSError):
            return False

    def xu_node(self, xu: GUID) -> Optional[int]:
        """Topology node that implements extension unit ``xu`` (cached), or None."""
        cache = self.__dict__.setdefault("_xu_nodes", {})
        key = str(xu)
        if key not in cache:
            topo = self.topology()
            dev = bytes(KSNODETYPE_DEV_SPECIFIC)
            nodes = [i for i, t in enumerate(topo) if t == dev] or list(range(len(topo) or 16))
            cache[key] = next((i for i in nodes if self.xu_supported(xu, i)), None)
            log.info("extension unit %s: node %s (candidates %s)", key, cache[key], nodes)
        return cache[key]

    def _xu_req(self, xu: GUID, node: int, selector: int, ktype: int) -> KSP_NODE:
        req = KSP_NODE()
        req.Property.Set = xu
        req.Property.Id = selector
        req.Property.Flags = ktype | KSPROPERTY_TYPE_TOPOLOGY
        req.NodeId = node
        return req

    def xu_get(self, xu: GUID, node: int, selector: int, size: int = 64) -> bytes:
        buf = (c_ubyte * size)()
        n = self._ks(self._xu_req(xu, node, selector, KSPROPERTY_TYPE_GET), buf)
        return bytes(buf)[: int(n)]

    def xu_set(self, xu: GUID, node: int, selector: int, data: bytes) -> None:
        buf = (c_ubyte * len(data)).from_buffer_copy(data)
        self._ks(self._xu_req(xu, node, selector, KSPROPERTY_TYPE_SET), buf)

    def _node_req(self, cls, prop: int, ktype: int):
        node = self.camera_node()
        if node is None:
            raise KsError(1168, "no camera terminal node")
        s = cls()
        s.NodeProperty.Property.Set = PROPSETID_VIDCAP_CAMERACONTROL
        s.NodeProperty.Property.Id = prop
        s.NodeProperty.Property.Flags = ktype | KSPROPERTY_TYPE_TOPOLOGY
        s.NodeProperty.NodeId = node
        return s

    def node_set(self, prop: int, value: int, flags: int) -> None:
        s = self._node_req(KSPROPERTY_CAMERACONTROL_NODE_S, prop, KSPROPERTY_TYPE_SET)
        s.Value, s.Flags = int(value), flags
        self._ks(s, s)

    def node_get(self, prop: int) -> tuple[int, int]:
        s = self._node_req(KSPROPERTY_CAMERACONTROL_NODE_S, prop, KSPROPERTY_TYPE_GET)
        out = KSPROPERTY_CAMERACONTROL_NODE_S()
        self._ks(s, out)
        return int(out.Value), int(out.Flags)

    def node_set2(self, prop: int, v1: int, v2: int, flags: int) -> None:
        s = self._node_req(KSPROPERTY_CAMERACONTROL_NODE_S2, prop, KSPROPERTY_TYPE_SET)
        s.Value1, s.Value2, s.Flags = int(v1), int(v2), flags
        self._ks(s, s)

    def node_range(self, prop: int) -> Optional[tuple[int, int, int]]:
        try:
            s = self._node_req(KSPROPERTY_CAMERACONTROL_NODE_S, prop, KSPROPERTY_TYPE_BASICSUPPORT)
        except KsError:
            return None
        buf = (c_ubyte * 512)()
        try:
            n = self._ks(s, buf)
        except (COMError, OSError):
            return None
        return parse_basic_support(bytes(buf)[: int(n)])

    # --- camera control (what UvcCamera uses) -----------------------------------------
    def cc_range(self, prop: int) -> Optional[tuple[int, int, int, int, int]]:
        r = self.ks_range(PROPSETID_VIDCAP_CAMERACONTROL, prop)
        if r is None:
            return None
        caps = 0
        try:
            _v, _f, caps = self.ks_get(PROPSETID_VIDCAP_CAMERACONTROL, prop)
        except (COMError, OSError):
            pass
        default = r[0] if prop in (CC_ZOOM, CC_FOCUS) else 0
        return r[0], r[1], r[2], default, caps

    def cc_get(self, prop: int) -> tuple[int, int]:
        v, f, _c = self.ks_get(PROPSETID_VIDCAP_CAMERACONTROL, prop)
        return v, f

    def cc_set(self, prop: int, value: int, flags: int, style: str = "ks") -> None:
        self.ks_set(PROPSETID_VIDCAP_CAMERACONTROL, prop, value, flags)

    def vpa_range(self, prop: int):
        r = self.ks_range(PROPSETID_VIDCAP_VIDEOPROCAMP, prop)
        if r is None:
            return None
        try:
            _v, _f, caps = self.ks_get(PROPSETID_VIDCAP_VIDEOPROCAMP, prop)
        except (COMError, OSError):
            caps = 0
        return r[0], r[1], r[2], 0, caps

    def vpa_get(self, prop: int) -> tuple[int, int]:
        v, f, _c = self.ks_get(PROPSETID_VIDCAP_VIDEOPROCAMP, prop)
        return v, f

    def vpa_set(self, prop: int, value: int, flags: int) -> None:
        self.ks_set(PROPSETID_VIDCAP_VIDEOPROCAMP, prop, value, flags)


class KsFileTransport(_Transport):
    """Open the KS filter directly: CreateFile(device path) + IOCTL_KS_PROPERTY."""
    name = "ks-file"

    def __init__(self, path: str):
        h = _k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OVERLAPPED, None)
        if not h or h == INVALID_HANDLE_VALUE:
            err = get_last_error()
            raise KsError(err, f"CreateFile failed (winerror {err})")
        self._h = h
        self._event = _k32.CreateEventW(None, True, False, None)

    def _ks(self, inbuf, outbuf) -> int:
        ov = OVERLAPPED()
        ov.hEvent = self._event
        _k32.ResetEvent(self._event)
        n = wintypes.DWORD(0)
        out_p, out_n = (None, 0) if outbuf is None else (addressof(outbuf), sizeof(outbuf))
        ok = _k32.DeviceIoControl(self._h, IOCTL_KS_PROPERTY, addressof(inbuf), sizeof(inbuf),
                                  out_p, out_n, byref(n), byref(ov))
        if not ok:
            err = get_last_error()
            if err != ERROR_IO_PENDING:
                raise KsError(err, f"IOCTL_KS_PROPERTY failed (winerror {err})")
            if not _k32.GetOverlappedResult(self._h, byref(ov), byref(n), True):
                err = get_last_error()
                raise KsError(err, f"IOCTL_KS_PROPERTY failed (winerror {err})")
        return int(n.value)

    def close(self) -> None:
        if getattr(self, "_h", None):
            _k32.CloseHandle(self._h)
            self._h = None
        if getattr(self, "_event", None):
            _k32.CloseHandle(self._event)
            self._event = None


class DShowTransport(_Transport):
    """DirectShow capture filter: IAMCameraControl / IAMVideoProcAmp (+ IKsControl)."""
    name = "dshow"

    def __init__(self, filt, name: str = "dshow"):
        self.name = name
        self._filter = filt
        self._cc = self._qi(IAMCameraControl)
        self._vpa = self._qi(IAMVideoProcAmp)
        self._ksc = self._qi(IKsControl)
        if self._cc is None and self._ksc is None:
            raise CameraError("the capture filter exposes no camera controls")
        self.rel_styles = tuple(s for s, ok in (("ks", self._ksc is not None), ("iam", self._cc is not None)) if ok)

    def _qi(self, iface):
        try:
            return self._filter.QueryInterface(iface)
        except COMError:
            return None

    def _ks(self, inbuf, outbuf) -> int:
        if self._ksc is None:
            raise KsError(0, "IKsControl not available")
        out_p, out_n = (None, 0) if outbuf is None else (addressof(outbuf), sizeof(outbuf))
        return int(self._ksc.KsProperty(addressof(inbuf), sizeof(inbuf), out_p, out_n))

    def cc_range(self, prop: int):
        if self._cc is not None:
            try:
                return tuple(int(x) for x in self._cc.GetRange(prop))
            except COMError:
                pass
        return super().cc_range(prop) if self._ksc is not None else None

    def cc_get(self, prop: int) -> tuple[int, int]:
        if self._cc is not None:
            try:
                v, f = self._cc.Get(prop)
                return int(v), int(f)
            except COMError:
                if self._ksc is None:
                    raise
        return super().cc_get(prop)

    def cc_set(self, prop: int, value: int, flags: int, style: str = "iam") -> None:
        if style == "iam" and self._cc is not None:
            self._cc.Set(prop, int(value), flags)
            return
        super().cc_set(prop, value, flags)

    def vpa_range(self, prop: int):
        if self._vpa is not None:
            try:
                return tuple(int(x) for x in self._vpa.GetRange(prop))
            except COMError:
                return None
        return super().vpa_range(prop) if self._ksc is not None else None

    def vpa_get(self, prop: int) -> tuple[int, int]:
        if self._vpa is not None:
            v, f = self._vpa.Get(prop)
            return int(v), int(f)
        return super().vpa_get(prop)

    def vpa_set(self, prop: int, value: int, flags: int) -> None:
        if self._vpa is not None:
            self._vpa.Set(prop, int(value), flags)
            return
        super().vpa_set(prop, value, flags)

    def close(self) -> None:
        self._cc = self._vpa = self._ksc = self._filter = None


# ----------------------------------------------------------------------------- open strategies
def _open_dshow(info: CameraInfo, *, iid=IID_IBaseFilter, with_ctx: bool = False):
    moniker, _bag_ = _find_moniker(info)
    pbc = None
    if with_ctx:
        pbc = POINTER(IUnknown)()
        hr = WinDLL("ole32").CreateBindCtx(0, byref(pbc))
        if hr != 0:
            raise OSError(hr, "CreateBindCtx failed")
    filt = moniker.BindToObject(pbc, None, iid)
    return DShowTransport(filt, "dshow-ctx" if with_ctx else ("dshow" if iid == IID_IBaseFilter else "dshow-unk"))


def _open_dshow_manual(info: CameraInfo):
    _moniker, bag = _find_moniker(info)
    clsid = _read_prop(bag, "CLSID")
    if not clsid:
        raise CameraError("moniker has no CLSID property")
    obj = comtypes.CoCreateInstance(GUID(clsid), IUnknown, comtypes.CLSCTX_INPROC_SERVER)
    obj.QueryInterface(IPersistPropertyBag).Load(bag, None)
    return DShowTransport(obj, "dshow-manual")


def _open_ksfile(info: CameraInfo):
    if not info.id.startswith("\\\\?\\"):
        raise CameraError("no device interface path (virtual camera?)")
    return KsFileTransport(info.id)


# Verified per-model behaviour (see docs/HARDWARE.md). (vid, pid) -> settings
MODEL_QUIRKS = {
    # Logitech PTZ Pro 2: relative pan/tilt only (single speed, slows itself when zoomed in),
    # via IAMCameraControl with 0x12. Zoom motor timing measured with probe --speed (2 runs,
    # 2026-11-28 15:21/15:25): 100->550 ~5.9 s, 550->1000 ~2.5 s, 100->1000 ~8.9 s;
    # 1000->550 ~2.45 s, 550->100 ~5.85 s, 1000->100 ~7.6 s; start latency 0.13 s in / 0.3 s out.
    ("046d", "085f"): {
        "rel": ("iam", FLAGS_RELATIVE | FLAGS_MANUAL),
        # Zoom calibrated from the video (tools/motion_test.py --zoomcal, 2026-11-28 18:18):
        # magnification is linear in zoom units (1000 = 9.5x). Knots = seconds of travel of ONE
        # continuous glide, counted from when the lens starts (start latency separate).
        "motion": {"zoom_in_knots": [[100, 0.0], [115, 0.516], [130, 1.078], [150, 1.672], [170, 2.172],
                                     [200, 2.735], [230, 3.141], [270, 3.578], [320, 4.031], [380, 4.531],
                                     [450, 5.063], [530, 5.563], [620, 6.078], [720, 6.578], [850, 7.203],
                                     [1000, 7.953]],
                   # zoom-out in mirrored positions (1100 - zoom): 1000 -> 850 in 0.67 s ... -> 100 7.9 s
                   "zoom_out_knots": [[100, 0.0], [250, 0.672], [380, 1.375], [480, 1.875], [570, 2.344],
                                      [650, 2.578], [720, 3.125], [780, 3.672], [830, 4.109], [870, 4.516],
                                      [900, 4.922], [930, 5.484], [950, 5.984], [970, 6.578], [985, 7.141],
                                      [1000, 7.906]],
                   "zoom_start_in_s": 0.28, "zoom_start_out_s": 0.23,
                   # lost per queued hop inside the sticky zone (motion_test --zoom 2026-12-12 09:20)
                   "zoom_chain_in_s": 0.045, "zoom_chain_out_s": 0.02,
                   # below ~475 a MOVING lens ignores new targets until it leaves that zone or stops
                   # (then goes to the latest): interrupt tests 18:18 - so the app hops there
                   "zoom_sticky_below": 475,
                   # stop leads, validated by motion_test --zoom 18:28: out +0.08..+0.15 s (= video
                   # latency), in above the zone +0.24 s
                   "zoom_lead_in_s": 0.05, "zoom_lead_out_s": 0.10,
                   "zoom_magnification": {"100": 1.0, "150": 1.5, "200": 1.99, "270": 2.67, "380": 3.72,
                                          "530": 5.06, "720": 6.88, "1000": 9.53}},
    },
}

STRATEGIES = {
    "dshow": lambda info: _open_dshow(info),
    "dshow-unk": lambda info: _open_dshow(info, iid=IUnknown._iid_),
    "dshow-ctx": lambda info: _open_dshow(info, with_ctx=True),
    "dshow-manual": _open_dshow_manual,
    "ks-file": _open_ksfile,
}
DEFAULT_ORDER = ("dshow", "dshow-unk", "dshow-manual", "dshow-ctx", "ks-file")


# ----------------------------------------------------------------------------- camera
class UvcCamera(PTZCamera):
    """UVC camera controls through the first transport that works. See module docstring."""

    # NEVER plain FLAGS_MANUAL (0x2) for relative moves: on the PTZ Pro 2 a STOP (value 0) sent
    # with 0x2 is ignored and the camera runs to its end stop - the bug of the old controller.
    # Probe 2026-11-28: 0x12, 0x10 and 0x0 all move AND stop correctly (via IAMCameraControl).
    REL_FLAG_CANDIDATES = (FLAGS_RELATIVE | FLAGS_MANUAL, FLAGS_RELATIVE, 0)

    def __init__(self, info: CameraInfo, rel_flags: int = -1, strategies=DEFAULT_ORDER):
        self.info = info
        self.caps = Capabilities()
        self.strategies = tuple(strategies)
        self.open_report: list[tuple[str, str]] = []      # (strategy, "ok" | error)
        self._t: Optional[_Transport] = None
        self._rel_flags_override = rel_flags
        self._rel_mode: dict[int, tuple[str, int]] = {}  # prop id -> (style, flags) that worked
        self._lxu_node: Optional[int] = None             # Logitech peripheral XU node (presets)
        self._xu_t: Optional[_Transport] = None          # side transport if the main one can't do XU
        self._lxu_len: dict[int, Optional[int]] = {}
        quirk = MODEL_QUIRKS.get((info.vid, info.pid), {})
        self.motion_hints = dict(quirk.get("motion", {}))
        if "rel" in quirk and rel_flags < 0:
            for pid in REL_IDS.values():
                self._rel_mode[pid] = quirk["rel"]

    @property
    def transport(self) -> str:
        return self._t.name if self._t else "-"

    # ---------------------------------------------------------------- open/close
    def open(self) -> None:
        self.open_report = []
        errors = []
        for name in self.strategies:
            try:
                t = STRATEGIES[name](self.info)
                # must at least answer a pan or zoom range to count as working
                if not any(t.cc_range(p) for p in (CC_PAN, CC_ZOOM, CC_TILT, CC_FOCUS)):
                    t.close()
                    raise CameraError("no PTZ controls answered")
            except Exception as e:  # noqa: BLE001
                msg = f"{_hr(e)} {e}".strip()
                self.open_report.append((name, msg))
                errors.append(f"{name}: {msg}")
                log.info("open strategy %s failed: %s", name, msg)
                continue
            self.open_report.append((name, "ok"))
            self._t = t
            break
        if self._t is None:
            raise CameraError("could not open camera controls (" + "; ".join(errors) + ")")
        self.caps = self._probe_caps()
        log.info("Opened %s via %s (%s %s:%s) caps: %s", self.info.name, self._t.name,
                 self.info.model or "unknown model", self.info.vid, self.info.pid, self.caps.summary())

    def close(self) -> None:
        if self._t is None:
            return
        for ax in (Axis.PAN, Axis.TILT, Axis.ZOOM, Axis.FOCUS):     # never leave anything moving
            if ax in self.caps.relative:
                try:
                    self.set_rel(ax, 0)
                except Exception:  # noqa: BLE001
                    pass
        try:
            self._t.close()
            if self._xu_t is not None:
                self._xu_t.close()
        finally:
            self._t = None
            self._xu_t = None
            self._lxu_node = None

    # ---------------------------------------------------------------- probing
    def cc_range(self, prop: int):
        return self._t.cc_range(prop) if self._t else None

    def _probe_caps(self) -> Capabilities:
        caps = Capabilities()
        t = self._t
        for ax, pid in ABS_IDS.items():
            r = t.cc_range(pid)
            if r and r[1] > r[0]:
                mn, mx, step, default, flags = r
                caps.absolute[ax] = Range(mn, mx, max(1, step), default, bool(flags & FLAGS_AUTO))
                try:
                    t.cc_get(pid)
                    caps.readable.add(ax)
                except Exception:  # noqa: BLE001
                    pass
        for ax, pid in REL_IDS.items():
            r = t.cc_range(pid)
            if r and (r[0] != 0 or r[1] != 0):
                caps.relative[ax] = Range(r[0], r[1], max(1, r[2]), 0, False)
        self._pantilt_node = False
        verified = MODEL_QUIRKS.get((self.info.vid, self.info.pid), {}).get("pantilt_combined_verified", False)
        if Axis.PAN in caps.relative and Axis.TILT in caps.relative and verified:
            # Only for models where a video-verified test proved PANTILT_RELATIVE moves AND stops.
            can_ks = not isinstance(t, DShowTransport) or t._ksc is not None
            if can_ks and t.node_range(CC_PANTILT_RELATIVE) is not None:
                caps.combined_pantilt = True          # one command moves both axes (diagonals)
                self._pantilt_node = True
            else:
                caps.combined_pantilt = can_ks and t.ks_range(PROPSETID_VIDCAP_CAMERACONTROL,
                                                              CC_PANTILT_RELATIVE) is not None
        self._find_logitech_xu(t, caps)
        for name, pid in VPA_NAMES.items():
            r = t.vpa_range(pid)
            if r and r[1] > r[0]:
                caps.image[name] = Range(r[0], r[1], max(1, r[2]), r[3], bool(r[4] & FLAGS_AUTO))
        r = t.cc_range(CC_EXPOSURE)
        if r and r[1] > r[0]:
            caps.image["exposure"] = Range(r[0], r[1], max(1, r[2]), r[3], bool(r[4] & FLAGS_AUTO))
        return caps

    def _find_logitech_xu(self, t: _Transport, caps: Capabilities) -> None:
        """Logitech PTZ cameras keep 8 pan/tilt/zoom presets in the camera (a vendor extension
        unit) - the only way to return to a pan/tilt position on cameras that can't report it."""
        self._lxu_node = None
        if self.info.vid != "046d" or self.info.pid not in LOGITECH_PRESET_PIDS:
            return
        tries = [t] if not isinstance(t, DShowTransport) or t._ksc is not None else []
        if not isinstance(t, KsFileTransport) and self.info.id.startswith("\\\\?\\"):
            tries.append(None)                     # lazily opened ks-file side transport
        for tr in tries:
            try:
                if tr is None:
                    tr = KsFileTransport(self.info.id)
                    self._xu_t = tr
                node = tr.xu_node(XU_LOGITECH_PERIPHERAL)
            except Exception as e:  # noqa: BLE001
                log.info("Logitech XU lookup failed on %s: %s", getattr(tr, "name", "ks-file"), e)
                node = None
            if node is not None:
                self._lxu_node = node
                if tr is not self._xu_t and self._xu_t is not None:
                    self._xu_t.close()
                    self._xu_t = None
                caps.hw_presets = LXU_PRESET_COUNT
                log.info("Logitech peripheral XU on node %d via %s: %d camera presets",
                         node, tr.name, LXU_PRESET_COUNT)
                return
        if self._xu_t is not None:
            self._xu_t.close()
            self._xu_t = None

    def _lxu_write(self, selector: int, payload: bytes) -> None:
        if self._lxu_node is None:
            raise CameraError("this camera has no Logitech preset control")
        t = self._xu_t or self._t
        n = self._lxu_len.get(selector, -1)
        if n == -1:                                # learn the control's size from a GET
            try:
                n = len(t.xu_get(XU_LOGITECH_PERIPHERAL, self._lxu_node, selector)) or None
            except (COMError, OSError):
                n = None
            self._lxu_len[selector] = n
        last: Optional[Exception] = None
        for size in ([n] if n else [4, len(payload), 1]):
            if size < len(payload) and any(payload[size:]):
                continue
            try:
                t.xu_set(XU_LOGITECH_PERIPHERAL, self._lxu_node, selector, payload.ljust(size, b"\0")[:size])
                self._lxu_len[selector] = size
                return
            except (COMError, OSError) as e:
                last = e
        raise CameraError(f"Logitech XU selector {selector} rejected: {last}")

    def hw_preset_save(self, slot: int) -> None:
        if not 1 <= slot <= LXU_PRESET_COUNT:
            raise CameraError(f"camera preset {slot} out of range 1..{LXU_PRESET_COUNT}")
        self._lxu_write(LXU_PANTILT_MODE, bytes([LXU_SAVE_BASE + slot]))

    def hw_preset_recall(self, slot: int) -> None:
        if not 1 <= slot <= LXU_PRESET_COUNT:
            raise CameraError(f"camera preset {slot} out of range 1..{LXU_PRESET_COUNT}")
        self._lxu_write(LXU_PANTILT_MODE, bytes([LXU_GOTO_BASE + slot]))

    def hw_home(self) -> None:
        self._lxu_write(LXU_PANTILT_MODE, bytes([LXU_HOME]))

    def xu_step(self, pan_steps: int, tilt_steps: int) -> None:
        """Logitech step move: pan and tilt together in ONE command (small fixed steps)."""
        self._lxu_write(LXU_PANTILT_RELATIVE, bytes([0, pan_steps & 0xFF, 0, tilt_steps & 0xFF]))

    # ---------------------------------------------------------------- absolute
    def get_abs(self, axis: Axis) -> Optional[int]:
        if self._t is None or axis not in ABS_IDS:
            return None
        return self._t.cc_get(ABS_IDS[axis])[0]

    def set_abs(self, axis: Axis, value: int) -> None:
        if self._t is None:
            raise CameraError("camera not open")
        rng = self.caps.absolute.get(axis)
        if rng is not None:
            value = rng.clamp(value)
        self._t.cc_set(ABS_IDS[axis], int(value), FLAGS_MANUAL)

    # ---------------------------------------------------------------- relative
    def send_relative(self, prop: int, value: int, style: str, flags: int) -> None:
        """Low-level: used by the probe to test every call style."""
        self._t.cc_set(prop, int(value), flags, style=style)

    def _set_relative_prop(self, prop: int, value: int) -> None:
        """Send a relative command, discovering which call style/flags the driver accepts."""
        if prop in self._rel_mode:
            style, flags = self._rel_mode[prop]
            if style in self._t.rel_styles:
                self._t.cc_set(prop, int(value), flags, style=style)
                return
            del self._rel_mode[prop]     # quirk names a style this transport lacks: rediscover
        candidates = ((self._rel_flags_override,) if self._rel_flags_override >= 0
                      else self.REL_FLAG_CANDIDATES)
        last_err: Optional[Exception] = None
        for flags in candidates:
            for style in self._t.rel_styles:
                try:
                    self._t.cc_set(prop, int(value), flags, style=style)
                except (COMError, OSError) as e:
                    last_err = e
                    continue
                self._rel_mode[prop] = (style, flags)
                log.info("Relative %s works via %s/%s flags=0x%x", CC_NAMES.get(prop, prop),
                         self._t.name, style, flags)
                return
        raise CameraError(f"relative {CC_NAMES.get(prop, prop)} rejected: {last_err}")

    def set_rel(self, axis: Axis, raw_speed: int) -> None:
        self._set_relative_prop(REL_IDS[axis], int(raw_speed))

    def set_rel_pantilt(self, pan_raw: int, tilt_raw: int) -> None:
        if self.caps.combined_pantilt:
            flags = self._rel_mode.get(CC_PAN_RELATIVE, ("ks", FLAGS_RELATIVE | FLAGS_MANUAL))[1]
            try:
                if getattr(self, "_pantilt_node", False):
                    self._t.node_set2(CC_PANTILT_RELATIVE, pan_raw, tilt_raw, flags)
                else:
                    self._t.ks_set2(CC_PANTILT_RELATIVE, pan_raw, tilt_raw, flags)
                return
            except (COMError, OSError) as e:
                log.warning("PANTILT_RELATIVE failed (%s); falling back to separate commands", e)
                self.caps.combined_pantilt = False
        PTZCamera.set_rel_pantilt(self, pan_raw, tilt_raw)    # separate commands, stop-first

    # ---------------------------------------------------------------- auto modes
    def get_auto(self, axis: Axis) -> Optional[bool]:
        if self._t is None or axis not in ABS_IDS:
            return None
        try:
            return bool(self._t.cc_get(ABS_IDS[axis])[1] & FLAGS_AUTO)
        except (COMError, OSError):
            return None

    def set_auto(self, axis: Axis, on: bool) -> None:
        if self._t is None:
            raise CameraError("camera not open")
        pid = ABS_IDS[axis]
        val, _flags = self._t.cc_get(pid)
        self._t.cc_set(pid, int(val), FLAGS_AUTO if on else FLAGS_MANUAL)

    # ---------------------------------------------------------------- image properties
    def get_image(self, name: str) -> Optional[tuple[int, bool]]:
        try:
            if name == "exposure":
                v, f = self._t.cc_get(CC_EXPOSURE)
            elif name in VPA_NAMES:
                v, f = self._t.vpa_get(VPA_NAMES[name])
            else:
                return None
            return int(v), bool(f & FLAGS_AUTO)
        except (COMError, OSError):
            return None

    def set_image(self, name: str, value: int, auto: bool = False) -> None:
        flags = FLAGS_AUTO if auto else FLAGS_MANUAL
        if name == "exposure":
            self._t.cc_set(CC_EXPOSURE, int(value), flags)
        elif name in VPA_NAMES:
            self._t.vpa_set(VPA_NAMES[name], int(value), flags)
        else:
            raise CameraError(f"image property {name} not supported")

    def raw(self) -> Optional[_Transport]:
        """Low-level transport access for tools/probe_camera.py."""
        return self._t
