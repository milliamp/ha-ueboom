"""Setup, entity and service tests."""

from __future__ import annotations

from datetime import timedelta
import logging
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.bluetooth import async_address_present
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pyueboom import UEBoomConnectionError

from .bluetooth_helpers import inject_bluetooth_service_info
from .conftest import ADAPTER, ADDRESS, ADV_ON, ADV_ON_PLUGGED_IN, ADV_STANDBY, make_service_info

SWITCH = "switch.my_boom_power"
BATTERY = "sensor.my_boom_battery"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    inject_bluetooth_service_info(hass, make_service_info())
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_and_entities(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Entities reflect the advertisement and the device gets GATT info."""
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SWITCH).state == STATE_ON
    assert hass.states.get(BATTERY).state == "100"

    device = dr.async_get(hass).async_get_device_by_connection(
        (dr.CONNECTION_BLUETOOTH, ADDRESS), config_entry.entry_id
    )
    assert device is not None
    assert device.sw_version == "1.1.0.24"
    assert device.serial_number == "0000AB000XY0"
    assert device.manufacturer == "Ultimate Ears"

    # A standby advertisement flips the switch.
    inject_bluetooth_service_info(hass, make_service_info(manufacturer_data=ADV_STANDBY))
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_OFF

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_local_adapter_used_as_host(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """The adapter that sees the speaker becomes the audio host."""
    await _setup(hass, config_entry)
    boom = config_entry.runtime_data.boom
    assert boom.host_mac == ADAPTER
    assert boom.adapter_address == ADAPTER


async def test_not_ready_when_not_seen(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Setup retries until the speaker is seen."""
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_gatt_info_failure_is_not_fatal(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Device info is optional."""
    mock_gatt["update"].side_effect = UEBoomConnectionError("nope")
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SWITCH).state == STATE_ON


async def test_turn_off_and_on(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Commands go to the speaker; state is optimistic until confirmed."""
    await _setup(hass, config_entry)

    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    mock_gatt["power_off"].assert_awaited_once()
    assert hass.states.get(SWITCH).state == STATE_OFF

    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    mock_gatt["power_on"].assert_awaited_once()
    assert hass.states.get(SWITCH).state == STATE_ON


async def test_power_failure_raises(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """A failed command surfaces a translated error."""
    await _setup(hass, config_entry)
    mock_gatt["power_off"].side_effect = UEBoomConnectionError("out of range")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True
        )
    assert err.value.translation_key == "power_failed"
    assert hass.states.get(SWITCH).state == STATE_ON


AUDIO = "binary_sensor.my_boom_audio_connected"
ADV_ON_NOT_CONNECTED = bytes.fromhex("011064002002000000000000c0288d00112228")


async def test_audio_connected_sensor(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """The connectivity sensor follows the advertisement's audio bit."""
    await _setup(hass, config_entry)
    assert hass.states.get(AUDIO).state == STATE_ON

    inject_bluetooth_service_info(hass, make_service_info(manufacturer_data=ADV_ON_NOT_CONNECTED))
    await hass.async_block_till_done()
    assert hass.states.get(AUDIO).state == STATE_OFF
    assert hass.states.get(SWITCH).state == STATE_ON


async def test_turn_on_reconnects_audio_when_already_on(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """On but not connected: ask BlueZ to reconnect instead of a power-on."""
    await _setup(hass, config_entry)
    inject_bluetooth_service_info(hass, make_service_info(manufacturer_data=ADV_ON_NOT_CONNECTED))
    await hass.async_block_till_done()

    with patch("pyueboom.bluez.connect_audio", AsyncMock()) as connect:
        await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    connect.assert_awaited_once_with(ADDRESS, "hci0")
    mock_gatt["power_on"].assert_not_awaited()


async def test_turn_on_from_standby_powers_on(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """From standby it's a BLE power-on."""
    await _setup(hass, config_entry)
    inject_bluetooth_service_info(hass, make_service_info(manufacturer_data=ADV_STANDBY))
    await hass.async_block_till_done()

    with patch("pyueboom.bluez.connect_audio", AsyncMock()) as connect:
        await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    mock_gatt["power_on"].assert_awaited_once()
    connect.assert_not_awaited()


PLUGGED_IN = "binary_sensor.my_boom_plugged_in"


async def _advertise(hass: HomeAssistant, data: bytes) -> None:
    inject_bluetooth_service_info(hass, make_service_info(manufacturer_data=data))
    await hass.async_block_till_done()


async def test_battery_ignores_external_power_flag(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Byte 2 = 0xE4 on the charger is 100 %, not 228 %."""
    await _setup(hass, config_entry)
    await _advertise(hass, ADV_ON_PLUGGED_IN)
    assert hass.states.get(BATTERY).state == "100"


async def test_plugged_in_debounced(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Plugged in turns on at once and off only after the flag stays clear."""
    await _setup(hass, config_entry)
    assert hass.states.get(PLUGGED_IN).state == STATE_OFF

    await _advertise(hass, ADV_ON_PLUGGED_IN)
    assert hass.states.get(PLUGGED_IN).state == STATE_ON

    # A full battery on the charger: the flag clears for ~1 s, then returns.
    await _advertise(hass, ADV_ON)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert hass.states.get(PLUGGED_IN).state == STATE_ON
    await _advertise(hass, ADV_ON_PLUGGED_IN)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert hass.states.get(PLUGGED_IN).state == STATE_ON

    # Unplugged: off once the flag has been clear for 10 s.
    await _advertise(hass, ADV_ON)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=9))
    await hass.async_block_till_done()
    assert hass.states.get(PLUGGED_IN).state == STATE_ON
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert hass.states.get(PLUGGED_IN).state == STATE_OFF


async def test_command_confirmed_by_advertisement(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Once the speaker confirms a command, later changes show at once."""
    await _setup(hass, config_entry)
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)

    # Still advertising the old state: keep showing the command.
    await _advertise(hass, ADV_ON_PLUGGED_IN)
    assert hass.states.get(SWITCH).state == STATE_OFF

    await _advertise(hass, ADV_STANDBY)
    assert hass.states.get(SWITCH).state == STATE_OFF

    # Switched on with its own button, well within the pending timeout.
    await _advertise(hass, ADV_ON)
    assert hass.states.get(SWITCH).state == STATE_ON


async def test_unconfirmed_command_expires(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """A command the speaker never confirms gives way to what it advertises."""
    await _setup(hass, config_entry)
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == STATE_OFF

    # The speaker keeps sending the same advertisement, which HA skips, so
    # nothing but the timeout can correct the switch.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=29))
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_OFF
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_ON


async def test_new_command_restarts_timeout(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Only the newest command's timeout counts, and unloading cancels it."""
    await _setup(hass, config_entry)
    for service in ("turn_off", "turn_on", "turn_off"):
        await hass.services.async_call("switch", service, {ATTR_ENTITY_ID: SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == STATE_OFF

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE


async def test_unavailable_logged_once(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_gatt: dict[str, AsyncMock],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Losing the speaker and getting it back are each logged once."""
    caplog.set_level(logging.INFO, logger="custom_components.ueboom")
    await _setup(hass, config_entry)
    gone = f"My BOOM ({ADDRESS}) is unavailable"
    back = f"My BOOM ({ADDRESS}) is available again"
    assert gone not in caplog.text

    # No scanner lists the speaker, so the next checks drop it.
    for minutes in (10, 20):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
        await hass.async_block_till_done()
    assert not async_address_present(hass, ADDRESS)
    for entity_id in (SWITCH, BATTERY, AUDIO, PLUGGED_IN):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    assert caplog.text.count(gone) == 1
    assert back not in caplog.text

    await _advertise(hass, ADV_ON)
    await _advertise(hass, ADV_STANDBY)
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert caplog.text.count(gone) == 1
    assert caplog.text.count(back) == 1
