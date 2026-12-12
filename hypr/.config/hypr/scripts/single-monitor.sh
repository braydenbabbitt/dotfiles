#!/bin/bash
#
# Sunshine prep "do": collapse onto the center monitor unless only one monitor
# is already enabled, in which case the layout is left alone. Pairs with
# single-monitor-undo.sh, which only restores what this script collapsed.
#
# single-monitor-toggle.sh is a *toggle*, so it is never invoked when already
# collapsed onto center; calling it then would toggle back OFF.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/stream-monitor-lib.sh"

[ "$(enabled_monitor_count)" -le 1 ] && exit 0

ACTIVE_LETTER=""
[ -f "$SINGLE_MONITOR_STATE" ] && ACTIVE_LETTER="$(head -n1 "$SINGLE_MONITOR_STATE")"
[ "$ACTIVE_LETTER" = "C" ] && exit 0

"$SCRIPT_DIR/single-monitor-toggle.sh" C && touch "$STREAM_COLLAPSED_MARKER"
