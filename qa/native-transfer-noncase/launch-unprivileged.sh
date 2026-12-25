#!/usr/bin/env bash
# Deliberate separate public fixture; nothing touches host networking or host mounts.
set -euo pipefail
umask 077
test "$#" = 3
test "$(id -u)" -ne 0
readonly product="$(realpath "$1")" codex="$(realpath "$2")" receipt="$(realpath "$3")"
readonly script="$(realpath "$(dirname "$0")/boundary.py")"
readonly before_net="$(readlink /proc/self/ns/net)" before_mnt="$(readlink /proc/self/ns/mnt)" before_uid="$(id -u)"
# These paths must survive the isolated /tmp and /run mounts. No fallback to host network.
for x in "$product" "$codex" "$receipt" "$script" "$HOME" "$(command -v node)" "$(command -v python3)"; do
  case "$x" in /tmp|/tmp/*|/run|/run/*|/var/run|/var/run/*) exit 3;; esac
done
# Same nonroot UID, a new user/mount/network/PID namespace. keep-caps applies only within
# those newly owned namespaces to make private mounts/loopback. The fixture receives none.
timeout --kill-after=8s 480s unshare --map-current-user --keep-caps --mount --net --pid --fork --kill-child --mount-proc --propagation private -- /bin/bash -c '
  set -euo pipefail
  test "$(id -u)" = "$1" && test "$(id -u)" -ne 0
  test "$(readlink /proc/self/ns/net)" != "$2"
  test "$(readlink /proc/self/ns/mnt)" != "$3"
  # Do not configure a namespace containing any inherited interface.
  ip -j link show | python3 -B -c "import json,sys; assert {x[\"ifname\"] for x in json.load(sys.stdin)} == {\"lo\"}"
  ip link set dev lo up
  # sysfs must reflect this network ns; /run and /tmp are private, hiding usual host sockets.
  mount -t sysfs -o ro,nosuid,nodev,noexec sysfs /sys
  test "$(realpath /var/run)" = /run
  mount -t tmpfs -o mode=755,nosuid,nodev,noexec,size=64m tmpfs /run
  mount -t tmpfs -o mode=1777,nosuid,nodev,size=1024m tmpfs /tmp
  exec setpriv --no-new-privs --inh-caps=-all --ambient-caps=-all --bounding-set=-all env -i PATH="$PATH" HOME="$HOME" PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 python3 -B "$4" "$1" "$2" "$3" "$5" "$6" "$7"
' private-namespace "$before_uid" "$before_net" "$before_mnt" "$script" "$product" "$codex" "$receipt"
