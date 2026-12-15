"""Tests for push from PatchMon (webhook and event entities)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import timedelta
from http import HTTPStatus
from typing import Any

import pytest
from homeassistant.const import CONF_WEBHOOK_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.patchmon_hass.const import (
    CONF_PUSH_ENABLED,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
)

from .conftest import (
    API,
    DETAIL_PARTS,
    ENTRY_DATA,
    URL,
    host_id,
    load_fixture,
    mock_details,
    setup_entry,
)
from .ha_testing import (
    AiohttpClientMocker,
    ClientSessionGenerator,
    MockConfigEntry,
    async_fire_time_changed,
)

WEBHOOK_ID = "0123456789abcdef" * 4
SECRET = "test-signing-secret"
PATH = f"/api/webhook/{WEBHOOK_ID}"


@pytest.fixture
def push_entry() -> MockConfigEntry:
    """An entry with push switched on."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="PatchMon (patchmon.example)",
        unique_id=URL,
        data={**ENTRY_DATA, CONF_WEBHOOK_ID: WEBHOOK_ID, CONF_WEBHOOK_SECRET: SECRET},
        options={CONF_PUSH_ENABLED: True},
    )


def _body(event_type: str, host: int | None = 1, **extra: Any) -> bytes:
    """A generic PatchMon webhook body as PatchMon 2.1.8 sends it."""
    metadata: dict[str, Any] = {"app_link": "http://patchmon.example:3000/"}
    if host is not None:
        metadata |= {"host_id": host_id(host), "host_name": f"Host 0{host}"}
    metadata |= extra
    return json.dumps(
        {
            "event_type": event_type,
            "severity": "critical",
            "title": f"{event_type} title",
            "message": f"{event_type} message",
            "reference": {"type": "alert", "id": "alert-1"},
            "metadata": metadata,
            "text": "plain text",
            "app_link": "http://patchmon.example:3000/",
        }
    ).encode()


