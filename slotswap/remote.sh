# Body of the host script; the settings above it come from deploy.toml (slotswap/render.py).
say() { printf 'slotswap: %s\n' "$*"; }
die() { printf 'slotswap: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "needs root on the host (use --sudo, or log in as root)"
command -v systemctl >/dev/null 2>&1 || die "systemd is required on the host"
UNIT="$NAME.service"
SOCKET_UNITS=(${SOCKET_NAMES[@]+"${SOCKET_NAMES[@]}"})

find_data() {  # the data folder: from the env file when it names one (service.data_env), else service.data
  local k v
  DATA=$DATA_DEFAULT
  if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
    for k in ${DATA_ENV[@]+"${DATA_ENV[@]}"}; do
      v=$(sed -n "s/^$k=//p" "$ENV_FILE" | head -1 | sed 's/^["'\'']//; s/["'\'']$//')
      if [ -n "$v" ]; then DATA=$v; break; fi
    done
  fi
  DRAIN_DIR=${DRAIN_DIR_SET:-$DATA}
}
find_data

live_slot() {
  local cur root
  cur=$(readlink -f "$PREFIX/current" 2>/dev/null || true); root=$(readlink -f "$PREFIX" 2>/dev/null || echo "$PREFIX")
  case "$cur" in
    "$root/slots/a") echo a ;; "$root/slots/b") echo b ;; *) echo "" ;;
  esac
}
switch_to() {  # the slot's own units go live with it, so a rollback also gets its previous ExecStart back
  local u
  if [ -d "$PREFIX/slots/$1/.units" ]; then
    for u in /etc/systemd/system/"$NAME"-*.socket; do  # a socket the target slot does not have would hold its port
      [ -f "$u" ] && [ ! -f "$PREFIX/slots/$1/.units/${u##*/}" ] || continue
      systemctl disable -q --now "${u##*/}" 2>/dev/null || true; rm -f "$u"
    done
    for u in "$PREFIX/slots/$1/.units"/*; do [ -f "$u" ] && cp "$u" /etc/systemd/system/; done
    systemctl daemon-reload
  fi
  ln -sfn "$PREFIX/slots/$1" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
}
now_ms() { echo $(( $(date +%s%N) / 1000000 )); }

probe() {
  if command -v curl >/dev/null 2>&1; then curl -fsS -o /dev/null --max-time 5 "$HEALTH_URL"
  elif command -v wget >/dev/null 2>&1; then wget -q -O /dev/null -T 5 "$HEALTH_URL"
  else python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=5)' "$HEALTH_URL"
  fi
}

healthy() {  # the service runs the new version and, if a URL is set, answers it with 2xx
  local end=$(( $(date +%s) + HEALTH_TIMEOUT ))
  if [ -z "$HEALTH_URL" ]; then
    sleep 2; systemctl is-active -q "$UNIT"; return
  fi
  while :; do
    systemctl is-active -q "$UNIT" && probe >/dev/null 2>&1 && return 0
    [ "$(date +%s)" -ge "$end" ] && return 1
    sleep 0.3
  done
}

drain() {  # asks the running process to finish its current work; only a process that wrote drain.pid is asked
  local pid t0
  pid=$(systemctl show -p MainPID --value "$UNIT" 2>/dev/null || true)
  [ -n "$pid" ] && [ "$pid" != 0 ] || return 0
  if [ "$(cat "$DRAIN_DIR/drain.pid" 2>/dev/null || true)" != "$pid" ]; then
    say "the running process does not support draining, restarting right away"; return 0
  fi
  rm -f "$DRAIN_DIR/drained"; kill -s "$DRAIN_SIGNAL" "$pid"; t0=$(date +%s)
  while [ ! -f "$DRAIN_DIR/drained" ] && [ $(( $(date +%s) - t0 )) -lt "$DRAIN_TIMEOUT" ] && kill -0 "$pid" 2>/dev/null; do
    sleep 0.5
  done
  if [ -f "$DRAIN_DIR/drained" ]; then say "drained in $(( $(date +%s) - t0 )) s"
  else say "drain did not finish in $(( $(date +%s) - t0 )) s, restarting anyway"; fi
}

restart() {  # with all sockets active systemd keeps the ports: new connections wait for the new process
  local all=1 s t0 u socks=()
  t0=$(now_ms)
  # the sockets of the slot switch_to installed, which after a rollback may differ from this config's
  for u in /etc/systemd/system/"$NAME"-*.socket; do [ -f "$u" ] && [[ "$u" != *@.socket ]] && socks+=("${u##*/}"); done  # a template has no instance to start
  # a version that kept crashing hits systemd's start limit, which would also refuse the next start
  systemctl reset-failed "$UNIT" ${socks[@]+"${socks[@]}"} 2>/dev/null || true
  for s in ${socks[@]+"${socks[@]}"}; do systemctl is-active -q "$s" || all=0; done
  if [ "$all" = 1 ]; then
    systemctl restart "$UNIT" || return 1
  else  # first deploy with sockets: the old process may still own the ports
    systemctl stop "$UNIT" 2>/dev/null || true
    for s in ${socks[@]+"${socks[@]}"}; do systemctl start "$s" || return 1; done
    systemctl start "$UNIT" || return 1
  fi
  if healthy; then say "restart gap $(( $(now_ms) - t0 )) ms"; return 0; fi
  return 1
}

