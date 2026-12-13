#!/usr/bin/env bash
# Waybar custom module: surface Claude Code and Antigravity usage quotas (% used).
#
# - Claude Code: calls Anthropic's oauth/usage endpoint directly using the OAuth
#   token in ~/.claude/.credentials.json (refreshing in-place when expired).
# - Antigravity: calls `agy usage --json` and normalizes remaining_fraction to
#   % used so both providers share the same 0..100% scale.
#
# Interactions (configured in waybar config.jsonc):
# - Left-click  (toggle-provider): switch bar between Claude and Antigravity.
# - Right-click (cycle-bucket):    cycle the bucket shown for the active provider.
# The tooltip displays both providers and marks the currently active bucket.
#
# Rate limiting & multi-monitor safety. Waybar instantiates this module once
# per output (3 monitors = 3 simultaneous calls per tick). Both providers share a
# cache + flock + failure-backoff pattern so only one instance fetches on cache
# miss, and stale cached data is served instead of hiding the widget on failure.

set -u

CREDS="$HOME/.claude/.credentials.json"
USAGE_URL="https://api.anthropic.com/api/oauth/usage"
TOKEN_URL="https://platform.claude.com/v1/oauth/token"
CLIENT_ID="9d1c250a-e61b-44d9-88ed-5944d1962f5e"
BETA_HEADER="anthropic-beta: oauth-2025-04-20"

CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}"
PROVIDER_STATE_FILE="$CACHE_DIR/waybar-usage-provider"

CLAUDE_STATE_FILE="$CACHE_DIR/waybar-claude-usage-tracker"
CLAUDE_CACHE_FILE="$CACHE_DIR/waybar-claude-usage-response.json"
CLAUDE_LOCK_FILE="$CACHE_DIR/waybar-claude-usage.lock"
CLAUDE_BACKOFF_FILE="$CACHE_DIR/waybar-claude-usage.backoff"

AGY_STATE_FILE="$CACHE_DIR/waybar-antigravity-usage-tracker"
AGY_CACHE_FILE="$CACHE_DIR/waybar-antigravity-usage-response.json"
AGY_LOCK_FILE="$CACHE_DIR/waybar-antigravity-usage.lock"
AGY_BACKOFF_FILE="$CACHE_DIR/waybar-antigravity-usage.backoff"

# Serve cached responses younger than CACHE_TTL (just under waybar's 300s poll
# interval so periodic ticks refresh while collapsing simultaneous output calls).
CACHE_TTL=240
# After a failed fetch, skip retrying for BACKOFF_TTL seconds so per-monitor
# siblings do not pile onto rate-limited endpoints.
BACKOFF_TTL=60
SIGNAL=8

CLAUDE_TRACKERS=(five_hour seven_day seven_day_sonnet seven_day_omelette)
CLAUDE_JQ_VALID='type == "object" and (has("five_hour") or has("seven_day") or has("seven_day_sonnet") or has("seven_day_omelette"))'
AGY_JQ_VALID='type == "object" and .status == "SUCCESS" and (.command.data.groups | type == "array")'

empty() {
  printf '{"text":"","tooltip":"","class":"empty"}\n'
  exit 0
}

notify_waybar() {
  pkill -RTMIN+"$SIGNAL" waybar 2>/dev/null || true
}

read_state() {
  local file="$1" default="$2" val=""
  if [ -f "$file" ]; then
    val=$(tr -d '\r\n' < "$file" 2>/dev/null) || val=""
  fi
  printf '%s' "${val:-$default}"
}

write_atomic() {
  local path="$1" content="$2" mode="${3:-}" tmp
  mkdir -p "$(dirname "$path")"
  tmp=$(mktemp "$path.XXXXXX" 2>/dev/null) || return 1
  if [ -n "$mode" ]; then
    chmod "$mode" "$tmp" 2>/dev/null || { rm -f "$tmp"; return 1; }
  fi
  if printf '%s\n' "$content" > "$tmp" 2>/dev/null; then
    mv -f "$tmp" "$path" 2>/dev/null || { rm -f "$tmp"; return 1; }
  else
    rm -f "$tmp"
    return 1
  fi
}

