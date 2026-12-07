#!/usr/bin/env bash
# Run by app/updater.py, as root, after a new version has been checked out and
# before the app restarts into it. A failure here undoes the update.
#
# Keep it idempotent and quick: it runs on every update, on a Pi 3, while the
# owner watches a progress spinner.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
bash deploy/system-setup.sh
