#!/bin/bash
# Usage: sudo ./uninstall.sh node|pistar   (config files are kept)
set -e
case "$1" in
    node) unit=mtr2k-lockout-node ;;
    pistar) unit=mtr2k-lockout-pistar ;;
    *) echo "Usage: sudo $0 node|pistar"; exit 1 ;;
esac
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
if [ "$1" = pistar ] && findmnt -no OPTIONS / | grep -qE '(^|,)ro(,|$)'; then
    mount -o remount,rw /
    trap 'sync; mount -o remount,ro / || true' EXIT
fi
# Stopping the node service turns TX back on if it was blocked
systemctl disable --now "$unit" || true
rm -f "/etc/systemd/system/$unit.service"
rm -rf /usr/local/lib/mtr2k-digital-lockout
systemctl daemon-reload
echo "Removed. Settings remain in /etc/mtr2k-digital-lockout."