file_age() {
  local mtime
  mtime=$(stat -c %Y "$1" 2>/dev/null) || { echo 999999; return; }
  echo $(( $(date +%s) - mtime ))
}

read_valid_json() {
  local path="$1" filter="${2:-.}" content
  [ -f "$path" ] || return 1
  content=$(cat "$path" 2>/dev/null) || return 1
  printf '%s' "$content" | jq -e "$filter" >/dev/null 2>&1 || return 1
  printf '%s' "$content"
}

# Fetch via cache + per-provider flock; falls back to stale cache on error.
with_cache_and_lock() {
  local cache_file="$1" lock_file="$2" backoff_file="$3" jq_check="$4" fetch_fn="$5"
  local cached=""

  if [ "$(file_age "$cache_file")" -lt "$CACHE_TTL" ]; then
    cached=$(read_valid_json "$cache_file" "$jq_check") && {
      printf '%s' "$cached"
      return 0
    }
  fi

  mkdir -p "$CACHE_DIR"
  (
    flock 9 2>/dev/null || true
    if [ "$(file_age "$cache_file")" -lt "$CACHE_TTL" ] \
      && read_valid_json "$cache_file" "$jq_check" >/dev/null; then
      exit 0
    fi
    if [ "$(file_age "$backoff_file")" -lt "$BACKOFF_TTL" ]; then
      exit 0
    fi

    local fresh=""
    if fresh=$("$fetch_fn") \
      && [ -n "$fresh" ] \
      && printf '%s' "$fresh" | jq -e "$jq_check" >/dev/null 2>&1; then
      write_atomic "$cache_file" "$fresh" || true
      rm -f "$backoff_file" 2>/dev/null || true
    else
      : > "$backoff_file" 2>/dev/null || true
    fi
  ) 9>"$lock_file"

  read_valid_json "$cache_file" "$jq_check"
}

find_agy() {
  if command -v agy >/dev/null 2>&1; then
    command -v agy
  elif [ -x "$HOME/.local/bin/agy" ]; then
    printf '%s\n' "$HOME/.local/bin/agy"
  else
    return 1
  fi
}

fetch_claude_raw() {
  [ -f "$CREDS" ] || return 1

  local access_token expires_at now_ms
  access_token=$(jq -r '.claudeAiOauth.accessToken // empty' "$CREDS" 2>/dev/null)
  expires_at=$(jq -r '.claudeAiOauth.expiresAt // 0' "$CREDS" 2>/dev/null)
  [ -n "$access_token" ] || return 1

  now_ms=$(( $(date +%s) * 1000 ))
  # Refresh a minute early to avoid racing expiry.
  if [ "$expires_at" -le "$(( now_ms + 60000 ))" ] 2>/dev/null; then
    local refresh_token body resp new_access new_refresh expires_in new_expires updated
    refresh_token=$(jq -r '.claudeAiOauth.refreshToken // empty' "$CREDS" 2>/dev/null)
    if [ -n "$refresh_token" ]; then
      body=$(jq -n -c \
        --arg ct refresh_token --arg cid "$CLIENT_ID" --arg rt "$refresh_token" \
        '{grant_type: $ct, client_id: $cid, refresh_token: $rt}')
      resp=$(curl -s -m 25 -X POST "$TOKEN_URL" \
        -H "Content-Type: application/json" \
        -H "$BETA_HEADER" \
        -H "User-Agent: claude-cli/1.0" \
        -d "$body" 2>/dev/null) || resp=""
      new_access=$(printf '%s' "$resp" | jq -r '.access_token // empty' 2>/dev/null)
      if [ -n "$new_access" ]; then
        new_refresh=$(printf '%s' "$resp" | jq -r '.refresh_token // empty' 2>/dev/null)
        [ -n "$new_refresh" ] || new_refresh="$refresh_token"
        expires_in=$(printf '%s' "$resp" | jq -r '.expires_in // 3600' 2>/dev/null)
        case "$expires_in" in ''|*[!0-9]*) expires_in=3600 ;; esac
        new_expires=$(( ( $(date +%s) * 1000 ) + (expires_in * 1000) ))
        updated=$(jq -c \
          --arg at "$new_access" --arg rt "$new_refresh" --argjson ea "$new_expires" \
          '.claudeAiOauth.accessToken = $at
           | .claudeAiOauth.refreshToken = $rt
           | .claudeAiOauth.expiresAt = $ea' "$CREDS" 2>/dev/null)
        if [ -n "$updated" ]; then
          write_atomic "$CREDS" "$updated" 600 || true
        fi
        access_token="$new_access"
      fi
    fi
  fi

  curl -s -m 10 -f "$USAGE_URL" \
    -H "Authorization: Bearer $access_token" \
    -H "$BETA_HEADER" 2>/dev/null
}

