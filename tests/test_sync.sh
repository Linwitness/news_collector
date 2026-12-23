#!/bin/bash
# Scenario test for scripts/sync_reports.sh with every external command stubbed.
# Run: bash tests/test_sync.sh
src="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/scripts" "$T/bin" "$T/output/daily"
cp "$src/scripts/sync_reports.sh" "$T/scripts/"
echo 'echo daily >> calls' > "$T/scripts/run_cron.sh"
echo 'echo papers >> calls' > "$T/scripts/papers_cron.sh"
printf '#!/bin/bash\n[ -f pi_up ]\n' > "$T/bin/rsync"
printf '#!/bin/bash\n[ ! -f mac_offline ]\n' > "$T/bin/curl"
printf '#!/bin/bash\n[ -f send_fails ] && exit 1\necho "msg ${3%%%% *}" >> calls\n' > "$T/bin/py"
printf '#!/bin/bash\ncase "$1" in +%%H%%M) echo $T_NOW;; +%%u) echo $T_DOW;; *) echo "12-22 10:00 EST";; esac\n' > "$T/bin/date"
chmod +x "$T"/bin/*
cd "$T" || exit 1
fail=0
check() {  # name, expected calls, then env for the run
    local name="$1" want="$2"; shift 2
    rm -f calls
    env PATH="$T/bin:$PATH" PYTHON_BIN="$T/bin/py" T_NOW=1000 T_DOW=2 "$@" bash scripts/sync_reports.sh
    local got; got="$(cat calls 2>/dev/null | tr '\n' ',')"
    if [ "$got" = "$want" ]; then echo "ok   $name"; else echo "FAIL $name: got '$got', want '$want'"; fail=1; fi
}
touch pi_up;       check "Pi up, morning: nothing" "" STANDBY=1
rm pi_up;          check "1st failure is quiet" "" STANDBY=1
touch mac_offline; check "Mac offline doesn't count" "" STANDBY=1; rm mac_offline
                   check "2nd failure is quiet" "" STANDBY=1
touch send_fails;  check "3rd failure, send fails" "" STANDBY=1; rm send_fails
                   check "warning is retried" "msg ⚠️," STANDBY=1
                   check "warned only once" "" STANDBY=1
touch pi_up;       check "recovery" "msg ✅," STANDBY=1
                   check "recovery only once" "" STANDBY=1
check "Tuesday 21:04: too early" "" STANDBY=1 T_NOW=2104
check "Tuesday 21:05: daily" "daily," STANDBY=1 T_NOW=2105
check "Tuesday 23:31: too late" "" STANDBY=1 T_NOW=2331
check "00:05: not in a window" "" STANDBY=1 T_NOW=0005
check "08:09 parses as decimal" "" STANDBY=1 T_NOW=0809
check "Wednesday 16:00: papers" "papers," STANDBY=1 T_NOW=1600 T_DOW=3
check "Wednesday 22:00: both" "daily,papers," STANDBY=1 T_NOW=2200 T_DOW=3
check "no STANDBY: sync only" "" T_NOW=2200 T_DOW=3
exit $fail
