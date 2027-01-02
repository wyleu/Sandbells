"""autolocation.py -- find where the rig is from the local time hosts.

sandmon.local is the tower; sandgps3.local is the bench at home.  A host
counts only when its name resolves and the host then answers a TCP
connection (accepted, or refused: both are an answer from that host).
Nothing here reads GPS coordinates.
"""

import errno
import ipaddress
import socket
import subprocess
import time

from . import constants as C


def host_answers(host):
    """Resolve host, then check that it answers, within LOCATION_PROBE_TIMEOUT_S
    in all.  The resolver is a subprocess so that a stuck mDNS lookup can be
    stopped too."""
    deadline = time.monotonic() + C.LOCATION_PROBE_TIMEOUT_S
    try:
        found = subprocess.run(
            [C.LOCATION_RESOLVER, C.LOCATION_RESOLVER_DB, host],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=C.LOCATION_PROBE_TIMEOUT_S, check=False)
        if found.returncode != C.LOCATION_SUCCESS:
            return False
        words = found.stdout.split()
        if not words:
            return False
        address = str(ipaddress.IPv4Address(words[0]))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(remaining)
            result = s.connect_ex((address, C.LOCATION_PROBE_PORT))
        return result in (C.LOCATION_SUCCESS, errno.ECONNREFUSED)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


class Detector:
    """One check per LOCATION_RECHECK_MIN period, aligned to the light log's
    periods.  Keeps only the network result; the page reads the database."""

    def __init__(self, probe=None):
        self.probe = probe
        self.period = None
        self.location = None
        self.source = C.LOCATION_SOURCE_MANUAL

    def detect(self, at):
        from .models import RigLocation

        interval = C.LOCATION_RECHECK_MIN * C.SECONDS_PER_MINUTE
        period = int(at.timestamp()) // interval
        if self.period is None or period != self.period:
            self.period = period
            self.location = None
            self.source = C.LOCATION_SOURCE_MANUAL
            probe = self.probe or host_answers
            for host, location in C.LOCATION_HOSTS:
                if probe(host):
                    self.location = location
                    self.source = host
                    break

        latest = RigLocation.objects.order_by("-valid_from", "-id").first()
        current = latest.location if latest is not None else C.PT_LOCATION_DEFAULT
        current_source = latest.source if latest is not None else C.LOCATION_SOURCE_MANUAL
        if self.location is not None:
            location, source = self.location, self.source
        else:
            # neither answers: keep the location in force, which the buttons can change
            location, source = current, C.LOCATION_SOURCE_MANUAL
        if location != current or source != current_source:
            since = at
            if latest is not None and latest.valid_from > since:
                since = latest.valid_from
            RigLocation.objects.create(location=location, source=source, valid_from=since)
        return location


def describe(location, source):
    """Plain words for the light panel."""
    found = C.LOCATION_SOURCE_FOUND.get(source)
    label = C.PT_LOCATION_LABELS[location]
    return "%s (%s)" % (label, found if found else "Manual")
