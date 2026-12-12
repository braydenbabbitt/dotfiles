#!/bin/bash
#
# Shared helpers for the Sunshine prep scripts. Source, don't execute.

export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export HYPRLAND_INSTANCE_SIGNATURE="${HYPRLAND_INSTANCE_SIGNATURE:-$(ls -t "$XDG_RUNTIME_DIR/hypr/" | head -1)}"
HYPRCTL="/usr/bin/hyprctl"

STREAM_STATE_DIR="$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE"
SINGLE_MONITOR_STATE="$STREAM_STATE_DIR/single-monitor.state"
# Present only while a stream session is the reason monitors are collapsed.
STREAM_COLLAPSED_MARKER="$STREAM_STATE_DIR/sunshine-collapsed"
STREAM_SNAPSHOT="$STREAM_STATE_DIR/sunshine-monitor.snapshot"

enabled_monitor_count() {
	$HYPRCTL monitors -j | jq 'length'
}

# Prints the enabled monitor's name; fails if zero or several are enabled.
single_enabled_monitor() {
	$HYPRCTL monitors -j | jq -re 'if length == 1 then .[0].name else empty end'
}

# Usage: apply_stream_mode <mode> <scale>
# Snapshots the single enabled monitor, then switches it to the stream mode,
# keeping its position. Restore with restore_stream_snapshot.
apply_stream_mode() {
	local mode="$1" scale="$2" mon
	mon="$(single_enabled_monitor)" || return 1
	$HYPRCTL monitors -j | jq -r --arg m "$mon" \
		'.[] | select(.name == $m) | "\(.name) \(.width)x\(.height)@\(.refreshRate) \(.x)x\(.y) \(.scale)"' \
		>"$STREAM_SNAPSHOT"
	local position
	read -r _ _ position _ <"$STREAM_SNAPSHOT"
	$HYPRCTL eval "hl.monitor({ output = \"$mon\", mode = \"$mode\", position = \"$position\", scale = $scale })"
}

restore_stream_snapshot() {
	[ -f "$STREAM_SNAPSHOT" ] || return 0
	local mon mode position scale
	read -r mon mode position scale <"$STREAM_SNAPSHOT"
	rm -f "$STREAM_SNAPSHOT"
	$HYPRCTL eval "hl.monitor({ output = \"$mon\", mode = \"$mode\", position = \"$position\", scale = $scale, disabled = false })"
}
