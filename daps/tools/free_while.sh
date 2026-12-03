#!/usr/bin/env bash
# Stop ONE production container while our research processes run, and always start it again
# (operator's standing permission, memory note 2026-11-26: docker stop/start, never pause, fewest
# containers, never Wazuh, restore by trap, logged).   free_while.sh CONTAINER PATTERN
# Waits until no process matching PATTERN (our own launchers) is left, then restores the container.
# PATTERN is a pgrep -f regex; write it with the [x] bracket trick (e.g. 'cf4-s1.s[h]') so that no command
# line that merely contains the pattern as an argument matches it. 2026-12-01 fix: processes whose command line
# contains "free_while.sh" (this script, its subshells, a launcher that execs it) are ignored, so an unbracketed
# pattern no longer keeps the container stopped forever; a TERM/INT/HUP now restores and exits.
set -u
C="$1"; PAT="$2"; LOG=~/esj/logs/free_while-$C.log
case "$C" in *wazuh*) echo "refusing: never Wazuh"; exit 1;; esac
restore() { docker start "$C" >/dev/null && echo "$(date -u +%FT%TZ) started $C again" >> "$LOG"; }
trap restore EXIT
trap 'exit 0' INT TERM HUP
docker stop -t 30 "$C" >/dev/null && echo "$(date -u +%FT%TZ) stopped $C while '$PAT' runs" >> "$LOG"
while pgrep -af -- "$PAT" | grep -v -- free_while.sh | grep -q .; do sleep 30; done
