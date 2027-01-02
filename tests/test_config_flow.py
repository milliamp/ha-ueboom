"""Config flow tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pyueboom import CharacteristicMissingError, UEBoomConnectionError

from .conftest import ADAPTER, ADDRESS, DOMAIN, make_service_info


async def test_bluetooth_discovery(hass: HomeAssistant, mock_gatt: dict[str, AsyncMock]) -> None:
    """A discovered speaker is confirmed and added."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"

    with patch("custom_components.ueboom.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "My BOOM"
    assert result["data"] == {CONF_ADDRESS: ADDRESS}
    assert result["result"].unique_id == ADDRESS


async def test_bluetooth_discovery_not_ueboom(hass: HomeAssistant) -> None:
    """Other company-0x0003 devices are rejected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(manufacturer_data=b"\x01\x10"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_bluetooth_discovery_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """A configured speaker is not offered again."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_step(hass: HomeAssistant, mock_gatt: dict[str, AsyncMock]) -> None:
    """The user can pick a speaker that is advertising."""
    with patch(
        "custom_components.ueboom.config_flow.async_discovered_service_info",
        return_value=[make_service_info()],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch("custom_components.ueboom.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "My BOOM"


async def test_user_step_no_devices(hass: HomeAssistant) -> None:
    """Abort when nothing suitable is advertising."""
    with patch(
        "custom_components.ueboom.config_flow.async_discovered_service_info",
        return_value=[],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


ERRORS = pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (UEBoomConnectionError("out of range"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (RuntimeError("bug"), "unknown"),
    ],
)


async def _start_discovery(hass: HomeAssistant, **kwargs: Any) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(**kwargs),
    )


async def _start_user(hass: HomeAssistant) -> ConfigFlowResult:
    with patch(
        "custom_components.ueboom.config_flow.async_discovered_service_info",
        return_value=[make_service_info()],
    ):
        return await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )


async def _submit(
    hass: HomeAssistant, result: ConfigFlowResult, user_input: dict[str, Any]
) -> ConfigFlowResult:
    with patch("custom_components.ueboom.async_setup_entry", return_value=True):
        return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


@ERRORS
async def test_bluetooth_error_recovery(
    hass: HomeAssistant, mock_gatt: dict[str, AsyncMock], side_effect: Exception, error: str
) -> None:
    """A failed connection test shows an error, and a retry can succeed."""
    result = await _start_discovery(hass)
    mock_gatt["update"].side_effect = side_effect
    result = await _submit(hass, result, {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    assert result["errors"] == {"base": error}

    mock_gatt["update"].side_effect = None
    result = await _submit(hass, result, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS}


@ERRORS
async def test_user_error_recovery(
    hass: HomeAssistant, mock_gatt: dict[str, AsyncMock], side_effect: Exception, error: str
) -> None:
    """The speaker list comes back with an error, and a retry can succeed."""
    result = await _start_user(hass)
    mock_gatt["update"].side_effect = side_effect
    result = await _submit(hass, result, {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}

    mock_gatt["update"].side_effect = None
    result = await _submit(hass, result, {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == ADDRESS


async def test_speaker_without_state_characteristic(
    hass: HomeAssistant, mock_gatt: dict[str, AsyncMock]
) -> None:
    """A speaker we can reach but not control is refused in both flows."""
    mock_gatt["update"].side_effect = CharacteristicMissingError("state")
    result = await _submit(hass, await _start_user(hass), {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"

    result = await _submit(hass, await _start_discovery(hass), {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_user_step_hides_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """A configured speaker is not listed."""
    config_entry.add_to_hass(hass)
    result = await _start_user(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_user_step_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_gatt: dict[str, AsyncMock]
) -> None:
    """A speaker that was added while the form was open is rejected."""
    result = await _start_user(hass)
    config_entry.add_to_hass(hass)
    result = await _submit(hass, result, {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_gatt["update"].assert_not_awaited()


async def test_user_step_replaces_discovery(
    hass: HomeAssistant, mock_gatt: dict[str, AsyncMock]
) -> None:
    """Adding a discovered speaker by hand ends its discovery flow."""
    await _start_discovery(hass)
    result = await _submit(hass, await _start_user(hass), {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_unnamed_speaker_gets_default_title(
    hass: HomeAssistant, mock_gatt: dict[str, AsyncMock]
) -> None:
    """BlueZ reports the address as the name when it has none."""
    result = await _start_discovery(hass, name=ADDRESS.replace(":", "-"))
    result = await _submit(hass, result, {})
    assert result["title"] == "UE BOOM"


@pytest.mark.parametrize(
    ("details", "adapter"),
    [({"path": "/org/bluez/hci0/dev_C0_28_8D_00_11_22"}, ADAPTER), ({"source": "proxy"}, None)],
)
async def test_connection_test_adapter(
    hass: HomeAssistant, details: dict[str, str], adapter: str | None
) -> None:
    """Connect from the local adapter that saw the speaker, or via the proxy."""
    result = await _start_discovery(hass)
    info = make_service_info()
    info.device.details = details
    with (
        patch("custom_components.ueboom.config_flow.async_last_service_info", return_value=info),
        patch("custom_components.ueboom.config_flow.UEBoom") as boom,
    ):
        boom.return_value.update = AsyncMock()
        result = await _submit(hass, result, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    boom.assert_called_once_with(info.device, adapter_address=adapter)
