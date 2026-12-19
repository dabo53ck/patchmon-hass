"""Event entities: what PatchMon pushes, per host and for the server.

They exist only while push is switched on in the options.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PatchMonConfigEntry
from .const import DOMAIN
from .entity import async_add_host_entities
from .push import HOST_EVENT_TYPES, SERVER_EVENT_TYPES, SERVER_TARGET, event_signal

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PatchMonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the server event entity and one per (new) host, if push is on."""
    if entry.runtime_data.push is None:
        return
    entry_id = entry.entry_id
    async_add_entities(
        [
            PatchMonEventEntity(
                entry_id, entry_id, SERVER_TARGET, "server_event", SERVER_EVENT_TYPES
            )
        ]
    )
    async_add_host_entities(
        entry,
        async_add_entities,
        lambda host_id: [
            PatchMonEventEntity(
                entry_id, host_id, host_id, "host_event", HOST_EVENT_TYPES
            )
        ],
    )


class PatchMonEventEntity(EventEntity):
    """Fires when PatchMon pushes an event for its device.

    Independent of polling, so events also arrive while PatchMon cannot be
    read.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry_id: str,
        device_ident: str,
        target: str,
        key: str,
        event_types: list[str],
    ) -> None:
        """Bind to the device ``device_ident`` and its dispatcher signal."""
        self._signal = event_signal(entry_id, target)
        self._attr_translation_key = key
        self._attr_unique_id = f"{device_ident}_event"
        self._attr_event_types = event_types
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device_ident)})

    async def async_added_to_hass(self) -> None:
        """Listen for events of this device."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._signal, self._async_event)
        )

    @callback
    def _async_event(self, event_type: str, attributes: dict[str, Any]) -> None:
        self._trigger_event(event_type, attributes)
        self.async_write_ha_state()
