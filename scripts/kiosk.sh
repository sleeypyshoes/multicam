#!/usr/bin/env bash
# Open the viewer on the Pi's own screen. Waits for the backend first.
#   kiosk.sh                 full screen, without a way out (the usual kiosk)
#   kiosk.sh --fullscreen    full screen, and F11, Esc or the button make it a window
#   kiosk.sh --window        a normal window, which remembers its size and place. F11 makes it full screen
MODE=kiosk
for arg in "$@"; do
  case "$arg" in
    --window) MODE=window ;;
    --fullscreen) MODE=fullscreen ;;
    *) echo "usage: kiosk.sh [--fullscreen | --window]" >&2; exit 2 ;;
  esac
done
URL="${MULTICAM_URL:-http://127.0.0.1:8080/}"
for _ in $(seq 1 60); do curl -fs "$URL" >/dev/null && break; sleep 1; done
BROWSER="$(command -v chromium-browser || command -v chromium)"
COMMON=(--noerrdialogs --disable-infobars --disable-session-crashed-bubble --overscroll-history-navigation=0
  --disable-pinch --check-for-update-interval=31536000 --enable-features=OverlayScrollbar)
if [ "$MODE" != kiosk ]; then
  # A profile of its own, so it doesn't join a kiosk that is already open. One window: an open one makes way, as a browser
  # that has one ignores how the next is asked for
  PROFILE="$HOME/.config/multicam/window"
  OPEN="$(readlink "$PROFILE/SingletonLock" 2>/dev/null | sed 's/.*-//')"
  if [ -n "$OPEN" ] && tr '\0' ' ' < "/proc/$OPEN/cmdline" 2>/dev/null | grep -qF -- "--user-data-dir=$PROFILE"; then
    kill "$OPEN"
    for _ in $(seq 1 40); do kill -0 "$OPEN" 2>/dev/null || break; sleep 0.2; done
  fi
  FULL=(); [ "$MODE" = fullscreen ] && FULL=(--start-fullscreen)
  exec "$BROWSER" --user-data-dir="$PROFILE" --no-first-run "${FULL[@]}" "${COMMON[@]}" --app="$URL"
fi
command -v unclutter >/dev/null && unclutter -idle 1 &
exec "$BROWSER" --kiosk "${COMMON[@]}" --app="$URL?kiosk"