backup() {
  [ "$BACKUP" = 1 ] && [ -n "$(ls -A "$DATA" 2>/dev/null)" ] || return 0
  local b rc=0 args=() x
  mkdir -p "$BACKUP_DIR"; b="$BACKUP_DIR/$NAME-$(date +%Y%m%d-%H%M%S).tgz"
  for x in ${BACKUP_EXCLUDE[@]+"${BACKUP_EXCLUDE[@]}"}; do args+=(--exclude "./$x"); done
  (umask 077; tar czf "$b" -C "$DATA" ${args[@]+"${args[@]}"} .) || rc=$?
  [ "$rc" -le 1 ] || die "backup failed (tar exit $rc), nothing changed"  # 1: a file changed while it was read
  say "backup: $b"
  if [ "$BACKUP_KEEP" -gt 0 ]; then
    ls -1t "$BACKUP_DIR/$NAME"-*.tgz 2>/dev/null | tail -n +$(( BACKUP_KEEP + 1 )) | xargs -r rm -f --
  fi
}

write_units() {  # $1: slot folder; installed by switch_to
  local i d="$1/.units"
  rm -rf "$d"; mkdir -p "$d"
  printf '%s' "${SERVICE_UNIT//"$DATA_TOKEN"/$DATA}" > "$d/$UNIT"
  for i in "${!SOCKET_UNITS[@]}"; do printf '%s' "${SOCKET_TEXTS[$i]}" > "$d/${SOCKET_UNITS[$i]}"; done
}

run_hook() {  # $1: commands; runs in its own bash so `set -e` holds for every line
  [ -n "$1" ] || return 0
  NAME="$NAME" PREFIX="$PREFIX" DATA="$DATA" ENV_FILE="$ENV_FILE" SERVICE_USER="$SUSER" SLOT_DIR="${2:-}" \
    bash -eo pipefail -c "${1//"$DATA_TOKEN"/$DATA}" </dev/null 9>&-  # a background process must not keep the deploy lock
}

lock() {  # one deploy or rollback at a time per service
  mkdir -p "$PREFIX"
  exec 9>"$PREFIX/.lock"
  if command -v flock >/dev/null 2>&1; then flock -n 9 || die "another deploy or rollback of $NAME is running"; fi
}

