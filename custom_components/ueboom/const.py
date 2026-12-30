"""Constants for the UE BOOM integration."""

from __future__ import annotations

DOMAIN = "ueboom"
MANUFACTURER = "Ultimate Ears"

#: Keep showing the commanded power state this long while waiting for the
#: speaker's advertisement to confirm it.
PENDING_POWER_TIMEOUT = 30.0

#: The external power flag must stay clear this long before "Plugged in" turns
#: off: on a full battery the speaker clears it for ~1 s every 4-11 s.
UNPLUGGED_DELAY = 10.0
