"""Push coordinator for UE BOOM speakers, fed by Bluetooth advertisements."""

from __future__ import annotations

from datetime import datetime
import logging

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.passive_update_coordinator import (
    PassiveBluetoothDataUpdateCoordinator,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from pyueboom import UEBoom, UEBoomError, UEBoomState, bluez

from .const import DOMAIN, PENDING_POWER_TIMEOUT

_LOGGER = logging.getLogger(__name__)

type UEBoomConfigEntry = ConfigEntry[UEBoomCoordinator]


class UEBoomCoordinator(PassiveBluetoothDataUpdateCoordinator):
    """Track a speaker's power state and battery from its advertisements."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: UEBoomConfigEntry,
        boom: UEBoom,
        adapter: str | None = None,
    ) -> None:
        """Initialize the coordinator.

        ``adapter`` is the local BlueZ adapter (``hciN``) that sees the speaker,
        or None when it's only reachable through a proxy.
        """
        super().__init__(
            hass,
            _LOGGER,
            boom.address,
            bluetooth.BluetoothScanningMode.PASSIVE,
            connectable=True,
        )
        self.entry = entry
        self.boom = boom
        self.adapter = adapter
        self.gatt_state: UEBoomState | None = None
        self._pending_on: bool | None = None
        self._cancel_pending_timeout: CALLBACK_TYPE | None = None
        self._unavailable_logged = False
        entry.async_on_unload(self._async_clear_pending)

    @property
    def is_on(self) -> bool | None:
        """Return the power state, preferring a just-sent command until confirmed."""
        if self._pending_on is not None:
            return self._pending_on
        return self.boom.is_on

    @callback
    def _async_clear_pending(self) -> None:
        """Stop waiting for the speaker to confirm a command."""
        self._pending_on = None
        if self._cancel_pending_timeout is not None:
            self._cancel_pending_timeout()
            self._cancel_pending_timeout = None

    @callback
    def _async_pending_timed_out(self, _now: datetime) -> None:
        """Go back to the advertised state: the speaker ignored the command.

        Repeated advertisements don't reach us, so nothing else would correct it.
        """
        _LOGGER.debug("%s: power command was not confirmed", self.address)
        self._cancel_pending_timeout = None
        self._pending_on = None
        self.async_update_listeners()

    @callback
    def _async_handle_unavailable(self, service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        """Log once that the speaker is gone, then notify entities."""
        if not self._unavailable_logged:
            _LOGGER.info("%s (%s) is unavailable", self.entry.title, self.address)
            self._unavailable_logged = True
        super()._async_handle_unavailable(service_info)

    @callback
    def _async_handle_bluetooth_event(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        """Decode the advertisement, then notify entities."""
        if self._unavailable_logged:
            _LOGGER.info("%s (%s) is available again", self.entry.title, self.address)
            self._unavailable_logged = False
        self.boom.set_ble_device_and_advertisement_data(
            service_info.device, service_info.advertisement
        )
        if self._pending_on is not None and self.boom.is_on == self._pending_on:
            self._async_clear_pending()
        super()._async_handle_bluetooth_event(service_info, change)

    async def async_refresh_device_info(self) -> None:
        """Best-effort GATT read of name, firmware and serial number."""
        try:
            self.gatt_state = await self.boom.update()
        except UEBoomError as err:
            _LOGGER.debug("%s: could not read device info: %s", self.boom.address, err)

    async def async_set_power(self, on: bool) -> None:
        """Send a power command to the speaker.

        Turning on a speaker that is already on but has no audio connection
        (e.g. after the host's audio server restarted) asks this host's BlueZ
        to reconnect the audio instead; the speaker ignores a power-on then.
        """
        try:
            if on and self.boom.is_on and self.boom.audio_connected is False and self.adapter:
                await bluez.connect_audio(self.boom.address, self.adapter)
            elif on:
                await self.boom.power_on()
            else:
                await self.boom.power_off()
        except UEBoomError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="power_failed",
                translation_placeholders={"name": self.entry.title, "error": str(err)},
            ) from err
        self._async_clear_pending()
        self._pending_on = on
        self._cancel_pending_timeout = async_call_later(
            self.hass, PENDING_POWER_TIMEOUT, self._async_pending_timed_out
        )
        self.async_update_listeners()
