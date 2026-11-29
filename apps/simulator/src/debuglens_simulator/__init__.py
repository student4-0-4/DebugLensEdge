"""Simulated IoT devices for DebugLens Edge.

``debuglens-simulator run`` runs a fleet of simulated devices that send
telemetry, logs, and security events to a DebugLens API with the SDK, exactly
as real devices do: heartbeats, temperature, CPU and memory, network outages
and reconnects, application failures, failed logins, firmware updates, and
abnormal readings. Everything the devices report follows from a seed, so a
run can be repeated; every event carries the attribute ``simulated = true``.

``debuglens-simulator story`` sends the events of one realistic incident, and
``debuglens-simulator register`` registers the simulated devices on the API
host. The simulator reaches the API over HTTP only, like a device.
"""

from typing import Final

__version__: Final = "0.1.0"
