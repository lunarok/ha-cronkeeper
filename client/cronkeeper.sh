# shellcheck shell=bash
# Cronkeeper call library for bash scripts.
#
# Install it on the host (for example /usr/local/lib/cronkeeper.sh), write
# /etc/cronkeeper.conf (readable by the users that run the scripts only):
#
#   CRONKEEPER_URL=http://192.0.2.10:8123
#   CRONKEEPER_TOKEN=the-webhook-secret-of-the-folder
#
# then, in a script that has a Cronkeeper header:
#
#   . /usr/local/lib/cronkeeper.sh
#   ck_start
#   ck_log "dump done"
#   ck_ok "3 copies" '{"status": "ok", "size": 12.5}'   # or: ck_fail "disk full" 1
#   ck_data '{"disks": {"sda": {"temp": 38}}}'           # fields only, at any time
#
# The script id is read from the header of the calling script ($0), or from
# CRONKEEPER_ID. Every call is short (5 s), retried twice, and never fails nor
# stops the script, even under "set -e": monitoring must not break the job.
# Needs curl. Other settings: CRONKEEPER_CONF (path of the configuration file).

ck__conf() {
    local conf="${CRONKEEPER_CONF:-/etc/cronkeeper.conf}"
    if [ -z "${CRONKEEPER_URL:-}" ] || [ -z "${CRONKEEPER_TOKEN:-}" ]; then
        if [ -r "$conf" ]; then
            CRONKEEPER_URL="${CRONKEEPER_URL:-$(sed -n 's/^[[:space:]]*CRONKEEPER_URL[[:space:]]*=[[:space:]]*//p' "$conf" | tail -n 1)}"
            CRONKEEPER_TOKEN="${CRONKEEPER_TOKEN:-$(sed -n 's/^[[:space:]]*CRONKEEPER_TOKEN[[:space:]]*=[[:space:]]*//p' "$conf" | tail -n 1)}"
        fi
    fi
    CRONKEEPER_URL="${CRONKEEPER_URL%/}"
    if [ -z "${CRONKEEPER_ID:-}" ] && [ -r "$0" ]; then
        CRONKEEPER_ID="$(head -n 250 "$0" | sed -n '/-\{3\}[[:space:]]*cronkeeper[[:space:]]*-\{3\}/,/-\{3\}[[:space:]]*end[[:space:]]*-\{3\}/{s/^[^a-z]*id:[[:space:]]*\([a-z0-9-]*\).*$/\1/p}' | head -n 1)"
    fi
    [ -n "${CRONKEEPER_URL:-}" ] && [ -n "${CRONKEEPER_TOKEN:-}" ] && [ -n "${CRONKEEPER_ID:-}" ]
}

ck__json_string() {
    # Print $1 as a JSON string.
    local text="$1"
    text="${text//\\/\\\\}"
    text="${text//\"/\\\"}"
    text="${text//$'\n'/\\n}"
    text="${text//$'\r'/\\r}"
    text="${text//$'\t'/\\t}"
    printf '"%s"' "$(printf '%s' "$text" | tr -d '\000-\037')"
}

ck__now() { date +%s; }

ck__send() {
    # ck__send EVENT [JSON_FIELDS]: JSON_FIELDS is a comma-separated list of "key": value.
    ck__conf || return 0
    command -v curl >/dev/null 2>&1 || return 0
    local body="{\"event\": \"$1\", \"run_id\": \"${CK_RUN_ID:-}\"${2:+, $2}}"
    printf '%s' "$body" | curl -sS -o /dev/null -m 5 --retry 2 --retry-max-time 12 \
        -K <(printf 'header = "X-Cronkeeper-Token: %s"\n' "$CRONKEEPER_TOKEN") \
        -H 'Content-Type: application/json' --data-binary @- \
        "$CRONKEEPER_URL/api/webhook/cronkeeper_${CRONKEEPER_ID}" >/dev/null 2>&1 || true
    return 0
}

ck__duration() {
    if [ -n "${CK_START_TS:-}" ]; then
        printf '"duration": %s' "$(( $(ck__now) - CK_START_TS ))"
    fi
}

# ck_start: the run begins.
ck_start() {
    CK_START_TS="$(ck__now)"
    CK_RUN_ID="$(date +%Y%m%d%H%M%S)-$$"
    export CK_START_TS CK_RUN_ID
    ck__send start
}

# ck_log MESSAGE: a line shown in the script's status (last 20 lines kept).
ck_log() {
    ck__send log "\"message\": $(ck__json_string "${1:-}")"
}

# ck_ok [MESSAGE] [RESULT_JSON]: the run succeeded. RESULT_JSON is an object,
# for example '{"status": "partial", "failed": ["usb"]}'.
ck_ok() {
    local fields="\"exit_code\": 0"
    local duration; duration="$(ck__duration)"
    [ -n "$duration" ] && fields="$fields, $duration"
    [ -n "${1:-}" ] && fields="$fields, \"message\": $(ck__json_string "$1")"
    [ -n "${2:-}" ] && fields="$fields, \"result\": $2"
    ck__send ok "$fields"
}

# ck_fail [MESSAGE] [EXIT_CODE] [RESULT_JSON]: the run failed.
ck_fail() {
    local fields="\"exit_code\": ${2:-1}"
    local duration; duration="$(ck__duration)"
    [ -n "$duration" ] && fields="$fields, $duration"
    [ -n "${1:-}" ] && fields="$fields, \"message\": $(ck__json_string "$1")"
    [ -n "${3:-}" ] && fields="$fields, \"result\": $3"
    ck__send fail "$fields"
}

# ck_data RESULT_JSON: a "data only" report. It updates the result fields
# (and binary sensors) of the header, without starting or ending a run: for a
# measure published more often than the script really "runs".
ck_data() {
    [ -n "${1:-}" ] || return 0
    ck__send data "\"result\": $1"
}

# ck_trap: report the end automatically, from the exit code of the script.
# Call it right after ck_start (it replaces an existing EXIT trap).
ck_trap() {
    trap 'ck__code=$?; if [ "$ck__code" -eq 0 ]; then ck_ok; else ck_fail "exit code $ck__code" "$ck__code"; fi' EXIT
}