fetch_antigravity_raw() {
  local agy_bin
  agy_bin=$(find_agy) || return 1
  timeout 15 "$agy_bin" usage --json 2>/dev/null
}

# Emit "id|label|pct_used|reset_iso" lines for non-null Claude buckets.
parse_claude_buckets() {
  local json="$1"
  printf '%s' "$json" | jq -r '
    def label_for(k):
      if k == "five_hour" then "5-hour"
      elif k == "seven_day" then "7-day"
      elif k == "seven_day_sonnet" then "7-day Sonnet"
      elif k == "seven_day_omelette" then "7-day Opus"
      else k end;
    def clamp_pct(u):
      ([0, ([100, ((u // 0) | round)] | min)] | max);
    ["five_hour", "seven_day", "seven_day_sonnet", "seven_day_omelette"][] as $k
    | .[$k] as $b
    | select($b != null)
    | "\($k)|\(label_for($k))|\(clamp_pct($b.utilization))|\($b.resets_at // "")"
  ' 2>/dev/null
}

# Emit "id|label|pct_used|reset_iso" lines for Antigravity buckets.
parse_antigravity_buckets() {
  local json="$1"
  printf '%s' "$json" | jq -r '
    def clean_group(g):
      (g // "") | gsub("[\t\r\n|]+"; " ") | sub("(?i)\\s+models$"; "");
    def clean_bucket(b; w):
      ((b // "") | gsub("[\t\r\n|]+"; " ") | sub("(?i)\\s+(limit\\s+)?remaining$"; ""))
      | if . == "" then (w // "") else . end;
    def bucket_label(g; b; w; id):
      (clean_group(g)) as $grp
      | (clean_bucket(b; w)) as $bkt
      | if $grp == "" then (if $bkt == "" then id else $bkt end)
        elif $bkt == "" then $grp
        elif ($bkt | ascii_downcase | startswith($grp | ascii_downcase)) then $bkt
        else "\($grp) \($bkt)"
        end;
    def pct_used(rem):
      (if rem == null then 0 else rem end) as $r
      | ([0, ([100, (((1 - $r) * 100) | round)] | min)] | max);
    (.command.data.groups // [])[]
    | (.name // "") as $gname
    | (.buckets // [])[]
    | (.id // "\($gname)-\(.window // .name // "bucket")") as $id
    | ($id | gsub("[\t\r\n|]+"; "-")) as $safe_id
    | "\($safe_id)|\(bucket_label($gname; .name; .window; $safe_id))|\(pct_used(.remaining_fraction))|\(.reset_time // "")"
  ' 2>/dev/null
}

next_in_list() {
  local cur="$1"
  shift
  local items=("$@") i=0
  [ "${#items[@]}" -eq 0 ] && return 1
  for item in "${items[@]}"; do
    if [ "$item" = "$cur" ]; then
      printf '%s\n' "${items[$(( (i + 1) % ${#items[@]} ))]}"
      return 0
    fi
    i=$(( i + 1 ))
  done
  printf '%s\n' "${items[0]}"
}

current_provider() {
  case "$(read_state "$PROVIDER_STATE_FILE" "claude")" in
    claude|antigravity) read_state "$PROVIDER_STATE_FILE" "claude" ;;
    *) printf 'claude' ;;
  esac
}

cmd_toggle_provider() {
  local cur next
  cur=$(current_provider)
  if [ "$cur" = "claude" ]; then
    next="antigravity"
  else
    next="claude"
  fi
  write_atomic "$PROVIDER_STATE_FILE" "$next" || true
  notify_waybar
  exit 0
}

cmd_cycle_bucket() {
  local provider state_file cache_file jq_check parser cur next
  local -a ids=()

  provider=$(current_provider)
  if [ "$provider" = "antigravity" ]; then
    state_file="$AGY_STATE_FILE"
    cache_file="$AGY_CACHE_FILE"
    jq_check="$AGY_JQ_VALID"
    parser="parse_antigravity_buckets"
  else
    state_file="$CLAUDE_STATE_FILE"
    cache_file="$CLAUDE_CACHE_FILE"
    jq_check="$CLAUDE_JQ_VALID"
    parser="parse_claude_buckets"
  fi

  local cached=""
  if cached=$(read_valid_json "$cache_file" "$jq_check"); then
    while IFS='|' read -r id _ _ _; do
      [ -n "$id" ] && ids+=("$id")
    done < <("$parser" "$cached")
  fi

  if [ "${#ids[@]}" -eq 0 ] && [ "$provider" = "claude" ]; then
    ids=("${CLAUDE_TRACKERS[@]}")
  fi

  if [ "${#ids[@]}" -gt 0 ]; then
    cur=$(read_state "$state_file" "${ids[0]}")
    next=$(next_in_list "$cur" "${ids[@]}")
    write_atomic "$state_file" "$next" || true
  fi

  notify_waybar
  exit 0
}

case "${1:-}" in
  toggle-provider|provider) cmd_toggle_provider ;;
  cycle-bucket|cycle) cmd_cycle_bucket ;;
esac

TODAY_DATE=$(date "+%Y-%m-%d")
YESTERDAY_DATE=$(date -d "yesterday" "+%Y-%m-%d")
TOMORROW_DATE=$(date -d "tomorrow" "+%Y-%m-%d")

# Convert an ISO-8601 timestamp into a concise local reset time.
format_time() {
  local iso="$1"
  if [ -z "$iso" ] || [ "$iso" = "null" ]; then
    return 0
  fi
  local secs target_date time_str
  secs=$(date -d "$iso" "+%s" 2>/dev/null) || return 0
  target_date=$(date -d "@$secs" "+%Y-%m-%d")
  time_str=$(date -d "@$secs" "+%-I:%M %p")
  case "$target_date" in
    "$TODAY_DATE") printf '%s' "$time_str" ;;
    "$TOMORROW_DATE") printf 'Tomorrow %s' "$time_str" ;;
    "$YESTERDAY_DATE") printf 'Yesterday %s' "$time_str" ;;
    *) date -d "@$secs" "+%a %b %-d %-I:%M %p" ;;
  esac
}

claude_expected=0
if [ -f "$CREDS" ] || [ -f "$CLAUDE_CACHE_FILE" ]; then
  claude_expected=1
fi

agy_expected=0
if find_agy >/dev/null 2>&1 || [ -f "$AGY_CACHE_FILE" ]; then
  agy_expected=1
fi

claude_json=""
claude_lines=()
if [ "$claude_expected" -eq 1 ]; then
  claude_json=$(with_cache_and_lock \
    "$CLAUDE_CACHE_FILE" "$CLAUDE_LOCK_FILE" "$CLAUDE_BACKOFF_FILE" \
    "$CLAUDE_JQ_VALID" fetch_claude_raw) || claude_json=""
  if [ -n "$claude_json" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] && claude_lines+=("$line")
    done < <(parse_claude_buckets "$claude_json")
  fi
fi

agy_json=""
agy_lines=()
if [ "$agy_expected" -eq 1 ]; then
  agy_json=$(with_cache_and_lock \
    "$AGY_CACHE_FILE" "$AGY_LOCK_FILE" "$AGY_BACKOFF_FILE" \
    "$AGY_JQ_VALID" fetch_antigravity_raw) || agy_json=""
  if [ -n "$agy_json" ]; then
    while IFS= read -r line; do
      [ -n "$line" ] && agy_lines+=("$line")
    done < <(parse_antigravity_buckets "$agy_json")
  fi
fi

if [ "${#claude_lines[@]}" -eq 0 ] && [ "${#agy_lines[@]}" -eq 0 ]; then
  empty
fi

active_provider=$(current_provider)
if [ "$active_provider" = "antigravity" ] && [ "${#agy_lines[@]}" -eq 0 ]; then
  active_provider="claude"
  write_atomic "$PROVIDER_STATE_FILE" "claude" || true
elif [ "$active_provider" = "claude" ] && [ "${#claude_lines[@]}" -eq 0 ]; then
  active_provider="antigravity"
  write_atomic "$PROVIDER_STATE_FILE" "antigravity" || true
fi

# Resolve the selected bucket for a provider, store the formatted tooltip block
# in SECTION_TEXT, and update ACTIVE_LABEL / ACTIVE_PCT when is_active == 1.
resolve_and_format_section() {
  local title="$1" state_file="$2" is_active="$3"
  shift 3
  local lines=("$@")
  local selected_id="" first_id=""
  local -a ids=() labels=() pcts=() resets=()

  if [ "${#lines[@]}" -eq 0 ]; then
    SECTION_TEXT="${title}:"$'\n'"  (unavailable)"
    return 0
  fi

  local id label pct reset_iso
  for line in "${lines[@]}"; do
    IFS='|' read -r id label pct reset_iso <<< "$line"
    ids+=("$id")
    labels+=("$label")
    pcts+=("$pct")
    resets+=("$(format_time "$reset_iso")")
  done

  first_id="${ids[0]}"
  selected_id=$(read_state "$state_file" "$first_id")
  local found=0 idx=0
  for id in "${ids[@]}"; do
    if [ "$id" = "$selected_id" ]; then
      found=1
      break
    fi
    idx=$(( idx + 1 ))
  done
  if [ "$found" -eq 0 ]; then
    idx=0
    selected_id="$first_id"
  fi

  if [ "$is_active" -eq 1 ]; then
    ACTIVE_LABEL="${labels[$idx]}"
    ACTIVE_PCT="${pcts[$idx]}"
  fi

  local out="${title}:" marker reset_str entry
  for i in "${!ids[@]}"; do
    if [ "$is_active" -eq 1 ] && [ "$i" -eq "$idx" ]; then
      marker="▶ "
    else
      marker="  "
    fi
    reset_str="${resets[$i]}"
    if [ -n "$reset_str" ]; then
      entry="${marker}${labels[$i]}: ${pcts[$i]}% (resets ${reset_str})"
    else
      entry="${marker}${labels[$i]}: ${pcts[$i]}%"
    fi
    out="${out}"$'\n'"${entry}"
  done
  SECTION_TEXT="$out"
}

ACTIVE_LABEL=""
ACTIVE_PCT=0
sections=()

if [ "$claude_expected" -eq 1 ]; then
  is_active=0
  [ "$active_provider" = "claude" ] && is_active=1
  resolve_and_format_section "Claude" "$CLAUDE_STATE_FILE" "$is_active" "${claude_lines[@]}"
  sections+=("$SECTION_TEXT")
fi

if [ "$agy_expected" -eq 1 ]; then
  is_active=0
  [ "$active_provider" = "antigravity" ] && is_active=1
  resolve_and_format_section "Antigravity" "$AGY_STATE_FILE" "$is_active" "${agy_lines[@]}"
  sections+=("$SECTION_TEXT")
fi

if [ "$active_provider" = "antigravity" ]; then
  provider_name="Antigravity"
  text="<span color='#4fc3f7'> 󰫢 </span>${ACTIVE_PCT}% "
else
  provider_name="Claude"
  text="<span color='#9f79f7'> 󰚩 </span>${ACTIVE_PCT}% "
fi

tooltip="Active: ${provider_name} · ${ACTIVE_LABEL} (% used)"
tooltip="${tooltip}"$'\n'"Left-click: switch provider · Right-click: cycle bucket"
for sec in "${sections[@]}"; do
  tooltip="${tooltip}"$'\n\n'"${sec}"
done

jq -n -c \
  --arg text "$text" \
  --arg tooltip "$tooltip" \
  --arg cls "$active_provider" \
  '{text: $text, tooltip: $tooltip, class: $cls}'
