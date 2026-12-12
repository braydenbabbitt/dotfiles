#!/bin/bash
#
# Sunshine prep "undo": restore the streamed monitor's pre-connect mode,
# position and scale.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/stream-monitor-lib.sh"

restore_stream_snapshot
