from multicam.cameras.sony_crsdk import format_aperture, format_iso, format_shutter, format_wb, read_messages
from multicam.cameras.sony_remote_api import LiveviewParser, build_liveview_packet, parse_device_description
import struct


def test_iso():
    assert format_iso(800) == "800"
    assert format_iso(0xFFFFFF) == "AUTO"
    assert format_iso(0x10000000 | 3200) == "3200"  # extension bits ignored


def test_shutter():
    assert format_shutter((1 << 16) | 50) == "1/50"
    assert format_shutter((15 << 16) | 10) == '1.5"'
    assert format_shutter((30 << 16) | 1) == '30"'
    assert format_shutter(0) == "BULB"


def test_aperture():
    assert format_aperture(280) == "F2.8"
    assert format_aperture(400) == "F4.0"
    assert format_aperture(1100) == "F11"
    assert format_aperture(0xFFFF) == "--"


def test_wb():
    assert format_wb(0) == "Auto"
    assert format_wb(0x14) == "Tungsten"


def test_bridge_framing_handles_partial_messages():
    msg = b"J" + struct.pack(">I", 2) + b"{}" + b"F" + struct.pack(">I", 3) + b"abc"
    buf = bytearray(msg[:7])
    assert read_messages(buf) == [("J", b"{}")]
    buf += msg[7:]
    assert read_messages(buf) == [("F", b"abc")]
    assert buf == bytearray()


def test_liveview_parser_split_and_padding():
    pkts = build_liveview_packet(b"\xff\xd8frame1\xff\xd9", 1, padding=4) + build_liveview_packet(b"\xff\xd8f2\xff\xd9", 2)
    p = LiveviewParser()
    frames = []
    for i in range(0, len(pkts), 7):  # feed in awkward chunks
        frames += p.feed(pkts[i:i + 7])
    assert frames == [b"\xff\xd8frame1\xff\xd9", b"\xff\xd8f2\xff\xd9"]


def test_liveview_parser_resyncs_after_garbage():
    p = LiveviewParser()
    assert p.feed(b"junk" + build_liveview_packet(b"JPEG")) == [b"JPEG"]


def test_device_description():
    xml = """<root><device><friendlyName>ILCE-7M3</friendlyName>
    <av:X_ScalarWebAPI_DeviceInfo><av:X_ScalarWebAPI_ServiceList>
    <av:X_ScalarWebAPI_Service><av:X_ScalarWebAPI_ServiceType>guide</av:X_ScalarWebAPI_ServiceType>
    <av:X_ScalarWebAPI_ActionList_URL>http://192.168.122.1:8080/sony</av:X_ScalarWebAPI_ActionList_URL></av:X_ScalarWebAPI_Service>
    <av:X_ScalarWebAPI_Service><av:X_ScalarWebAPI_ServiceType>camera</av:X_ScalarWebAPI_ServiceType>
    <av:X_ScalarWebAPI_ActionList_URL>http://192.168.122.1:8080/sony</av:X_ScalarWebAPI_ActionList_URL></av:X_ScalarWebAPI_Service>
    </av:X_ScalarWebAPI_ServiceList></av:X_ScalarWebAPI_DeviceInfo></device></root>"""
    info = parse_device_description(xml)
    assert info == {"name": "ILCE-7M3", "endpoint": "http://192.168.122.1:8080/sony"}
