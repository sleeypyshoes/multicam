"""Camera drivers. Register new drivers in DRIVERS."""

from .base import SETTING_KEYS, SETTING_LABELS, Camera, CameraError, CameraState
from .borrowed import BorrowedCamera
from .device import DeviceCamera
from .dji_osmo import DjiOsmoCamera
from .gphoto2_usb import GPhoto2Camera
from .relay import RelayCamera
from .simulated import SimulatedCamera
from .sony_crsdk import SonyCrSdkCamera
from .sony_remote_api import SonyRemoteApiCamera
from .webcam import WebcamCamera

DRIVERS: dict[str, type[Camera]] = {
    SimulatedCamera.driver: SimulatedCamera,
    SonyRemoteApiCamera.driver: SonyRemoteApiCamera,
    SonyCrSdkCamera.driver: SonyCrSdkCamera,
    DjiOsmoCamera.driver: DjiOsmoCamera,
    RelayCamera.driver: RelayCamera,
    DeviceCamera.driver: DeviceCamera,
    BorrowedCamera.driver: BorrowedCamera,
    GPhoto2Camera.driver: GPhoto2Camera,
    WebcamCamera.driver: WebcamCamera,
}

# Options each driver accepts, shown in the "Add camera" screen.
DRIVER_FIELDS = {
    "simulated": [],
    "sony_remote_api": [
        {"key": "endpoint", "label": "API address (blank = find automatically)",
         "placeholder": "http://192.168.122.1:8080/sony"},
    ],
    "sony_crsdk": [
        {"key": "ip", "label": "Camera IP address", "placeholder": "192.168.1.51"},
        {"key": "user", "label": "Camera user name (Access Authen. Info on the camera)", "placeholder": ""},
        {"key": "password", "label": "Camera password (same place)", "placeholder": "", "secret": True},
    ],
    "relay": [
        {"key": "host", "label": "Relay box name or IP address", "placeholder": "camrelay1.local"},
    ],
    "gphoto2_usb": [],
    "device": [],
    "borrowed": [],
    "webcam": [{"key": "device", "label": "Which camera", "type": "webcam"}],
    "dji_osmo": [
        {"key": "address", "label": "Camera (use Find, or leave blank for the nearest one)",
         "placeholder": "Bluetooth address"},
        {"key": "network", "label": "Wi-Fi for the camera to join", "type": "wifi"},
        {"key": "password", "label": "Password for that Wi-Fi", "placeholder": "", "secret": True},
    ],
}

__all__ = [
    "Camera", "CameraError", "CameraState", "DRIVERS", "DRIVER_FIELDS",
    "SETTING_KEYS", "SETTING_LABELS",
]
