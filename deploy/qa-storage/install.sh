#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
name=midscene-storage
dest=/usr/local/lib/$name
units=/etc/systemd/system
mode=check
if [[ $# -gt 0 ]]; then mode="$1"; fi
[[ "$(id -u)" == 0 && $# -le 1 ]]
case "$mode" in
    check|enable) ;;
    *) echo 'Use check or enable' >&2; exit 2 ;;
esac
test -x /usr/sbin/runuser
test -x /usr/sbin/logrotate
systemctl is-active --quiet midscene-task.service
systemd-analyze verify "$PWD/$name.service" "$PWD/$name.timer"
systemd-analyze calendar --iterations=2 '*-*-* 04:20:00 Asia/Shanghai'
/usr/sbin/logrotate --debug --state /dev/null "$PWD/notify.logrotate"
# The upload directory is private. The probe runs under the correct platform identity.
if /usr/sbin/runuser -u midscene -- /usr/bin/python3 -IB - probe <storage_guard.py; then
    echo 'UI_IDLE'
else
    echo 'UI_BUSY_OR_UNVERIFIED'
fi
for src in storage_guard.py notify.logrotate "$name.service" "$name.timer"; do
    case "$src" in
        *.service|*.timer) target="$units/$src" ;;
        *) target="$dest/$src" ;;
    esac
    if test -L "$target" || { test -e "$target" && ! cmp -s "$src" "$target"; }; then
        echo "STOP existing file differs $target" >&2
        exit 1
    fi
done
echo QA_STORAGE_CHECK_OK
if [[ "$mode" == check ]]; then exit 0; fi
test ! -L "$dest"
install -d -m 0755 -o root -g root "$dest"
install -m 0644 -o root -g root storage_guard.py notify.logrotate "$dest/"
install -m 0644 -o root -g root "$name.service" "$name.timer" "$units/"
/usr/bin/python3 -IB "$dest/storage_guard.py" preview
systemctl daemon-reload
systemctl enable --now "$name.timer"
systemctl is-enabled "$name.timer"
systemctl is-active "$name.timer"
systemctl list-timers --all --no-pager "$name.timer"
echo QA_STORAGE_TIMER_ENABLED
