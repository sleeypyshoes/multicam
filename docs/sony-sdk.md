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

**Status (SDK v2.02.00):** builds and runs on Windows 11, but has not been tested
with a real camera yet. Not yet built on Linux or a Pi. The Python side is tested against
a fake helper (`tools/fake_crsdk_bridge.py`) that speaks the same protocol.

## Camera setup (A7 IV)

1. *Menu › Network › Wi-Fi › Access Point Set.*: join the same Wi-Fi as the Pi.
2. *Menu › Network › Remote Shoot › PC Remote*: **On**, connection method
   **Access Point** (Wi-Fi), and turn **PC Remote Cnct Method** to
   *User Authentication* if you want SSH login (newer firmware may require it).
3. Note the camera's IP (shown in *Network › Wi-Fi › IP address*, or set a fixed
   one in your router).
4. In the app: **Cameras › Add**, type *Sony (Camera Remote SDK)*, enter the IP
   and, if set, the user/password. The camera may ask you to confirm the
   connection the first time.

Values (ISO, shutter, ...) are converted from the SDK's raw codes in
`multicam/cameras/sony_crsdk.py`.
