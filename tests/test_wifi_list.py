from multicam import wifi_list


def test_networks(monkeypatch):
    out = {
        "networks": "Interface name : Wi-Fi\n\nSSID 1 : Home: upstairs\n    Signal             : 45%\n"
                    "    Signal             : 81%\nSSID 2 : OsmoNano-1234\n    Signal : 90%\nSSID 3 : \n    Signal : 50%\n",
        "profiles": "Profiles on interface Wi-Fi:\n\nUser profiles\n-------------\n"
                    "    All User Profile     : Studio\n    All User Profile     : Home: upstairs\n    All User Profile     : DIRECT-abc\n",
        "-NoProfile": "Studio 3\r\n",
    }
    monkeypatch.setattr(wifi_list, "_run", lambda *cmd: next((v for k, v in out.items() if k in cmd), ""))
    monkeypatch.setattr(wifi_list.sys, "platform", "win32")
    r = wifi_list.networks()
    assert [n["name"] for n in r["networks"]] == ["Studio", "Home: upstairs"] and not r["blocked"]
    assert r["networks"][0]["current"] and r["networks"][1]["signal"] == 81
    out["networks"] = ""           # Windows refuses without Location: saved networks are still offered
    r = wifi_list.networks()
    assert r["blocked"] and [n["name"] for n in r["networks"]] == ["Studio", "Home: upstairs"]


def test_a_pi_offers_its_own_hotspot(monkeypatch):
    """Its hotspot comes first, also when a scan doesn't show it, beside the Wi-Fi its other adapter is on."""
    out = {
        ("nmcli", "-t", "-f", "IN-USE,SIGNAL,SSID", "device", "wifi", "list"): "*:70:Studio\n :40:Neighbour\n",
        ("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show", "--active"): "u1:802-11-wireless\nu2:802-11-wireless\nu3:loopback\n",
        ("nmcli", "-e", "no", "-g", "802-11-wireless.mode,802-11-wireless.ssid", "connection", "show", "u1"): "infrastructure\nStudio\n",
        ("nmcli", "-e", "no", "-g", "802-11-wireless.mode,802-11-wireless.ssid", "connection", "show", "u2"): "ap\nAutocue: 5G\n",
    }
    monkeypatch.setattr(wifi_list, "_run", lambda *cmd: out.get(cmd, ""))
    monkeypatch.setattr(wifi_list.sys, "platform", "linux")
    found = wifi_list.networks()["networks"]
    assert [(n["name"], n.get("own", False), n["current"], n["nearby"]) for n in found] == [
        ("Autocue: 5G", True, False, True), ("Studio", False, True, True), ("Neighbour", False, False, True)]
    out.clear()                    # no NetworkManager
    assert wifi_list.networks()["networks"] == []
