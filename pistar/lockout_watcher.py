#!/usr/bin/env python3
"""Pi-Star side of MTR2k-Digital-Lockout.

Follows the MMDVMHost log and tells the AllStar node whether any digital mode
is in use. Every "Mode set to X" counts as digital unless X is in IGNORE_MODES.
"""
import glob
import hashlib
import hmac
import json
import logging
import os
import re
import socket
import sys
import time

log = logging.getLogger("lockout")

DEFAULTS = {
    "NODE_ADDR": "",
    "PORT": "55555",
    "SHARED_KEY": "",
    "LOG_DIR": "/var/log/pi-star",
    "LOG_PREFIX": "MMDVM",
    "IGNORE_MODES": "Idle,Lockout",
    "HEARTBEAT_SECONDS": "3",
    "MAX_SILENT_SECONDS": "240",
}

MODE_LINE = re.compile(r"^M: \S+ \S+ Mode set to (.+?)\s*$")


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


def build_packet(key, state, ts):
    body = json.dumps({"state": state, "ts": ts}).encode()
    return body + b"\n" + hmac.new(key.encode(), body, hashlib.sha256).hexdigest().encode()


class LogFollower:
    """Returns new complete lines from the newest dated log file."""

    def __init__(self, directory, prefix):
        self.pattern = os.path.join(directory, prefix + "-????-??-??.log")
        self.path = None
        self.pos = 0
        self.rest = b""

    def _read(self):
        try:
            size = os.path.getsize(self.path)
            if size < self.pos:  # truncated or replaced
                self.pos, self.rest = 0, b""
            with open(self.path, "rb") as handle:
                handle.seek(self.pos)
                data = handle.read()
        except OSError:
            return []
        self.pos += len(data)
        *lines, self.rest = (self.rest + data).split(b"\n")
        return [line.decode("utf-8", "replace") for line in lines]

    def lines(self):
        out = self._read() if self.path else []
        files = sorted(glob.glob(self.pattern))
        if files and files[-1] != self.path:
            self.path, self.pos, self.rest = files[-1], 0, b""
            out += self._read()
        return out


class ModeTracker:
    def __init__(self, ignore, max_silent, clock=time.monotonic):
        self.ignore = {name.strip().lower() for name in ignore.split(",") if name.strip()}
        self.max_silent = max_silent
        self.clock = clock
        self.mode = "Idle"
        self.last_line = clock()

    def feed(self, lines):
        for line in lines:
            self.last_line = self.clock()
            match = MODE_LINE.match(line)
            if match:
                self.mode = match.group(1)

    def state(self):
        if self.mode.lower() in self.ignore:
            return "idle"
        # MMDVMHost stopped or hung in a digital mode: stop claiming activity.
        if self.clock() - self.last_line >= self.max_silent:
            return "idle"
        return "active"


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    path = sys.argv[1] if len(sys.argv) > 1 else "/etc/mtr2k-digital-lockout/pi.conf"
    cfg = load_config(path, DEFAULTS)
    missing = [k for k in ("NODE_ADDR", "SHARED_KEY") if not cfg[k]]
    if missing:
        sys.exit("set %s in %s" % (", ".join(missing), path))

    follower = LogFollower(cfg["LOG_DIR"], cfg["LOG_PREFIX"])
    tracker = ModeTracker(cfg["IGNORE_MODES"], float(cfg["MAX_SILENT_SECONDS"]))
    heartbeat = float(cfg["HEARTBEAT_SECONDS"])
    target = (cfg["NODE_ADDR"], int(cfg["PORT"]))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    last_state, last_sent, failing = None, 0.0, False

    log.info("watching %s, reporting to %s:%s", follower.pattern, *target)
    while True:
        tracker.feed(follower.lines())
        state = tracker.state()
        now = time.monotonic()
        changed = state != last_state
        if changed or now - last_sent >= heartbeat:
            if changed:
                log.info("digital %s (mode: %s)", state, tracker.mode)
            try:
                sock.sendto(build_packet(cfg["SHARED_KEY"], state, time.time()), target)
                if failing:
                    log.info("sending again")
                failing = False
            except OSError as err:
                if not failing:  # say it once, not every heartbeat
                    log.warning("send failed: %s", err)
                failing = True
            # a failed send waits for the next heartbeat too
            last_state, last_sent = state, now
        time.sleep(0.1)


if __name__ == "__main__":
    main()
