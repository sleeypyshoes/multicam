# Builds the Sony camera helper on Windows.
#
#   powershell -ExecutionPolicy Bypass -File scripts\build-bridge-windows.ps1 -SdkZip "C:\path\CrSDK_v2.02.00_..._Win64.zip"
#
# Needs Visual Studio Build Tools 2022 with "Desktop development with C++".
# Everything goes in %USERPROFILE%\.multicam, so Sony's files (which may not be
# shared) stay out of the source folder.
param([Parameter(Mandatory = $true)][string]$SdkZip)
$ErrorActionPreference = "Stop"

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = if (Test-Path $vswhere) { & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath }
if (-not $vs) { throw "Microsoft C++ build tools not found. Install Visual Studio Build Tools 2022 with 'Desktop development with C++'." }
$cmake = "$vs\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
if (-not (Test-Path $cmake)) { $cmake = (Get-Command cmake).Source }

$work = "$env:USERPROFILE\.multicam"
$sdk = "$work\sony-sdk"
$build = "$work\build"
New-Item -ItemType Directory -Force $sdk | Out-Null

# Sony's download is a zip of zips: the library is in RemoteCli.zip.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $SdkZip).ProviderPath)
try {
    $entry = $zip.Entries | Where-Object { $_.Name -eq "RemoteCli.zip" } | Select-Object -First 1
    if (-not $entry) { throw "That doesn't look like Sony's SDK download: RemoteCli.zip is missing." }
    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$work\RemoteCli.zip", $true)
} finally { $zip.Dispose() }
Expand-Archive -LiteralPath "$work\RemoteCli.zip" -DestinationPath $sdk -Force
Remove-Item -LiteralPath "$work\RemoteCli.zip"
if (-not (Test-Path "$sdk\external\crsdk\Cr_Core.lib")) { throw "This is not the Windows SDK. Download the Windows package from Sony." }

& $cmake -S "$PSScriptRoot\..\bridge" -B $build -A x64 "-DCRSDK_DIR=$($sdk -replace '\\','/')"
if ($LASTEXITCODE) { throw "CMake setup failed" }
& $cmake --build $build --config Release --parallel
if ($LASTEXITCODE) { throw "Build failed" }

New-Item -ItemType Directory -Force "$work\bridge" | Out-Null
Copy-Item "$build\Release\*" "$work\bridge" -Recurse -Force
Write-Host "Done: $work\bridge\multicam-crsdk-bridge.exe"
