#!/usr/bin/env python3
"""AllStar-node side of MTR2k-Digital-Lockout.

Listens for signed "active"/"idle" messages from Pi-Star and turns AllStar
transmit off (cop 3) while digital is in use and back on (cop 2) afterward.
"""
import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import re
import signal
import socket
import subprocess
import sys
import time

log = logging.getLogger("lockout")

SYSTEM_LINE = re.compile(r"^System\.+: (ENABLED|DISABLED)", re.MULTILINE)
MAX_RESENDS = 3
BUSY_TRIES = 20
BUSY_WAIT = 0.1
COMMAND_GAP = 1.0  # give Asterisk time to act on one command before the next

DEFAULTS = {
    "LISTEN_ADDR": "0.0.0.0",
    "PORT": "55555",
    "PI_ADDR": "",
    "NODE": "",
    "SHARED_KEY": "",
    "DRY_RUN": "yes",
    "MANAGE_TELEMETRY": "yes",
    "TELEMETRY_ON_COP": "35",
    "HOLD_SECONDS": "0",
    "TELEMETRY_DELAY": "300",
    "FAILSAFE_SECONDS": "180",
    "VERIFY_SECONDS": "2",
    "STATUS_SECONDS": "10",
    "LOG_FILE": "/var/lib/mtr2k-digital-lockout/lockout.log",
    "LOG_MAX_KB": "256",
    "MAX_SKEW": "120",
    "MARKER_DIR": "/var/lib/repeater-state",
    "ASTERISK": "/usr/sbin/asterisk",
    "ASTERISK_CTL": "/run/asterisk/asterisk.ctl",
    "STATE_FILE": "/var/lib/mtr2k-digital-lockout/state.json",
}


def load_config(path, defaults):
    cfg = dict(defaults)
    with open(path) as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            cfg[key.strip()] = value.strip().strip("\"'")
    return cfg


def yes(value):
    return value.strip().lower() in ("yes", "true", "1", "on")


class Verifier:
    """Accepts a message only if it is signed, recent and newer than the last."""

    def __init__(self, key, max_skew):
        self.key = key.encode()
        self.max_skew = max_skew
        self.last_ts = 0.0

    def parse(self, packet, now):
        try:
            body, sig = packet.rsplit(b"\n", 1)
            want = hmac.new(self.key, body, hashlib.sha256).hexdigest().encode()
            if not hmac.compare_digest(want, sig):
                return None
            msg = json.loads(body.decode())
            ts = float(msg["ts"])
            state = msg["state"]
        except (ValueError, KeyError, TypeError):
            return None
        if state not in ("active", "idle"):
            return None
        if abs(now - ts) > self.max_skew or ts <= self.last_ts:
            return None
        self.last_ts = ts
        return state


