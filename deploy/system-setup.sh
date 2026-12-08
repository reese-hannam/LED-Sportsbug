#!/usr/bin/env bash
# System-level setup the app needs, safe to run any number of times.
#
#   sudo bash deploy/system-setup.sh
#
# Run by deploy/install-pi.sh on a fresh Pi, and by deploy/post-update.sh after
# every software update -- so a change here reaches devices already in
# people's homes through the normal Update button.
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

changed=0
put() {  # put SRC DEST -- copy only when different, and remember if anything moved
  local src="$1" dest="$2"
  mkdir -p "$(dirname "$dest")"
  if ! cmp -s "$src" "$dest" 2>/dev/null; then
    install -m 644 "$src" "$dest"
    echo "   updated $dest"
    changed=1
  fi
}

# The boot service, pointed at wherever this checkout lives.
UNIT_TMP="$(mktemp)"
sed "s#^WorkingDirectory=.*#WorkingDirectory=$REPO_DIR#; \
     s#^ExecStart=.*#ExecStart=$REPO_DIR/.venv/bin/python -m app.boot#" \
  "$REPO_DIR/deploy/sportsbug.service" > "$UNIT_TMP"
put "$UNIT_TMP" /etc/systemd/system/sportsbug.service
rm -f "$UNIT_TMP"

put "$REPO_DIR/deploy/system/captive-portal.conf" \
    /etc/NetworkManager/dnsmasq-shared.d/sportsbug-captive.conf
put "$REPO_DIR/deploy/system/journald.conf" /etc/systemd/journald.conf.d/sportsbug.conf
put "$REPO_DIR/deploy/system/watchdog.conf" /etc/systemd/system.conf.d/sportsbug-watchdog.conf

if (( changed )); then
  systemctl daemon-reload
  # journald and the watchdog setting are re-read without a reboot.
  systemctl restart systemd-journald 2>/dev/null || true
  systemctl daemon-reexec 2>/dev/null || true
fi
# Team logos for a sport added after this unit was built (NBA came later than
# the rest). Only when that sport has none at all, so an update doesn't
# re-download artwork that's already there. A failure just leaves team colours.
if [[ ! -d "$REPO_DIR/assets/logos/nba/16" ]]; then
  "$REPO_DIR/.venv/bin/python" "$REPO_DIR/tools/fetch_logos.py" --sport nba >/dev/null 2>&1 \
    && echo "   downloaded NBA logos" || echo "   NBA logo download failed, team colours used"
fi

systemctl enable sportsbug >/dev/null 2>&1 || true
echo "   system setup ok"
