#!/usr/bin/env bash
# Copy the map's code to the board. Usage: ./deploy.sh [path-to-CIRCUITPY]
set -euo pipefail
dest="${1:-$(findmnt -rn -S LABEL=CIRCUITPY -o TARGET | head -1)}"
[ -d "$dest" ] || { echo "CIRCUITPY drive not found; pass its mount path" >&2; exit 1; }
src="$(dirname "$0")/src"
cp "$src/stations.json" "$src/safemode.py" "$dest/"
cp "$src/code.py" "$dest/"   # last, so auto-reload restarts with everything in place
[ -f "$dest/settings.toml" ] || echo "Note: no settings.toml on the board yet; see src/settings_example.toml"
sync
echo "Deployed to $dest"
