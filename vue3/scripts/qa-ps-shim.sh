#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# POSIX /proc-based shim for `ps -o pid --no-headers --ppid <pid>` (required by tree-kill/Stryker
# inside minimal non-root containers without procps). Returns 0 if child PIDs exist, 1 otherwise.

ppid=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --ppid)
      if [ "$#" -ge 2 ]; then
        ppid="$2"
        shift 2
        continue
      fi
      shift
      ;;
    --ppid=*)
      ppid="${1#--ppid=}"
      shift
      ;;
    *)
      shift
      ;;
  esac
done

case "$ppid" in
  '' | *[!0-9]*) exit 1 ;;
esac

found=0
for st in /proc/[0-9]*/stat; do
  [ -r "$st" ] || continue
  line=$(cat "$st" 2>/dev/null) || continue
  pid="${line%% *}"
  rest="${line##*) }"
  set -f
  # shellcheck disable=SC2086
  set -- $rest
  set +f
  if [ "$pid" != "$$" ] && [ "${2:-}" = "$ppid" ]; then
    printf '%s\n' "$pid"
    found=1
  fi
done

if [ "$found" -eq 1 ]; then
  exit 0
fi
exit 1
