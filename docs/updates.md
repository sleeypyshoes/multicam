# Updates

## The Windows app

From v0.8 the Windows app updates itself from this project's GitHub Releases
(`update_repo` in `%USERPROFILE%\.multicam\config.json`, `sleeypyshoes/multicam`
by default; set it to `""` to turn checks off).

1. At start and every four hours the app asks GitHub for the latest release.
   If it is newer, the top bar shows **Update available: vX**.
2. Pressing it downloads the release zip, checks its size and its `.sha256`,
   and unpacks it to `%USERPROFILE%\.multicam\update\staged`. Nothing in the
   app folder changes yet. The button becomes **Restart to update**.
3. Restarting (the button, or just closing and starting the app) runs
   `start-windows.bat`, which hands over to the updater before the app starts.
   It waits for the old app to quit, moves the old files to
   `%USERPROFILE%\.multicam\update\backup`, puts the new ones in, starts the new
   version and waits for it to answer. If it doesn't within about two and a
   half minutes, the old files go back and the old version starts.

Your settings, LUTs and the Sony helper live in `%USERPROFILE%\.multicam` and
are never touched. To go back by hand:

    %USERPROFILE%\.multicam\venv\Scripts\python.exe -I %USERPROFILE%\.multicam\update\apply_update.py rollback "<app folder>" %USERPROFILE%\.multicam\update\backup

Only a copy unpacked from a release zip updates itself, never a git checkout.
Versions before 0.8 have no updater: install 0.8 once by unzipping it.

## Relay boxes

When a relay box runs another version than the monitor, its camera shows the
box version in amber with an **Update box to vX** button. That sends the
monitor's own copy of the app to the box (only accepted from the local
network), which checks it, swaps it in (keeping the old files in
`~/.cache/multicam-update/backup`) and restarts its service. If the new
version fails to start three times in a row, the box puts the old one back by
itself. Boxes before v0.8 need one update by hand (see relay-box.md).

## Making a release

    python scripts/make-release.py

builds `dist/multicam-viewer-vX.Y.Z.zip` from the last commit plus its
`.sha256`, and refuses if a Sony SDK file or a binary would be in it. Create a
GitHub release tagged `vX.Y.Z` and attach both files.
