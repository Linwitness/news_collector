#!/bin/bash
# Keep this Mac and the Raspberry Pi in step. Run every 60 min by the launchd agent
# com.lin.newscollector.reportsync (see README "Run on a Raspberry Pi"):
#   1. mirror the Pi's output/ (reports and state) into this checkout, and give the
#      Pi any report that only exists here (nothing is deleted on either side);
#   2. warn on Telegram when the Pi can't be reached WARN_AFTER times in a row, and
#      again when it is back;
#   3. with STANDBY=1, write today's reports here if the Pi's last slot has passed
#      without them. The hourly alerts have no standby.
# Tries the Tailscale name first (works anywhere), then the LAN name.
cd "$(dirname "$0")/.."
mkdir -p logs output

export TZ="${PI_TZ:-America/New_York}"  # the Pi's zone: report dates and slots must match
LOG=logs/sync.log
FAILS=logs/pi_unreachable_count
WARNED=logs/pi_unreachable_warned
WARN_AFTER="${WARN_AFTER:-3}"
SSH="ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new"

log() { echo "[sync_reports] $(date '+%Y-%m-%d %H:%M %Z') — $*" >> "$LOG"; }
notify() { "${PYTHON_BIN:-python3}" scripts/notify.py --send "$1" >> "$LOG" 2>&1; }
online() { curl -s -m 10 -o /dev/null "${NETWORK_CHECK_URL:-https://www.google.com}"; }

pull() {
    rsync -az --exclude '.lock' --exclude '.rednote.lock' -e "$SSH" \
        "${PI_USER:-lin}@$1:news_collector/output/" output/ 2>>"$LOG"
}
push_missing() {
    local dirs=() d
    for d in daily weekly papers; do [ -d "output/$d" ] && dirs+=("output/$d"); done
    [ ${#dirs[@]} -eq 0 ] || rsync -az --ignore-existing -e "$SSH" "${dirs[@]}" \
        "${PI_USER:-lin}@$1:news_collector/output/" 2>>"$LOG" || log "could not send reports to $1"
}

pi=""
for host in ${PI_HOSTS:-newspi newspi.local}; do
    if pull "$host"; then pi="$host"; break; fi
done

if [ -n "$pi" ]; then
    log "synced via $pi"
    push_missing "$pi"
    rm -f "$FAILS"
    if [ -f "$WARNED" ] && notify "✅ newspi is reachable again (it was not since $(cat "$WARNED"))."; then
        rm -f "$WARNED"
    fi
elif online; then
    # "<failures in a row> <time of the first one>"
    read -r count since 2>/dev/null < "$FAILS" || { count=0; since=""; }
    count=$((count + 1))
    since="${since:-$(date '+%m-%d %H:%M %Z')}"
    echo "$count $since" > "$FAILS"
    log "Pi unreachable ($count in a row); will retry next slot"
    if [ "$count" -ge "$WARN_AFTER" ] && [ ! -f "$WARNED" ] &&
        notify "⚠️ The Mac can't reach newspi since $since. Hourly alerts are probably down; check its power and network."; then
        echo "$since" > "$WARNED"
    fi
else
    log "this Mac is offline; will retry next slot"
fi

if [ "${STANDBY:-}" = "1" ]; then
    now=$((10#$(date +%H%M)))
    if [ "$now" -le 2330 ]; then  # later, a run could cross midnight
        # The wrappers skip when today's report exists. The Pi's last slots are 20:25
        # and, on Mon/Wed/Sat, 15:00, each plus up to 30 min of waiting for the network.
        [ "$now" -ge 2105 ] && bash scripts/run_cron.sh
        case "$(date +%u)" in
            1|3|6) [ "$now" -ge 1600 ] && bash scripts/papers_cron.sh ;;
        esac
        [ -n "$pi" ] && [ "$now" -ge 1600 ] && push_missing "$pi"
    fi
fi

[ -n "$pi" ]
