# MTR2k-Digital-Lockout

Software lockout for an MTR2000 repeater that runs both AllStar and Pi-Star: while any digital mode is in use, AllStar is kept from transmitting. No wiring or wildcard changes.

**Status:** in development. Tested off-air only.

## How it works

- **Pi-Star** follows the MMDVMHost log. Any `Mode set to ...` other than `Idle` or `Lockout` means digital is in use. It reports that to the node in a signed UDP message, every few seconds.
- **AllStar node** turns TX off (`cop 3`, then `cop 34`) and back on (`cop 34`, then `cop 2`) when digital ends. Pi-Star's Mode Hang sets how long that takes.
- **Telemetry** (optional) is restored 5 minutes after TX is re-enabled.
- **Failsafe:** TX is re-enabled if nothing about digital activity is heard for 3 minutes.
- **Manual disable:** while `/var/lib/repeater-state/<node>.tx-disabled` exists, TX is never re-enabled.

## Install

This repository is private: clone it with an account that has access, or copy the folder to each machine. Run these from inside the folder.

The two machines need the same `SHARED_KEY`. Make one with `openssl rand -hex 32`.

### AllStar node

```bash
sudo ./install.sh node
sudo nano /etc/mtr2k-digital-lockout/node.conf   # NODE, PI_ADDR, SHARED_KEY
sudo ./install.sh node
```

If the node has a firewall, allow the UDP port (default 17300) from Pi-Star.

### Pi-Star

```bash
sudo ./install.sh pistar
rpi-rw
sudo nano /etc/mtr2k-digital-lockout/pi.conf     # NODE_ADDR, SHARED_KEY
sudo ./install.sh pistar
```

The installer leaves the disk read-only again when it finishes.

## Watch-only first

The node starts with `DRY_RUN=yes`: it logs what it would send and leaves AllStar alone.

```bash
journalctl -u mtr2k-lockout-node -f
```

Key up each digital mode you use and check that it logs `digital active`, then `digital idle`. To go live, set `DRY_RUN=no` and run `sudo systemctl restart mtr2k-lockout-node`.

## Manual install

What `install.sh` does, for the node (for Pi-Star use `pistar/`, `lockout_watcher.py`, `pi.conf`, `mtr2k-lockout-pistar`, group `nogroup`, and run `rpi-rw` first):

```bash
sudo install -d /usr/local/lib/mtr2k-digital-lockout /etc/mtr2k-digital-lockout
sudo install -m 755 node/lockout_listener.py /usr/local/lib/mtr2k-digital-lockout/
sudo install -m 640 -g asterisk node/node.conf.example /etc/mtr2k-digital-lockout/node.conf
sudo install -m 644 node/mtr2k-lockout-node.service /etc/systemd/system/
sudo install -d -o asterisk -g asterisk /var/lib/repeater-state   # node only
sudo systemctl daemon-reload
sudo systemctl enable --now mtr2k-lockout-node
```

## Settings

Each setting is explained in [`node/node.conf.example`](node/node.conf.example) and [`pistar/pi.conf.example`](pistar/pi.conf.example).

## Remove

`sudo ./uninstall.sh node` or `sudo ./uninstall.sh pistar`

## Tests

`python3 -m unittest discover -s tests`
