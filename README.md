# MTR2k-Digital-Lockout

Software lockout for an MTR2000 repeater that runs both AllStar and Pi-Star: while any digital mode is in use, AllStar is kept from transmitting. No wiring or wildcard changes.

**Status:** v1.0.0. Running and tested on the air with ASL3 and Pi-Star.

## How it works

- **Pi-Star** follows the MMDVMHost log. Any `Mode set to ...` other than `Idle` or `Lockout` means digital is in use. It reports that to the node in a signed UDP message, every few seconds.
- **AllStar node** turns TX off (`cop 3`, then `cop 34`) and back on (`cop 34`, then `cop 2`) when digital ends. Pi-Star's Mode Hang sets how long that takes.
- **Check:** 2 seconds after TX is re-enabled, the node confirms that AllStar reports it enabled, and sends the command again if not.
- **Telemetry** (optional) is restored 5 minutes after TX is re-enabled.
- **Failsafe:** TX is re-enabled if nothing about digital activity is heard for 3 minutes.
- **Manual disable:** while `/var/lib/repeater-state/<node>.tx-disabled` exists, TX is never re-enabled.

## Install

Requires ASL3 on the node and Pi-Star on the repeater. The two machines must be able to reach each other.

This repository is private, so `git clone` asks for a GitHub username and a password. Use an access token as the password (GitHub, Settings, Developer settings, Fine-grained tokens: this repository only, Contents: read-only).

Make one shared key and use it on both machines: `openssl rand -hex 32`

### AllStar node

```bash
cd /tmp && rm -rf MTR2k-Digital-Lockout
git clone https://github.com/N6LKA/MTR2k-Digital-Lockout.git
cd MTR2k-Digital-Lockout
sudo ./install.sh node
sudo nano /etc/mtr2k-digital-lockout/node.conf
sudo ./install.sh node
```

Set `NODE`, `PI_ADDR` and `SHARED_KEY`, and `MANAGE_TELEMETRY=no` if the repeater does not use telemetry. Check `telemdefault` for your node in `rpt.conf` first: `0` is off (use `no`), `1` is always on (use `yes` with `TELEMETRY_ON_COP=33`), `2` is on demand (use `yes` with `35`). If the node has a firewall, allow UDP port 55555 from Pi-Star. (Pi-Star's firewall blocks most outgoing ports, so keep the port in 55550-55580.)

### Pi-Star

```bash
cd /tmp && rm -rf MTR2k-Digital-Lockout
git clone https://github.com/N6LKA/MTR2k-Digital-Lockout.git
cd MTR2k-Digital-Lockout
sudo ./install.sh pistar
rpi-rw
sudo nano /etc/mtr2k-digital-lockout/pi.conf
sudo ./install.sh pistar
```

Set `NODE_ADDR` and `SHARED_KEY`. The installer leaves the disk read-only again when it finishes.

## Update

On each machine, fetch the new version and run the installer again:

```bash
cd /tmp && rm -rf MTR2k-Digital-Lockout
git clone https://github.com/N6LKA/MTR2k-Digital-Lockout.git
cd MTR2k-Digital-Lockout
sudo ./install.sh node      # on Pi-Star: sudo ./install.sh pistar
```

**Your settings and shared key are kept.** The installer never overwrites an existing file in `/etc/mtr2k-digital-lockout/`. A setting added by a newer version uses its default until you add it to your file.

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
# copy the example only if there is no settings file yet
test -f /etc/mtr2k-digital-lockout/node.conf || sudo install -m 640 -g asterisk node/node.conf.example /etc/mtr2k-digital-lockout/node.conf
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
