#!/bin/bash
#
# Sunshine prep "do": switch the single enabled monitor to 1920x1080@144 at 1x.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/stream-monitor-lib.sh"

apply_stream_mode "1920x1080@144" 1
