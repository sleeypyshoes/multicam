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
