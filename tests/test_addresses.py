import subprocess
import sys
from types import SimpleNamespace

from multicam import addresses

IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
\tinet6 ::1 prefixlen 128
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet6 fe80::1c2d%en0 prefixlen 64 secured scopeid 0x6
\tinet 192.168.1.23 netmask 0xffffff00 broadcast 192.168.1.255
"""


def test_a_mac_is_asked_for_its_interfaces(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(addresses.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=IFCONFIG))
    assert addresses.own_addresses() == ["127.0.0.1", "192.168.1.23"]


def test_none_rather_than_a_fault(monkeypatch):
    def late(*a, **k):
        raise subprocess.TimeoutExpired("ifconfig", 5)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(addresses.subprocess, "run", late)
    assert addresses.own_addresses() == []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(addresses.socket, "getaddrinfo", lambda *a: (_ for _ in ()).throw(OSError()))
    assert addresses.own_addresses() == []
    monkeypatch.setattr(addresses.socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", ("192.168.1.5", 0))])
    assert addresses.own_addresses() == ["192.168.1.5"]


def on_two_networks(monkeypatch):
    """A Pi on a Wi-Fi, with a hotspot of its own on a second adapter. Its name only gives the first."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(addresses.socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", ("192.168.1.218", 0))] * 2)
    monkeypatch.setattr(addresses.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="192.168.1.218 10.43.0.1 fd00::1 \n"))


def test_linux_gives_every_network_it_is_on(monkeypatch):
    on_two_networks(monkeypatch)
    assert addresses.own_addresses() == ["192.168.1.218", "10.43.0.1"]


def test_cameras_are_looked_for_on_the_hotspot_too(monkeypatch):
    """Osmo cameras by address, older Sonys by a question on each network; phones are given both addresses."""
    from multicam import lan
    from multicam.cameras import sony_remote_api
    from multicam.vendor.camlink import lan as osmo_lan
    on_two_networks(monkeypatch)
    monkeypatch.setattr(osmo_lan, "local_ip_towards", lambda host: "192.168.1.218")
    assert osmo_lan.local_addresses() == ["192.168.1.218", "10.43.0.1"]
    assert sony_remote_api.local_addresses() == ["10.43.0.1", "192.168.1.218", ""]
    assert "10.43.0.1" in lan.lan_addresses()
    monkeypatch.setattr(osmo_lan, "_open", lambda host, port, timeout: host in ("10.43.0.57", "192.168.1.9"))
    monkeypatch.setattr(osmo_lan, "identify", lambda host, port: {"10.43.0.57": "OsmoAction5Pro-1"}.get(host))
    assert osmo_lan.find_camera("OsmoAction5Pro-1") == "10.43.0.57"