class Lockout:
    """The timers and decisions. run_cop(number) returns True on success.
    tx_enabled() returns True or False, or None if it cannot tell."""

    def __init__(self, cfg, run_cop, marker_set, clock=time.monotonic,
                 tx_enabled=None):
        self.hold = float(cfg["HOLD_SECONDS"])
        self.telem_delay = float(cfg["TELEMETRY_DELAY"])
        self.failsafe = float(cfg["FAILSAFE_SECONDS"])
        self.manage_telem = yes(cfg["MANAGE_TELEMETRY"])
        self.telem_cop = int(cfg["TELEMETRY_ON_COP"])
        self.verify = float(cfg["VERIFY_SECONDS"])
        self.tx_enabled = tx_enabled
        self.verify_at = None
        self.resends = 0
        self.run_cop = run_cop
        self.marker_set = marker_set
        self.clock = clock
        self.blocked = False
        self.last_active = 0.0
        self.release_at = None
        self.telem_at = None
        self.marker_was_set = False

    def _block(self):
        if not self.run_cop(3):
            return False
        self.run_cop(34)  # after cop 3, so nothing it says goes on the air
        return True

    def active(self):
        self.last_active = self.clock()
        self.release_at = None
        self.telem_at = None
        self.verify_at = None
        if not self.blocked and self._block():
            log.info("digital active: AllStar TX off")
            self.blocked = True

    def idle(self):
        if self.blocked and self.release_at is None:
            self.release_at = self.clock() + self.hold
        self.tick()

    def release(self, reason):
        if self.marker_set():
            log.info("%s: repeater is manually disabled, leaving TX off", reason)
            self.blocked = False
            self.release_at = None
            return
        # Another script may have turned telemetry back on: silence it first,
        # or cop 2 announces itself over the air.
        self.run_cop(34)
        if not self.run_cop(2):
            return  # still blocked, so the next tick tries again
        log.info("%s: AllStar TX on", reason)
        self.blocked = False
        self.release_at = None
        self.resends = 0
        if self.tx_enabled and self.verify > 0:
            self.verify_at = self.clock() + self.verify
        if self.manage_telem:
            self.telem_at = self.clock() + self.telem_delay

    def check(self):
        """Confirm TX really came back on, and send cop 2 again if it did not."""
        self.verify_at = None
        if self.marker_set():
            return
        state = self.tx_enabled()
        if state:
            log.info("checked: AllStar TX is on")
            return
        if self.resends >= MAX_RESENDS:
            log.error("TX still not confirmed on after %d resends, giving up",
                      self.resends)
            return
        self.resends += 1
        log.warning("checked: %s, sending TX on again",
                    "AllStar TX is still off" if state is False
                    else "cannot read AllStar status")
        self.run_cop(34)
        self.run_cop(2)
        self.verify_at = self.clock() + self.verify

    def tick(self):
        now = self.clock()
        marker = self.marker_set()
        # Someone ran "repeater enable" while digital is still using the air.
        if self.marker_was_set and not marker and self.blocked:
            self._block()
        self.marker_was_set = marker

        if self.blocked:
            if self.release_at is not None and now >= self.release_at:
                self.release("digital idle")
            elif now - self.last_active >= self.failsafe:
                self.release("failsafe")
            return
        if self.verify_at is not None and now >= self.verify_at:
            self.check()
        if self.telem_at is not None and now >= self.telem_at:
            if marker or self.run_cop(self.telem_cop):
                self.telem_at = None

    def snapshot(self):
        return {"blocked": self.blocked, "telemetry_pending": self.telem_at is not None}

    def restore(self, saved):
        """Carry on after a restart so TX is not left off."""
        if saved.get("blocked"):
            self.blocked = True
            self.last_active = self.clock()
        elif saved.get("telemetry_pending") and self.manage_telem:
            self.telem_at = self.clock() + self.telem_delay


def make_runner(cfg):
    node, asterisk, dry = cfg["NODE"], cfg["ASTERISK"], yes(cfg["DRY_RUN"])

    last_sent = [None]

    def run_cop(number):
        command = "rpt cmd %s cop %d" % (node, number)
        if dry:
            log.info("DRY RUN, not sent: %s", command)
            return True
        # Asterisk holds one rpt command at a time and drops the next with
        # "Node N is busy", still exiting 0, so the reply has to be read.
        if last_sent[0] is not None:
            time.sleep(max(0.0, last_sent[0] + COMMAND_GAP - time.monotonic()))
        for _ in range(BUSY_TRIES):
            try:
                reply = subprocess.run(
                    [asterisk, "-rx", command], check=True, timeout=10,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE
                ).stdout.decode("utf-8", "replace").strip()
            except (OSError, subprocess.SubprocessError) as err:
                log.error("failed: %s (%s)", command, err)
                return False
            if not reply:
                last_sent[0] = time.monotonic()
                log.info("sent: %s", command)
                return True
            if "is busy" not in reply:
                break
            time.sleep(BUSY_WAIT)
        log.error("failed: %s (%s)", command, reply)
        return False

    return run_cop


def make_status(cfg, always=False, quiet=False):
    node, asterisk = cfg["NODE"], cfg["ASTERISK"]

    def tx_enabled():
        try:
            out = subprocess.run([asterisk, "-rx", "rpt stats %s" % node],
                                 check=True, timeout=10, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE).stdout
        except (OSError, subprocess.SubprocessError) as err:
            if not quiet:
                log.error("failed: rpt stats %s (%s)", node, err)
            return None
        match = SYSTEM_LINE.search(out.decode("utf-8", "replace"))
        return match.group(1) == "ENABLED" if match else None

    return None if yes(cfg["DRY_RUN"]) and not always else tx_enabled


