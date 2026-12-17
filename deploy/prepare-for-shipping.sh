#!/usr/bin/env bash
# Get a finished SportsBug ready to hand to its new owner.
#
#   sudo bash deploy/prepare-for-shipping.sh             wipe, then power off
#   sudo bash deploy/prepare-for-shipping.sh --keep-ssh  same, but leave SSH on
#
# Run it LAST, over SSH or with a keyboard attached. It:
#
#   1. makes sure the software is the latest release and the service is set up,
#   2. resets every setting to factory defaults (so the owner gets the
#      first-time setup screens),
#   3. forgets EVERY saved Wi-Fi network -- yours included, so your password
#      doesn't ship in the box,
#   4. clears logs and shell history (which can hold Wi-Fi passwords typed
#      into nmcli),
#   5. turns SSH off unless --keep-ssh (a login nobody in the house knows
#      about shouldn't be listening on their network),
#   6. powers off.
#
# Your SSH session drops at step 3, because the network it's using is being
# forgotten. That's expected: the rest runs on its own, and the Pi powers off
# when done. Unplug it once the green light stops blinking.
#
# Next power-up, the panel shows NO WIFI and raises the SPORTSBUG setup
# hotspot: exactly what the new owner should see.
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG=/var/log/sportsbug-ship.log
KEEP_SSH=0
for a in "$@"; do
  case "$a" in
    --keep-ssh) KEEP_SSH=1 ;;
    --yes) ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo bash deploy/prepare-for-shipping.sh" >&2; exit 1; }

if [[ "${SPORTSBUG_SHIP_DETACHED:-}" != "1" ]]; then
  echo "This wipes ALL settings and saved Wi-Fi networks, then powers off."
  (( KEEP_SSH )) || echo "SSH will be turned off (use --keep-ssh to leave it on)."
  if [[ " $* " != *" --yes "* ]]; then
    read -r -p "Type SHIP to continue: " answer
    [[ "$answer" == "SHIP" ]] || { echo "Cancelled."; exit 1; }
  fi

  # Pre-flight while there's still a network: the newest release, and the
  # system settings that come with it.
  echo "== Checking the software is current"
  BRANCH="$(git -c safe.directory="$REPO_DIR" -C "$REPO_DIR" rev-parse --abbrev-ref HEAD)"
  if git -c safe.directory="$REPO_DIR" -C "$REPO_DIR" fetch --quiet origin "$BRANCH" 2>/dev/null; then
    BEHIND="$(git -c safe.directory="$REPO_DIR" -C "$REPO_DIR" rev-list --count "HEAD..FETCH_HEAD")"
    if [[ "$BEHIND" != "0" ]]; then
      echo "!! This unit is $BEHIND commit(s) behind origin/$BRANCH."
      echo "!! Update it first (git pull, or the Update button), then run this again."
      exit 1
    fi
    echo "   up to date ($BRANCH)"
  else
    echo "   couldn't reach GitHub to compare -- carrying on"
  fi
  # The fetch ran as root; hand .git back to the checkout's owner.
  OWNER="$(stat -c '%u:%g' "$REPO_DIR")"
  [[ "$OWNER" == "0:0" ]] || chown -R "$OWNER" "$REPO_DIR/.git"
  bash "$REPO_DIR/deploy/system-setup.sh"

  echo "== Continuing in the background (log: $LOG)"
  echo "   Your connection will drop. The Pi powers off by itself when done."
  : > "$LOG"
  # A system service of its own, NOT a background job of this shell. The
  # detached run ends the builder's login sessions (below), and a
  # `setsid nohup` child -- root or not -- still belongs to this SSH login's
  # session, so ending the session killed the script with it: right after it
  # stopped the panel, before it had wiped anything. The panel went dark,
  # which looked like a power-off, and the unit came back on the builder's
  # Wi-Fi with every setting intact.
  systemd-run --quiet --collect --unit="sportsbug-ship-$(date +%s)" \
    --setenv=SPORTSBUG_SHIP_DETACHED=1 --setenv=SUDO_USER="${SUDO_USER:-}" \
    -p StandardInput=null -p StandardOutput="append:$LOG" -p StandardError="append:$LOG" \
    /bin/bash "$REPO_DIR/deploy/prepare-for-shipping.sh" "$@"
  sleep 1
  exit 0
