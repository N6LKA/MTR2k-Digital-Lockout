#!/bin/bash
# Usage: sudo ./install.sh node|pistar
# Safe to run again: an existing config file is never overwritten.
set -e

role="$1"
here="$(cd "$(dirname "$0")" && pwd)"
lib=/usr/local/lib/mtr2k-digital-lockout
etc=/etc/mtr2k-digital-lockout

case "$role" in
    node)   dir=node;   script=lockout_listener.py; conf=node.conf; unit=mtr2k-lockout-node; group=asterisk; need="NODE PI_ADDR SHARED_KEY" ;;
    pistar) dir=pistar; script=lockout_watcher.py;  conf=pi.conf;   unit=mtr2k-lockout-pistar; group=nogroup; need="NODE_ADDR SHARED_KEY" ;;
    *) echo "Usage: sudo $0 node|pistar"; exit 1 ;;
esac
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }

# Pi-Star keeps its disk read-only
if [ "$role" = pistar ] && findmnt -no OPTIONS / | grep -qE '(^|,)ro(,|$)'; then
    mount -o remount,rw /
    trap 'sync; mount -o remount,ro / || echo "Disk still writable: reboot or run rpi-ro."' EXIT
fi

install -d "$lib" "$etc"
install -m 755 "$here/$dir/$script" "$lib/"
install -m 644 "$here/$dir/$unit.service" /etc/systemd/system/
[ -f "$etc/$conf" ] || install -m 640 -g "$group" "$here/$dir/$conf.example" "$etc/$conf"
if [ "$role" = node ]; then
    install -d -o asterisk -g asterisk -m 755 /var/lib/repeater-state
fi
systemctl daemon-reload

for key in $need; do
    if ! grep -qE "^$key=.+" "$etc/$conf"; then
        echo "Installed. Now set $need in $etc/$conf, then run this again."
        exit 0
    fi
done
systemctl enable "$unit"
systemctl restart "$unit"
echo "Running. Watch it with: journalctl -u $unit -f"