do_deploy() {
  local IN LIVE SLOT S u REPLACED=()
  lock
  IN=$(mktemp -d); tar xzf - -C "$IN"
  run_hook "$BEFORE" || die "hooks.before failed, nothing changed"
  find_data  # hooks.before may have just created the env file
  if [ -n "$SUSER" ] && [ "$SUSER" != root ] && ! id "$SUSER" >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$SUSER"
  fi
  mkdir -p "$DATA" "$DRAIN_DIR"
  backup
  LIVE=$(live_slot); if [ "$LIVE" = a ]; then SLOT=b; else SLOT=a; fi
  S="$PREFIX/slots/$SLOT"
  mkdir -p "$S"; rm -f "$S/.slotswap"; rm -rf "$S/src"; mv "$IN" "$S/src"
  chmod 755 "$PREFIX" "$PREFIX/slots" "$S" "$S/src"
  (cd "$S" && run_hook "$INSTALL" "$S") || die "install failed in slot $SLOT; the running version is untouched"
  say "installed into slot $SLOT"
  if [ -n "$SUSER" ] && [ "$SUSER" != root ]; then chown -R "$SUSER:$(id -gn "$SUSER")" "$DATA" "$DRAIN_DIR"; fi
  if [ -n "$LIVE" ] && [ ! -d "$PREFIX/slots/$LIVE/.units" ]; then  # a slot from before slotswap: keep its units for rollback
    mkdir -p "$PREFIX/slots/$LIVE/.units"
    for u in /etc/systemd/system/"$UNIT" /etc/systemd/system/"$NAME"-*.socket; do
      [ -f "$u" ] && cp "$u" "$PREFIX/slots/$LIVE/.units/"
    done
  fi
  write_units "$S"
  for u in ${REPLACES[@]+"${REPLACES[@]}"}; do
    if systemctl is-enabled -q "$u" 2>/dev/null || systemctl is-active -q "$u" 2>/dev/null; then REPLACED+=("$u"); fi
    systemctl disable -q --now "$u" 2>/dev/null || true
  done
  drain
  switch_to "$SLOT"
  if restart; then
    systemctl enable -q "$UNIT" ${SOCKET_UNITS[@]+"${SOCKET_UNITS[@]}"} || say "warning: systemctl enable failed; the service may not start at boot"
    printf 'version=%s deployed=%s\n' "${VERSION:-unknown}" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$S/.slotswap"
    say "slot $SLOT is live ($(systemctl is-active "$UNIT"))"
    return 0
  fi
  say "health check failed on slot $SLOT; last log lines:"
  journalctl -u "$UNIT" -n 20 --no-pager 2>/dev/null || true
  if [ -n "$LIVE" ] && [ -f "$PREFIX/slots/$LIVE/.slotswap" ]; then
    switch_to "$LIVE"
    if restart; then die "rolled back to slot $LIVE"; fi
    die "rolled back to slot $LIVE, but it is not healthy either"
  fi
  if [ ${#REPLACED[@]} -gt 0 ]; then
    systemctl disable -q --now "$UNIT" ${SOCKET_UNITS[@]+"${SOCKET_UNITS[@]}"} 2>/dev/null || true
    systemctl enable -q --now "${REPLACED[@]}" 2>/dev/null || true
    die "no previous version to roll back to; started ${REPLACED[*]} again"
  fi
  die "no previous version to roll back to"
}

do_rollback() {
  local LIVE OTHER
  lock
  LIVE=$(live_slot); [ -n "$LIVE" ] || die "nothing is deployed in $PREFIX"
  if [ "$LIVE" = a ]; then OTHER=b; else OTHER=a; fi
  [ -f "$PREFIX/slots/$OTHER/.slotswap" ] || die "slot $OTHER holds no version that was healthy"
  drain
  switch_to "$OTHER"
  if restart; then say "rolled back: slot $OTHER is live ($(cat "$PREFIX/slots/$OTHER/.slotswap"))"; return 0; fi
  switch_to "$LIVE"; restart || true
  die "slot $OTHER is not healthy, back on slot $LIVE"
}

do_status() {
  local LIVE s m
  LIVE=$(live_slot)
  say "$UNIT: $(systemctl is-active "$UNIT" 2>/dev/null || true), data $DATA"
  for s in a b; do
    [ -d "$PREFIX/slots/$s" ] || continue
    m=$(cat "$PREFIX/slots/$s/.slotswap" 2>/dev/null || echo "not live yet or failed")
    if [ "$s" = "$LIVE" ]; then say "* slot $s: $m"; else say "  slot $s: $m"; fi
  done
  [ -n "$LIVE" ] || say "nothing deployed in $PREFIX"
}

case "$ACTION" in
  deploy) do_deploy ;; rollback) do_rollback ;; status) do_status ;;
  *) die "unknown action $ACTION" ;;
esac