class StateWatch:
    """Logs each change of AllStar's System state, whoever caused it."""

    def __init__(self, cfg, read, lockout, clock=time.monotonic):
        self.every = float(cfg["STATUS_SECONDS"])
        self.read = read
        self.lockout = lockout
        self.clock = clock
        self.next = clock()
        self.last = ()

    def tick(self):
        # While a check is pending, TX on may not have taken effect yet.
        if (self.every <= 0 or self.clock() < self.next
                or self.lockout.verify_at is not None):
            return
        self.next = self.clock() + self.every
        state = self.read()
        if state == self.last:
            return
        self.last = state
        if state:
            log.info("AllStar system is ENABLED")
        elif state is None:
            log.warning("cannot read AllStar status")
        elif self.lockout.blocked:
            log.info("AllStar system is DISABLED (lockout, digital in use)")
        elif self.lockout.marker_set():
            log.info("AllStar system is DISABLED (manual disable)")
        else:
            log.warning("AllStar system is DISABLED, and not by the lockout")


def add_log_file(cfg):
    """Keep a copy of the log in a file that trims itself."""
    if not cfg["LOG_FILE"]:
        return
    try:
        handler = logging.handlers.RotatingFileHandler(
            cfg["LOG_FILE"], maxBytes=int(cfg["LOG_MAX_KB"]) * 1024,
            backupCount=1)
    except OSError as err:
        log.warning("cannot write log file: %s", err)
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s",
                                           "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)


def make_marker_check(cfg):
    path = os.path.join(cfg["MARKER_DIR"], "%s.tx-disabled" % cfg["NODE"])

    def marker_set():
        try:
            written = os.path.getmtime(path)
        except OSError:
            return False
        try:
            # A marker older than Asterisk is stale: restarting it re-enables TX.
            return written >= os.path.getmtime(cfg["ASTERISK_CTL"])
        except OSError:
            return True

    return marker_set


def read_state(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def write_state(path, data):
    try:
        with open(path + ".tmp", "w") as handle:
            json.dump(data, handle)
        os.replace(path + ".tmp", path)
    except OSError as err:
        log.warning("cannot save state: %s", err)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    path = sys.argv[1] if len(sys.argv) > 1 else "/etc/mtr2k-digital-lockout/node.conf"
    cfg = load_config(path, DEFAULTS)
    missing = [k for k in ("NODE", "PI_ADDR", "SHARED_KEY") if not cfg[k]]
    if missing:
        sys.exit("set %s in %s" % (", ".join(missing), path))
    add_log_file(cfg)

    verifier = Verifier(cfg["SHARED_KEY"], float(cfg["MAX_SKEW"]))
    lockout = Lockout(cfg, make_runner(cfg), make_marker_check(cfg),
                      tx_enabled=make_status(cfg))
    saved = read_state(cfg["STATE_FILE"])
    lockout.restore(saved)
    watch = StateWatch(cfg, make_status(cfg, always=True, quiet=True), lockout)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((cfg["LISTEN_ADDR"], int(cfg["PORT"])))
    sock.settimeout(0.5)

    stopping = []
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopping.append(True))

    log.info("listening on %s:%s for %s%s", cfg["LISTEN_ADDR"], cfg["PORT"],
             cfg["PI_ADDR"], " (DRY RUN)" if yes(cfg["DRY_RUN"]) else "")
    while not stopping:
        try:
            packet, sender = sock.recvfrom(1024)
        except socket.timeout:
            packet = None
        if packet and sender[0] == cfg["PI_ADDR"]:
            state = verifier.parse(packet, time.time())
            if state == "active":
                lockout.active()
            elif state == "idle":
                lockout.idle()
        lockout.tick()
        watch.tick()
        if lockout.snapshot() != saved:
            saved = lockout.snapshot()
            write_state(cfg["STATE_FILE"], saved)

    if lockout.blocked:
        lockout.release("service stopping")
        write_state(cfg["STATE_FILE"], lockout.snapshot())


if __name__ == "__main__":
    main()
