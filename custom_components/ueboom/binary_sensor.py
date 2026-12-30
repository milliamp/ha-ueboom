"""Binary sensors for UE BOOM speakers: audio connection and external power."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import UNPLUGGED_DELAY
from .coordinator import UEBoomConfigEntry, UEBoomCoordinator
from .entity import UEBoomEntity

PARALLEL_UPDATES = 0

AUDIO_CONNECTED = BinarySensorEntityDescription(
    key="audio_connected",
    translation_key="audio_connected",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)

PLUGGED_IN = BinarySensorEntityDescription(
    key="plugged_in",
    translation_key="plugged_in",
    device_class=BinarySensorDeviceClass.PLUG,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UEBoomConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            UEBoomAudioConnected(coordinator, AUDIO_CONNECTED),
            UEBoomPluggedIn(coordinator, PLUGGED_IN),
        ]
    )


class UEBoomAudioConnected(UEBoomEntity, BinarySensorEntity):
    """On while the speaker has an audio (A2DP) connection to some host."""

    @property
    def is_on(self) -> bool | None:
        """Return True if audio is connected."""
        return self.coordinator.boom.audio_connected


class UEBoomPluggedIn(UEBoomEntity, BinarySensorEntity):
    """On while the speaker is on external (USB) power.

    With a full battery on the charger the speaker clears its external power
    flag for about a second every few seconds, so "unplugged" only counts once
    the flag has stayed clear for UNPLUGGED_DELAY seconds.
    """

    _cancel_off: CALLBACK_TYPE | None = None

    def __init__(
        self, coordinator: UEBoomCoordinator, description: BinarySensorEntityDescription
    ) -> None:
        """Initialize the sensor from the last advertisement."""
        super().__init__(coordinator, description)
        self._attr_is_on = coordinator.boom.external_power

    async def async_added_to_hass(self) -> None:
        """Cancel a pending "unplugged" when the entity goes away."""
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_pending_off)

    @callback
    def _handle_coordinator_update(self) -> None:
        powered = self.coordinator.boom.external_power
        if powered is False and self._attr_is_on:
            if self._cancel_off is None:
                self._cancel_off = async_call_later(
                    self.hass, UNPLUGGED_DELAY, self._async_unplugged
                )
        else:
            self._cancel_pending_off()
            self._attr_is_on = powered
        super()._handle_coordinator_update()

    @callback
    def _async_unplugged(self, _now: datetime) -> None:
        self._cancel_off = None
        self._attr_is_on = False
        self.async_write_ha_state()

    @callback
    def _cancel_pending_off(self) -> None:
        if self._cancel_off is not None:
            self._cancel_off()
            self._cancel_off = None
