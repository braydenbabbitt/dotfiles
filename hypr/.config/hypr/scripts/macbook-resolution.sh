#!/bin/bash
#
# Sunshine prep "do": switch the single enabled monitor to MacBook Pro native
# resolution (3024x1964, 2x scale → 1512x982 logical) so the stream maps 1:1 to
# the MacBook panel with no black bars.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/stream-monitor-lib.sh"

apply_stream_mode "3024x1964@60" 2