fi

echo "ship prep -- $(date)"
sleep 2  # let the SSH session print and close cleanly

echo "== Stopping the panel"
systemctl stop sportsbug || true

# End the builder's login sessions now: a shell still open at power-off
# writes its history back out AFTER it was cleared below.
if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]]; then
  loginctl terminate-user "$SUDO_USER" >/dev/null 2>&1 || true
  sleep 2
fi

echo "== Resetting settings"
rm -f "$REPO_DIR"/config.json "$REPO_DIR"/config.v2.json "$REPO_DIR"/config.v2.json.bak \
      "$REPO_DIR"/.config-*.tmp "$REPO_DIR"/.update-state.json "$REPO_DIR"/.update-state.json.tmp

echo "== Forgetting Wi-Fi networks"
while IFS=: read -r name type; do
  [[ "$type" == "802-11-wireless" ]] || continue
  echo "   forgetting: $name"
  nmcli connection delete id "$name" >/dev/null 2>&1 || true
done < <(nmcli -t -f NAME,TYPE connection show 2>/dev/null)
# Raspberry Pi Imager doesn't only make NetworkManager profiles. Depending on
# the OS release it also writes the network and password into netplan YAML
# (which regenerates the profile at every boot) and into cloud-init's
# network-config on the boot partition. Any of them left behind ships your
# password AND brings your network back as "saved" on the customer's unit.
rm -f /etc/NetworkManager/system-connections/*.nmconnection 2>/dev/null || true
for f in /etc/netplan/*.yaml; do
  [[ -f "$f" ]] || continue
  if grep -qE '^\s*(wifis|access-points):' "$f"; then
    echo "   removing $f"
    rm -f "$f"
  fi
done
for f in /boot/firmware/network-config /boot/network-config; do
  if [[ -f "$f" ]] && grep -qE 'wifis|access-points|password' "$f"; then
    echo "   removing $f"
    rm -f "$f"
  fi
done
rm -f /boot/firmware/wpa_supplicant.conf /boot/wpa_supplicant.conf 2>/dev/null || true
rm -f /etc/wpa_supplicant/wpa_supplicant.conf 2>/dev/null || true
command -v netplan >/dev/null 2>&1 && netplan generate >/dev/null 2>&1 || true
nmcli connection reload >/dev/null 2>&1 || true
LEFT="$(nmcli -t -f NAME,TYPE connection show 2>/dev/null | grep ':802-11-wireless$' || true)"
if [[ -n "$LEFT" ]]; then
  echo "!! STILL SAVED after the wipe -- NOT powering off. Fix by hand:"
  echo "$LEFT"
  systemctl start sportsbug || true
  exit 1
fi
LEAK="$(grep -rlsE 'psk|password' /etc/netplan /etc/NetworkManager/system-connections 2>/dev/null || true)"
if [[ -n "$LEAK" ]]; then
  echo "!! files that still look like they hold a Wi-Fi password -- NOT powering off:"
  echo "$LEAK"
  systemctl start sportsbug || true
  exit 1
fi

echo "== Clearing logs and history"
journalctl --rotate >/dev/null 2>&1 || true
journalctl --vacuum-time=1s >/dev/null 2>&1 || true
for h in /root/.bash_history /home/*/.bash_history /root/.python_history /home/*/.python_history; do
  [[ -f "$h" ]] && : > "$h"
done
rm -f /var/log/sportsbug-install.log

if (( KEEP_SSH == 0 )); then
  echo "== Turning SSH off"
  systemctl disable ssh >/dev/null 2>&1 || true
  systemctl disable sshd >/dev/null 2>&1 || true
fi

echo "== Done -- powering off"
sync
systemctl enable sportsbug >/dev/null 2>&1 || true
poweroff