def _push_logs(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    """Messages of the push module at ``level``."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.endswith(".push") and record.levelno == level
    ]


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _post(
    hass_client_no_auth: ClientSessionGenerator,
    body: bytes,
    signature: str | None = "auto",
) -> HTTPStatus:
    client = await hass_client_no_auth()
    headers = {"Content-Type": "application/json"}
    if signature == "auto":
        signature = _sign(body)
    if signature is not None:
        headers["X-PatchMon-Signature"] = signature
    resp = await client.post(PATH, data=body, headers=headers)
    return HTTPStatus(resp.status)


async def test_host_event(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """A signed host event fires the event entity of that host."""
    await setup_entry(hass, push_entry)
    assert hass.states.get("event.host_02_event").state == STATE_UNKNOWN

    body = _body("container_stopped", 2, container_name="web", image_name="nginx")
    assert await _post(hass_client_no_auth, body) == HTTPStatus.OK
    await hass.async_block_till_done()

    state = hass.states.get("event.host_02_event")
    assert state.state != STATE_UNKNOWN
    assert state.attributes["event_type"] == "container_stopped"
    assert state.attributes["severity"] == "critical"
    assert state.attributes["title"] == "container_stopped title"
    assert state.attributes["message"] == "container_stopped message"
    assert state.attributes["container_name"] == "web"
    assert state.attributes["image_name"] == "nginx"
    assert "app_link" not in state.attributes
    assert hass.states.get("event.host_01_event").state == STATE_UNKNOWN
    assert hass.states.get("event.patchmon_event").state == STATE_UNKNOWN


async def test_server_events(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """The test button and server-wide events go to the server device."""
    await setup_entry(hass, push_entry)

    test_body = json.dumps(
        {
            "event_type": "test",
            "severity": "informational",
            "title": "PatchMon test notification",
            "message": "This is a test.",
            "reference": {"type": "test", "id": ""},
            "metadata": {"source": "manual_test"},
            "text": "PatchMon test notification",
        }
    ).encode()
    assert await _post(hass_client_no_auth, test_body) == HTTPStatus.OK
    await hass.async_block_till_done()

    state = hass.states.get("event.patchmon_event")
    assert state.attributes["event_type"] == "test"
    assert state.attributes["title"] == "PatchMon test notification"
    assert "container_name" not in state.attributes

    # host_enrolled carries a host ID, but the host is not known yet.
    assert await _post(hass_client_no_auth, _body("host_enrolled", 1)) == HTTPStatus.OK
    await hass.async_block_till_done()
    assert hass.states.get("event.patchmon_event").attributes["event_type"] == (
        "host_enrolled"
    )
    assert hass.states.get("event.host_01_event").state == STATE_UNKNOWN


@pytest.mark.parametrize(
    "signature",
    [None, "sha256=" + "0" * 64, "md5=abc", _sign(b"other body")],
    ids=["missing", "wrong", "other-scheme", "other-body"],
)
async def test_bad_signature(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
    caplog: pytest.LogCaptureFixture,
    signature: str | None,
) -> None:
    """Unsigned or wrongly signed requests are refused and do nothing."""
    await setup_entry(hass, push_entry)

    body = _body("host_down", 1)
    assert await _post(hass_client_no_auth, body, signature) == (
        HTTPStatus.UNAUTHORIZED
    )
    assert await _post(hass_client_no_auth, body, signature) == (
        HTTPStatus.UNAUTHORIZED
    )
    await hass.async_block_till_done()

    assert hass.states.get("event.host_01_event").state == STATE_UNKNOWN
    warnings = _push_logs(caplog, logging.WARNING)
    assert len(warnings) == 1
    assert "signature" in warnings[0]
    # The warning shows neither the server address (in the entry title) nor the secret.
    assert "patchmon.example" not in warnings[0]
    assert SECRET not in caplog.text
    assert push_entry.runtime_data.push is not None
    assert push_entry.runtime_data.push.rejected == 2


async def test_warning_again_after_good_request(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A good request in between makes the next rejection warn again."""
    await setup_entry(hass, push_entry)
    body = _body("host_down", 1)

    await _post(hass_client_no_auth, body, None)
    await _post(hass_client_no_auth, body)
    await _post(hass_client_no_auth, body, None)

    assert len(_push_logs(caplog, logging.WARNING)) == 2


async def test_new_secret_takes_effect_without_reload(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """The secret is read per request, so a new one applies at once."""
    await setup_entry(hass, push_entry)
    hass.config_entries.async_update_entry(
        push_entry, data={**push_entry.data, CONF_WEBHOOK_SECRET: "new-secret"}
    )
    body = _body("host_down", 1)

    assert await _post(hass_client_no_auth, body) == HTTPStatus.UNAUTHORIZED
    assert await _post(hass_client_no_auth, body, _sign(body, "new-secret")) == (
        HTTPStatus.OK
    )


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"x" * (64 * 1024 + 1), HTTPStatus.REQUEST_ENTITY_TOO_LARGE),
        (b"{not json", HTTPStatus.BAD_REQUEST),
        (b"[]", HTTPStatus.BAD_REQUEST),
        (b'{"severity": "critical"}', HTTPStatus.BAD_REQUEST),
        (b'{"event_type": 5}', HTTPStatus.BAD_REQUEST),
    ],
    ids=["too-large", "not-json", "not-object", "no-type", "type-not-text"],
)
async def test_malformed_requests(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
    body: bytes,
    status: HTTPStatus,
) -> None:
    """Bodies that are too large or not a PatchMon event are refused."""
    await setup_entry(hass, push_entry)

    assert await _post(hass_client_no_auth, body) == status
    await hass.async_block_till_done()
    assert hass.states.get("event.patchmon_event").state == STATE_UNKNOWN


@pytest.mark.parametrize(
    "body",
    [
        _body("user_deleted_everything", None),
        _body("host_down", None),
        _body("host_down", 9),
        _body("container_started", None, host_id=["not", "text"]),
        json.dumps({"event_type": "host_down", "metadata": None}).encode(),
    ],
    ids=[
        "unknown-type",
        "no-host",
        "unknown-host",
        "host-id-not-text",
        "metadata-not-object",
    ],
)
async def test_ignored_events(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
    caplog: pytest.LogCaptureFixture,
    body: bytes,
) -> None:
    """Events this entry cannot place are accepted and ignored.

    PatchMon would retry anything but a 2xx answer.
    """
    caplog.set_level(logging.DEBUG, logger="custom_components.patchmon_hass")
    await setup_entry(hass, push_entry)

    assert await _post(hass_client_no_auth, body) == HTTPStatus.OK
    await hass.async_block_till_done()

    for entity_id in hass.states.async_entity_ids("event"):
        assert hass.states.get(entity_id).state == STATE_UNKNOWN
    assert "Ignoring PatchMon event" in caplog.text


