# Updates

## The installed Windows app (v0.9 and later)

The app installed with **MulticamViewer-Setup-X.exe** (per user, in
`%LOCALAPPDATA%\Programs\Multicam Viewer`) checks this project's GitHub Releases at
start and every four hours (`update_repo` in `%USERPROFILE%\.multicam\config.json`).

1. A newer release shows **Update available: vX** in the top bar.
2. Pressing it downloads that release's `MulticamViewer-Setup-X.exe` to
   `%USERPROFILE%\.multicam\update` and checks it against its `.sha256` (an installer
   without one, or that doesn't match, is never run). The button becomes **Restart to update**.
3. Restarting checks the file again, starts the installer with
   `/VERYSILENT /SUPPRESSMSGBOXES /CLOSEAPPLICATIONS` and closes the app. The
   installer waits for the app to quit, replaces the program files and opens the new
   version, which says **Updated to vX**. Its log is `%USERPROFILE%\.multicam\update\setup.log`.

If a camera is recording, the app asks first: the cameras keep recording, but the
picture goes away for a moment.

### Moving from the batch-file version (0.8.x)

0.8 can only update itself with a zip, so it goes in two steps, both from the top bar:

1. **Update available: v0.9.x**, then **Restart to update**: the folder copy becomes 0.9.
2. **Install as a Windows app**, then **Restart to install the Windows app**: this runs
   the installer for the same version, puts Multicam on the Start menu and desktop and
   opens the installed app, which tells you the old folder can be deleted. Your cameras
   and settings come along, because they were never in that folder.

After that, `start-windows.bat` in the old folder opens the installed app. Installing
0.9 by hand with the Setup exe works just as well.

## The Windows app from a zip (v0.8)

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

builds `dist/multicam-viewer-vX.Y.Z.zip` from the last commit and `dist/install-linux.py`, each with its
`.sha256`, and refuses if a Sony SDK file or a binary would be in it. The Python packages a Linux install gets are listed in `requirements-pi.lock`
(`python scripts/lock-pi.py` makes it). A published release is never replaced: the workflow stops if the tag already has one,
because the PiPrompter's signed `pi-release.json` names the zip's exact SHA-256. The Windows
app, its portable zip and installer come from `python scripts/build-windows.py` (needs
PyInstaller and Inno Setup 6). Normally neither is run by hand: bump the version in
`multicam/__init__.py` and `pyproject.toml`, commit, and push a tag `vX.Y.Z`. The
Release workflow runs the tests, builds everything on Windows, self-tests the exe and
publishes the release with all files and their `.sha256`.
