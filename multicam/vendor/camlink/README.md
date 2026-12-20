# camlink (bundled)

The DJI Osmo connection library from **Osmo Client** by luisreysan and contributors:
<https://github.com/luisreysan/osmo-client>, MIT License (see `LICENSE` and `NOTICE.md` here).
Copied from commit 96cff353fb2ea582ed2e9835b183a82aeecf430b (camlink 1.7.0, 24 Oct 2026).

Changes made for multicam-viewer:

- `util.log()` writes to Python's `logging` (logger `camlink`) instead of printing.
- `datalink.py` also sends the once-a-second "app is here" message (`00/88`) to an Osmo Nano,
  to stop it powering off while connected. The message is the one the MIT-licensed
  [Osmosis](https://github.com/KonradIT/osmosis) project uses to hold a Nano session.
- `watchdog.py` is Osmo Client's `client/watchdog.py`, unchanged.
- Left out: `registry.py`, `media.py`, `vcam.py` (not used here).

Unofficial and independent: not affiliated with, endorsed or sponsored by DJI.
