"""Config flow for UE BOOM."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from pyueboom import CharacteristicMissingError, UEBoom, UEBoomAdvertisement, UEBoomError
from pyueboom.transport import bluez_adapter

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

DEFAULT_NAME = "UE BOOM"


def _is_ueboom(info: BluetoothServiceInfoBleak) -> bool:
    return UEBoomAdvertisement.from_manufacturer_data(info.manufacturer_data) is not None


def _title(info: BluetoothServiceInfoBleak) -> str:
    name = info.name
    return name if name and name.replace("-", ":").upper() != info.address.upper() else DEFAULT_NAME


class UEBoomConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for UE BOOM."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    async def _async_test_connection(self, info: BluetoothServiceInfoBleak) -> str | None:
        """Read the speaker's state; return an error key if that fails."""
        # The form may have been open for a while: prefer the newest sighting.
        info = async_last_service_info(self.hass, info.address, connectable=True) or info
        local = bluez_adapter(info.device) is not None
        boom = UEBoom(info.device, adapter_address=info.source if local else None)
        try:
            await boom.update()
        except CharacteristicMissingError:
            return "not_supported"
        except (UEBoomError, TimeoutError) as err:
            _LOGGER.debug("%s: connection test failed: %s", info.address, err)
            return "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while connecting to %s", info.address)
            return "unknown"
        return None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a speaker found by Bluetooth discovery."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if not _is_ueboom(discovery_info):
            return self.async_abort(reason="not_supported")
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm adding a discovered speaker."""
        assert self._discovery is not None
        title = _title(self._discovery)
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._async_test_connection(self._discovery)
            if error is None:
                return self.async_create_entry(
                    title=title, data={CONF_ADDRESS: self._discovery.address}
                )
            if error == "not_supported":
                return self.async_abort(reason=error)
            errors["base"] = error
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": title},
            errors=errors,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a speaker from those currently advertising."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            info = self._discovered[address]
            error = await self._async_test_connection(info)
            if error is None:
                return self.async_create_entry(title=_title(info), data={CONF_ADDRESS: address})
            if error == "not_supported":
                return self.async_abort(reason=error)
            errors["base"] = error

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=True):
            if info.address not in configured and _is_ueboom(info):
                self._discovered[info.address] = info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {
                            addr: f"{_title(info)} ({addr})"
                            for addr, info in self._discovered.items()
                        }
                    )
                }
            ),
            errors=errors,
        )
