#!/bin/bash
#
# Sunshine prep "undo": re-enable all monitors, but only if single-monitor.sh
# collapsed them for this stream. A layout the user had before connecting is
# left untouched.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/stream-monitor-lib.sh"

[ -f "$STREAM_COLLAPSED_MARKER" ] || exit 0
rm -f "$STREAM_COLLAPSED_MARKER"

ACTIVE_LETTER=""
[ -f "$SINGLE_MONITOR_STATE" ] && ACTIVE_LETTER="$(head -n1 "$SINGLE_MONITOR_STATE")"
[ "$ACTIVE_LETTER" = "C" ] && "$SCRIPT_DIR/single-monitor-toggle.sh" C

exit 0
