# Sony Camera Remote SDK (for the A7 IV and newer)

The A7 IV doesn't support the older Wi-Fi API, so the app uses Sony's
**Camera Remote SDK**. Sony's licence doesn't let us include it, so you need to
sign up (free) and download it from Sony:
https://support.d-imaging.sony.co.jp/app/sdk/en/index.html

## Windows

1. Download the **Windows** package. Leave it zipped.
2. Install [Visual Studio Build Tools 2022](https://visualstudio.microsoft.com/downloads/)
   with **Desktop development with C++**.
3. In the project folder, run this with the path to your download:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\build-bridge-windows.ps1 -SdkZip "C:\path\to\CrSDK_..._Win64.zip"
   ```
   It builds into `%USERPROFILE%\.multicam\bridge`, where the app finds it.
   Sony's files stay out of the project folder.

## Raspberry Pi / Linux

1. Download the **Linux 64bit (ARMv8)** package for a Pi, or x86 for a PC.
2. Unzip it, then unzip the **RemoteCli.zip** inside it into `bridge/sdk/`, so you have
   `bridge/sdk/app/CRSDK/CameraRemote_SDK.h` and `bridge/sdk/external/crsdk/libCr_Core.so`.
   (`bridge/sdk/` is git-ignored so it won't be committed by accident.)
3. Build the helper:
   ```bash
   cd bridge
   cmake -S . -B build
   cmake --build build -j4
   ```
   This makes `bridge/build/multicam-crsdk-bridge`, which the app finds
   automatically.

   Without cmake (it is one source file; 12 s on a Pi 4), into the folder the app looks in first:
   ```bash
   mkdir -p ~/.multicam/bridge
   g++ -std=c++17 -fsigned-char -O2 -Isdk/app crsdk_bridge.cpp -o ~/.multicam/bridge/multicam-crsdk-bridge \
     -Lsdk/external/crsdk -Wl,-rpath,'$ORIGIN' -Wl,-rpath-link,sdk/external/crsdk -lCr_Core -lpthread -ldl
   cp -r sdk/external/crsdk/. ~/.multicam/bridge/
   ```
   A running app picks it up at its next try; it doesn't need a restart.

**Status (SDK v2.02.00):** works on Windows 11 with a real A7 IV over Wi-Fi (December 2026):
1024 x 576 live view at just under 30 fps, 70 or so settings, touch to focus and tracking, battery and card
time, and starting and stopping a recording. On a Raspberry Pi 4 it builds, connects and shows the A7 IV's live view
(recording and touch to focus not tried there yet). The Python side is
also tested against a fake helper (`tools/fake_crsdk_bridge.py`) that speaks the same protocol.

## Camera setup (A7 IV)

1. *Menu › Network › Wi-Fi › Access Point Set.*: join the same Wi-Fi as the Pi.
2. *Menu › Network › Remote Shoot › PC Remote*: **On**, connection method
   **Access Point** (Wi-Fi). FTP isn't needed and can stay off.
3. Note the camera's IP (shown in *Network › Wi-Fi › IP address*, or set a fixed
   one in your router).
4. In the app: **Cameras › Add**, type *Sony (Camera Remote SDK)*, enter the IP
   and the camera's user name and password. They're on the camera under *Menu › Network ›
   Network Option › Access Authen. Settings › Access Authen. Info* (not needed if
   Access Authentication is off).

If the aperture can be read but not changed, turn the lens's aperture ring to **A**.

**"The camera didn't accept the connection (0x8202)":** the camera takes one connection at a time. If another
machine, such as the Pi, has it, turn the camera off in Multicam there first. Otherwise PC Remote is off or the
camera's IP address has changed. It isn't the user name or password: those have messages of their own.

## Touch to focus

Tap the picture, in the grid, or the one in its settings (⋯).
What a tap does is the camera's own setting, *When you tap*, in the focus button's panel and the Focus tab:

- **Touch tracking**: follows what you tap until you press *Cancel touch focus*.
- **Move focus spot** ("Off" on the camera): moves the focus area to where you tap (switching to Spot M first if needed). *Back to ...* undoes it.

Neither works in manual focus. The frames on the picture are the camera's own (*Monitoring tools › Focus boxes*);
green is in focus.

## Settings

The app shows every setting in `multicam/cameras/sony_settings.py` that the camera reports, and greys out what it
won't change at the moment. To see everything a camera has, send the helper `{"cmd":"dump","req":1}` once connected.

Values (ISO, shutter, ...) are converted from the SDK's raw codes in
`multicam/cameras/sony_crsdk.py`.

## Picture profile, gamma and log

Multicam says when a camera is in log, on its picture and in the Image tab, and puts a viewing LUT on the preview
(never on the recording). Every camera's state has `colour`: `{log, sure, profile, gamma, mode, look, lut, text}`, or
null when the camera doesn't say. `sure` is false when only the profile's number is known: then it goes by what that
profile holds from the factory.

What is inside the profile (gamma, colour mode, black level, black gamma, knee, saturation, colour phase and depth, and
detail) needs a helper built from v0.43 or later to be changed: build it again after
updating. With an older helper Multicam still reads them, from `dump`, every few seconds. On a real A7 IV
(29 December 2026) switching the picture profile works, and the older helper reads its gamma and colour mode. Changing
what is inside a profile hasn't been tried on a real one yet.

## The focus wheel

In manual focus the wheel moves the lens to a position. It shows metres when the camera gives the lens's
distance table (movie mode, compatible lens), else percent. That needs a helper built from v0.14 or later:
build it again after updating. With an older helper the wheel works, in percent.
