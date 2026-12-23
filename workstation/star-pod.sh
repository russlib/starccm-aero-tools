#!/usr/bin/env bash
# STAR-CCM+ Power-on-Demand wrapper for one Linux or WSL2 computer
# Usage: ./star-pod.sh [starccm+ args...]   e.g.  ./star-pod.sh -batch sweep.java -np 8 case.sim
#
# Bakes in two non-obvious requirements found the hard way:
#   -fabric tcp                      : WSL2 OpenMPI shared-memory (CMA) transport hangs (100% CPU spin);
#                                      TCP loopback fabric is the fix. WITHOUT THIS, ANY -np run hangs forever.
#   -licpath 1999@flex.cd-adapco.com : Siemens public PoD license server (ports 1999+2099). -podkey needs it;
#                                      without -licpath it errors "Unable to find license server" (FLEXnet -1,359).
set -euo pipefail
STAR="${STARCCM_BIN:-$HOME/Siemens/21.04.007/STAR-CCM+21.04.007/star/bin/starccm+}"
KEYFILE="${STARCCM_POD_KEYFILE:-$HOME/.config/starccm/pod.key}"
LICPATH="${STARCCM_POD_LICPATH:-1999@flex.cd-adapco.com}"
FABRIC="${STARCCM_FABRIC:-tcp}"
if [[ ! -s "$KEYFILE" ]]; then
  echo "ERROR: PoD key file empty: $KEYFILE" >&2
  echo "  First run: mkdir -p \"$(dirname "$KEYFILE")\" && touch \"$KEYFILE\" && chmod 600 \"$KEYFILE\"" >&2
  echo "  Then open it in a text editor, paste the key and save." >&2
  exit 3
fi
chmod 600 "$KEYFILE"   # nobody else on this computer should read the key
PODKEY="$(tr -d '[:space:]' < "$KEYFILE")"
exec "$STAR" -fabric "$FABRIC" -power -podkey "$PODKEY" -licpath "$LICPATH" "$@"
