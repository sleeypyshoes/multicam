#!/bin/sh
# Build the Sony helper on Linux and put it where multicam looks for it, ~/.multicam/bridge.
#   scripts/build-helper.sh <the unpacked Sony SDK> <its version, such as 2.02.00>
# The folder is the one with "app" and "external" in it. Sony's files stay on this computer: see docs/sony-sdk.md.
# An update of multicam never touches the helper. helper-info.json beside it says what it was built from.
set -eu
[ $# = 2 ] || { sed -n '2,3p' "$0" | cut -c3-; exit 2; }
SDK=$(cd "$1" && pwd); SDK_VERSION=$2
APP=$(cd "$(dirname "$0")/.." && pwd); SRC="$APP/bridge/crsdk_bridge.cpp"; DEST="$HOME/.multicam/bridge"
case $SDK_VERSION in *[!0-9.]*|"") echo "The SDK's version is numbers and dots, such as 2.02.00" >&2; exit 2;; esac
[ -d "$SDK/external/crsdk" ] || { echo "There is no external/crsdk in $SDK" >&2; exit 1; }
STATE=$(curl -s -m5 http://127.0.0.1:8080/api/state || true)
case $STATE in *'"recording": true'*|*'"recording":true'*) echo "A camera is recording. Not building." >&2; exit 1;; esac

mkdir -p "$HOME/.multicam"
NEW=$(mktemp -d "$HOME/.multicam/bridge-new.XXXXXX"); trap 'rm -rf "$NEW"' EXIT
chmod 755 "$NEW"
nice -n 19 "${CXX:-g++}" -std=c++17 -fsigned-char -O2 -I"$SDK/app" "$SRC" -o "$NEW/multicam-crsdk-bridge" \
  -L"$SDK/external/crsdk" -Wl,-rpath,'$ORIGIN' -Wl,-rpath-link,"$SDK/external/crsdk" -lCr_Core -lpthread -ldl
cp -r "$SDK/external/crsdk/." "$NEW/"
if ldd "$NEW/multicam-crsdk-bridge" | grep "not found"; then echo "Libraries are missing. Not installed." >&2; exit 1; fi
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$APP/multicam/__init__.py")
SUM=$(tr -d '\r' < "$SRC" | sha256sum | cut -d' ' -f1)
printf '{"sdk": "%s", "built_from": "%s", "built_at": "%s", "source_sha256": "%s"}\n' \
  "$SDK_VERSION" "$VERSION" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$SUM" > "$NEW/helper-info.json"

[ -e "$DEST" ] && mv "$DEST" "$DEST-before-$(date +%Y%m%d-%H%M%S)"
mv "$NEW" "$DEST"
echo "Installed in $DEST. Multicam uses it the next time it connects."
