"""Push from PatchMon: receive its webhook and pass the events on.

PatchMon signs each request with HMAC-SHA256 over the raw body when a
signing secret is set (``X-PatchMon-Signature: sha256=<hex>``); requests
without a valid signature are refused. Events only fire event entities and
read the affected hosts again soon after. Sensor states still come from
polling alone, so a lost or late event never leaves a wrong state behind.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import CONF_WEBHOOK_SECRET, DOMAIN

if TYPE_CHECKING:
    from . import PatchMonConfigEntry
    from .coordinator import PatchMonCoordinator

_LOGGER = logging.getLogger(__name__)

SIGNATURE_HEADER: Final = "X-PatchMon-Signature"
SIGNATURE_PREFIX: Final = "sha256="
# PatchMon has to run in the same network as Home Assistant.
LOCAL_ONLY: Final = True
# PatchMon's bodies are a few KiB; anything far larger is not from PatchMon.
MAX_BODY: Final = 64 * 1024
# Host events arriving within this time lead to one read.
REFRESH_DELAY: Final = 5  # seconds
MAX_ATTRIBUTE_LENGTH: Final = 1024

# Event types of PatchMon 2.1.8 that concern one host (``metadata.host_id``).
HOST_EVENT_TYPES: Final = [
    "host_down",
    "host_recovered",
    "host_security_updates_exceeded",
    "host_security_updates_resolved",
    "host_pending_updates_exceeded",
    "host_pending_updates_resolved",
    "patch_run_started",
    "patch_run_completed",
    "patch_run_failed",
    "patch_run_cancelled",
    "patch_run_approved",
    "patch_reboot_required",
    "container_started",
    "container_stopped",
    "container_image_update_available",
    "compliance_scan_completed",
    "compliance_scan_failed",
    "ssh_session_started",
    "rdp_session_started",
]
# Events of the server as a whole. A new host has no device yet, a deleted
# one no longer has one, so both go here too.
SERVER_EVENT_TYPES: Final = [
    "host_enrolled",
    "host_deleted",
    "server_update",
    "agent_update",
    "user_login",
    "user_login_failed",
    "account_locked",
    "sso_fallback_login",
    "sso_fallback_refused",
    "user_created",
    "user_role_changed",
    "user_tfa_disabled",
    "test",
]
# These change which hosts exist: read the whole list and every host.
FULL_REFRESH_EVENTS: Final = frozenset({"host_enrolled", "host_deleted"})
# Fields of ``metadata`` passed on as attributes, when PatchMon sends them.
METADATA_ATTRIBUTES: Final = ("container_name", "image_name")


def event_signal(entry_id: str, target: str) -> str:
    """Dispatcher signal for the event entity of a host or of the server."""
    return f"{DOMAIN}_{entry_id}_event_{target}"


SERVER_TARGET: Final = "server"


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return value[:MAX_ATTRIBUTE_LENGTH]


@dataclass(slots=True)
class LastEvent:
    """Type and arrival time of the newest accepted event (for diagnostics)."""

    event_type: str
    received_at: datetime


class PatchMonPush:
    """The webhook of one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PatchMonConfigEntry,
        coordinator: PatchMonCoordinator,
    ) -> None:
        """Prepare; ``async_start`` registers the webhook."""
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self.webhook_id: str = entry.data[CONF_WEBHOOK_ID]
        self.received = 0
        self.rejected = 0
        self.last_event: LastEvent | None = None
        # Warn about a refused request once, until a valid one arrives.
        self._warned = False
        self._pending: set[str] = set()
        self._refresh_all = False
        self._debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=REFRESH_DELAY,
            immediate=False,
            function=self._async_refresh,
        )

    @callback
    def async_start(self) -> None:
        """Register the webhook, reachable from the local network only."""
        webhook.async_register(
            self._hass,
            DOMAIN,
            self._entry.title,
            self.webhook_id,
            self._async_handle,
            local_only=LOCAL_ONLY,
            allowed_methods=["POST"],
        )

    @callback
    def async_stop(self) -> None:
        """Unregister the webhook and drop a pending read."""
        webhook.async_unregister(self._hass, self.webhook_id)
        self._debouncer.async_shutdown()

    async def _async_handle(
        self, hass: HomeAssistant, webhook_id: str, request: web.Request
    ) -> web.Response:
        """Check one request from PatchMon and pass its event on."""
        body = bytearray()
        async for chunk in request.content.iter_chunked(8192):
            body += chunk
            if len(body) > MAX_BODY:
                _LOGGER.debug(
                    "Refused a webhook request larger than %d bytes", MAX_BODY
                )
                return web.Response(status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)

        if not self._signature_ok(request.headers.get(SIGNATURE_HEADER), bytes(body)):
            self.rejected += 1
            log = _LOGGER.debug if self._warned else _LOGGER.warning
            # Without the entry title: it contains the server address.
            log(
                "Refused a webhook request without a valid signature; "
                "check the signing secret of the destination in PatchMon"
            )
            self._warned = True
            return web.Response(status=HTTPStatus.UNAUTHORIZED)
        self._warned = False

        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not isinstance(
            event_type := payload.get("event_type"), str
        ):
            _LOGGER.debug("Refused a webhook request that is not a PatchMon event")
            return web.Response(status=HTTPStatus.BAD_REQUEST)

        self._async_dispatch(event_type, payload)
        # Also for events that are ignored: PatchMon retries anything else.
        return web.Response(status=HTTPStatus.OK)

    def _signature_ok(self, header: str | None, body: bytes) -> bool:
        if not header or not header.startswith(SIGNATURE_PREFIX):
            return False
        secret: str = self._entry.data[CONF_WEBHOOK_SECRET]
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(header.removeprefix(SIGNATURE_PREFIX), expected)

    @callback
    def _async_dispatch(self, event_type: str, payload: dict[str, Any]) -> None:
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        if event_type in SERVER_EVENT_TYPES:
            target = SERVER_TARGET
            name = "the server"
        elif event_type in HOST_EVENT_TYPES:
            host_id = metadata.get("host_id")
            host = (
                self._coordinator.data.hosts.get(host_id)
                if isinstance(host_id, str)
                else None
            )
            if host is None:
                _LOGGER.debug(
                    "Ignoring PatchMon event %s for a host this entry does not list",
                    event_type,
                )
                return
            target, name = host.id, host.friendly_name
        else:
            _LOGGER.debug("Ignoring PatchMon event of unknown type %s", event_type)
            return

        self.received += 1
        self.last_event = LastEvent(event_type, dt_util.utcnow())
        _LOGGER.debug("PatchMon event %s for %s", event_type, name)
        attributes: dict[str, Any] = {
            key: _text(payload.get(key)) for key in ("severity", "title", "message")
        }
        for key in METADATA_ATTRIBUTES:
            if (value := _text(metadata.get(key))) is not None:
                attributes[key] = value
        async_dispatcher_send(
            self._hass,
            event_signal(self._entry.entry_id, target),
            event_type,
            attributes,
        )

        if event_type in FULL_REFRESH_EVENTS:
            self._refresh_all = True
        elif target != SERVER_TARGET:
            self._pending.add(target)
        else:
            return
        self._debouncer.async_schedule_call()

    async def _async_refresh(self) -> None:
        """Read the hosts the events were about (all after enrol or delete)."""
        hosts = None if self._refresh_all else self._pending
        self._refresh_all, self._pending = False, set()
        try:
            await self._coordinator.async_refresh_now(hosts, reason="PatchMon event")
        except HomeAssistantError as err:
            _LOGGER.debug("Reading PatchMon after an event failed: %s", err)
