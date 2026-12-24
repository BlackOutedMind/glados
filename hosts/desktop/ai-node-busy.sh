#!/usr/bin/env bash
# Tells the desktop's AI node when you are using the machine.
# Every CHECK_SECONDS it writes /var/lib/ai-node/busy (with the reason) while
# the desktop is busy and deletes it when it is free. The node's brain reads
# that file: while it exists, new requests go to the P4, running ones finish,
# and the LLM is then unloaded from VRAM. Nothing is stopped or killed here.
#
# Busy means any of:
#   - you are at the desktop: an unlocked graphical session
#     (BUSY_WHEN_UNLOCKED=1, the default; 0 = share the GPU while you browse)
#   - something else uses the GPU: more than BUSY_GPU_MB of VRAM held by
#     processes outside Docker (a game left running while locked, Blender...)
#   - a process matching BUSY_PROCESSES runs (extended regex, pgrep -f)
#
# Manual overrides (create or delete the file, takes effect within seconds):
#   /var/lib/ai-node/force-busy   never use the desktop for AI
#   /var/lib/ai-node/force-free   always use it, even while you're on it
set -u

STATE_DIR="${STATE_DIR:-/var/lib/ai-node}"
CHECK_SECONDS="${CHECK_SECONDS:-3}"
BUSY_WHEN_UNLOCKED="${BUSY_WHEN_UNLOCKED:-1}"
BUSY_GPU_MB="${BUSY_GPU_MB:-3000}"
BUSY_PROCESSES="${BUSY_PROCESSES:-}"

session_unlocked() {
  local id
  for id in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    [[ $(loginctl show-session "$id" -p Class --value 2>/dev/null) == user ]] || continue
    case $(loginctl show-session "$id" -p Type --value 2>/dev/null) in x11|wayland) ;; *) continue ;; esac
    [[ $(loginctl show-session "$id" -p Active --value 2>/dev/null) == yes ]] || continue
    # GNOME's IdleHint is unreliable on GNOME 50, so only the lock counts.
    [[ $(loginctl show-session "$id" -p LockedHint --value 2>/dev/null) == yes ]] || return 0
  done
  return 1
}

# VRAM (MiB) used by everything except processes inside Docker containers.
foreign_vram_mb() {
  local total docker_mb=0 pid mb
  total=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits 2>/dev/null | head -1) || return 1
  [[ -n "$total" ]] || return 1
  while IFS=', ' read -r pid mb; do
    [[ -n "$pid" ]] || continue
    if grep -qE 'docker|containerd' "/proc/$pid/cgroup" 2>/dev/null; then
      docker_mb=$((docker_mb + mb))
    fi
  done < <(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits 2>/dev/null)
  echo $((total - docker_mb))
}

busy_reason() {
  [[ -e "$STATE_DIR/force-busy" ]] && { echo "force-busy"; return; }
  [[ -e "$STATE_DIR/force-free" ]] && return
  if [[ "$BUSY_WHEN_UNLOCKED" == 1 ]] && session_unlocked; then
    echo "desktop unlocked"; return
  fi
  if [[ -n "$BUSY_PROCESSES" ]] && pgrep -f "$BUSY_PROCESSES" >/dev/null 2>&1; then
    echo "busy process running"; return
  fi
  local mb
  if mb=$(foreign_vram_mb) && (( mb > BUSY_GPU_MB )); then
    echo "GPU in use by another program (${mb} MiB)"; return
  fi
}

mkdir -p "$STATE_DIR"
last="(start)"
while true; do
  reason=$(busy_reason)
  if [[ -n "$reason" ]]; then
    [[ "$(cat "$STATE_DIR/busy" 2>/dev/null)" == "$reason" ]] || {
      echo "$reason" > "$STATE_DIR/busy.tmp" && mv "$STATE_DIR/busy.tmp" "$STATE_DIR/busy"; }
  else
    rm -f "$STATE_DIR/busy"
  fi
  [[ "$reason" != "$last" ]] && echo "AI node: ${reason:-free}"
  last="$reason"
  sleep "$CHECK_SECONDS"
done
