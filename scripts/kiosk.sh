#!/usr/bin/env bash
# Open the viewer full screen. Waits for the backend first.
URL="${MULTICAM_URL:-http://127.0.0.1:8080/}"
for _ in $(seq 1 60); do curl -fs "$URL" >/dev/null && break; sleep 1; done
command -v unclutter >/dev/null && unclutter -idle 1 &
BROWSER="$(command -v chromium-browser || command -v chromium)"
exec "$BROWSER" --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
  --overscroll-history-navigation=0 --disable-pinch --check-for-update-interval=31536000 \
  --enable-features=OverlayScrollbar --app="$URL"