async def test_event_refreshes_hosts_once(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Host events within a few seconds lead to one read of those hosts."""
    caplog.set_level(logging.DEBUG, logger="custom_components.patchmon_hass")
    await setup_entry(hass, push_entry)
    mock_hosts.mock_calls.clear()

    await _post(hass_client_no_auth, _body("patch_run_completed", 1))
    await _post(hass_client_no_auth, _body("patch_run_failed", 3))
    await _post(hass_client_no_auth, _body("host_down", 1))
    await hass.async_block_till_done()
    assert mock_hosts.mock_calls == []

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()

    paths = sorted(url.path for _, url, _, _ in mock_hosts.mock_calls)
    assert paths == sorted(
        [
            "/api/v1/api/hosts",
            *(
                f"/api/v1/api/hosts/{host_id(n)}/{part}"
                for n in (1, 3)
                for part in DETAIL_PARTS
            ),
        ]
    )
    # The debug log says why the hosts were read.
    assert "Reading details of 2 hosts: PatchMon event: Host 01, Host 03" in (
        caplog.text
    )


async def test_enrolled_host_refreshes_everything(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """A new or deleted host reads the whole list and every host again."""
    await setup_entry(hass, push_entry)
    mock_hosts.mock_calls.clear()

    await _post(hass_client_no_auth, _body("host_enrolled", None))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()

    details = [url for _, url, _, _ in mock_hosts.mock_calls if "/hosts/" in url.path]
    assert len(details) == 4 * len(DETAIL_PARTS)


async def test_server_event_does_not_refresh(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """The test button and account events read nothing from PatchMon."""
    await setup_entry(hass, push_entry)
    mock_hosts.mock_calls.clear()

    await _post(hass_client_no_auth, _body("user_login_failed", None))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()

    assert mock_hosts.mock_calls == []


async def test_refresh_failure_after_event_is_quiet(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """If PatchMon is unreachable then, the next regular update tries again."""
    caplog.set_level(logging.DEBUG, logger="custom_components.patchmon_hass")
    await setup_entry(hass, push_entry)
    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", status=503)

    await _post(hass_client_no_auth, _body("host_down", 1))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()

    assert "Reading PatchMon after an event failed" in caplog.text
    # The coordinator reports the failed update itself, once.
    assert _push_logs(caplog, logging.ERROR) == []


async def test_push_off_has_no_webhook_or_entities(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """Switching push off removes the event entities and the webhook."""
    await setup_entry(hass, push_entry)
    registry = er.async_get(hass)
    assert registry.async_get("event.host_01_event") is not None

    hass.config_entries.async_update_entry(
        push_entry, options={CONF_PUSH_ENABLED: False}
    )
    await hass.config_entries.async_reload(push_entry.entry_id)
    await hass.async_block_till_done()

    assert push_entry.runtime_data.push is None
    assert [
        entity
        for entity in er.async_entries_for_config_entry(registry, push_entry.entry_id)
        if entity.domain == "event"
    ] == []
    # Home Assistant answers unknown webhooks with 200 and does nothing.
    assert await _post(hass_client_no_auth, _body("host_down", 1)) == HTTPStatus.OK
    assert hass.states.async_entity_ids("event") == []


async def test_new_hosts_get_event_entity(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
) -> None:
    """A host that appears later gets its event entity too."""
    hosts = load_fixture("hosts.json")
    first, rest = hosts["hosts"][0], hosts["hosts"][1:]
    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": rest})
    mock_details(mock_hosts)
    await setup_entry(hass, push_entry)
    assert hass.states.get("event.host_01_event") is None

    mock_hosts.clear_requests()
    mock_hosts.get(f"{API}/hosts", json={"hosts": [first, *rest]})
    mock_details(mock_hosts)
    await push_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("event.host_01_event") is not None


async def test_unload_removes_webhook(
    hass: HomeAssistant,
    push_entry: MockConfigEntry,
    mock_hosts: AiohttpClientMocker,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    """After unloading, PatchMon's requests reach nothing."""
    await setup_entry(hass, push_entry)
    assert await hass.config_entries.async_unload(push_entry.entry_id)

    assert await _post(hass_client_no_auth, _body("host_down", 1)) == HTTPStatus.OK
    assert hass.states.get("event.host_01_event").state == "unavailable"
