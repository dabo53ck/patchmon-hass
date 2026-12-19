"""Tests for the read-only PatchMon API client."""

from __future__ import annotations

import logging
import socket
import ssl
from datetime import UTC, datetime
from unittest.mock import MagicMock

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.patchmon_hass.api import (
    AuthFailure,
    PatchMonAuthError,
    PatchMonClient,
    PatchMonConnectionError,
    PatchMonNotFoundError,
    PatchMonRedirectError,
    PatchMonSSLError,
    PatchMonUnsupportedError,
    normalize_url,
    report_problem,
)

from .conftest import API, HOST_01, URL, load_fixture
from .ha_testing import AiohttpClientMocker


@pytest.fixture
async def client(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> PatchMonClient:
    """A client on Home Assistant's (mocked) session."""
    return PatchMonClient(async_get_clientsession(hass), URL, "key", "secret")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://patchmon.example:3000", "http://patchmon.example:3000"),
        ("  HTTP://PatchMon.Example:3000/  ", "http://patchmon.example:3000"),
        ("http://patchmon.example:3000/api/v1/api/", "http://patchmon.example:3000"),
        ("https://patchmon.example/api/v1", "https://patchmon.example"),
        ("https://proxy.example/patchmon/", "https://proxy.example/patchmon"),
        ("http://[fd00::1]:3000", "http://[fd00::1]:3000"),
    ],
)
def test_normalize_url(raw: str, expected: str) -> None:
    """Pasted addresses are reduced to one canonical form."""
    assert normalize_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "patchmon.example:3000", "ftp://x", "http://"])
def test_normalize_url_rejects(raw: str) -> None:
    """Anything that is not an http(s) URL is rejected."""
    with pytest.raises(ValueError):
        normalize_url(raw)


async def test_get_hosts(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """The host list is parsed into typed hosts, with stats requested."""
    aioclient_mock.get(f"{API}/hosts", json=load_fixture("hosts.json"))

    hosts = await client.get_hosts()

    assert len(hosts) == 4
    assert hosts.total == 4
    assert not hosts.truncated
    first = hosts[0]
    assert first.id == HOST_01
    assert first.friendly_name == "Host 01"
    assert first.hostname == "host-01"
    assert first.update_state == "up_to_date"
    assert first.reporting_state == "reporting"
    assert first.needs_reboot is True
    assert first.updates_count == 0
    assert first.total_packages == 429
    assert first.last_update == datetime(2026, 11, 16, 18, 45, 22, tzinfo=UTC)
    assert first.host_groups[0].name == "auto-updates"
    assert [h.update_state for h in hosts] == [
        "up_to_date",
        "security_required",
        "updates_pending",
        "security_required",
    ]
    assert hosts[1].security_updates_count == 1
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert url.query["include"] == "stats"
    assert "hostgroup" not in url.query
    # HTTP Basic auth with "key:secret"
    assert headers == {"Authorization": "Basic a2V5OnNlY3JldA=="}


async def test_get_hosts_group_filter(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Host groups are sent comma separated; unknown groups give no hosts."""
    aioclient_mock.get(f"{API}/hosts", json=load_fixture("hosts_unknown_group.json"))

    assert await client.get_hosts(["a", "b"]) == []
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["hostgroup"] == "a,b"


async def test_get_hosts_old_server_fields_missing(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Hosts from servers without the newer fields still load."""
    aioclient_mock.get(
        f"{API}/hosts",
        json={
            "hosts": [
                {"id": "x", "hostname": "only-hostname", "updates_count": True},
                {"id": "y", "last_update": "not a date", "host_groups": ["bad"]},
            ]
        },
    )

    first, second = await client.get_hosts()

    assert first.friendly_name == "only-hostname"
    assert first.update_state is None
    assert first.reporting_state is None
    assert first.needs_reboot is None
    assert first.updates_count is None  # a bool is not a count
    assert second.friendly_name == "y"
    assert second.last_update is None
    assert second.host_groups == ()


async def test_naive_timestamp_is_utc(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A timestamp without time zone is taken as UTC."""
    aioclient_mock.get(
        f"{API}/hosts",
        json={"hosts": [{"id": "x", "last_update": "2026-11-16T18:45:22"}]},
    )

    (host,) = await client.get_hosts()

    assert host.last_update == datetime(2026, 11, 16, 18, 45, 22, tzinfo=UTC)


async def test_get_host_details(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """System, info and package answers are parsed."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/system", json=load_fixture("host_01_system.json")
    )
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/info", json=load_fixture("host_01_info.json")
    )
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/packages", json=load_fixture("host_02_packages.json")
    )

    system = await client.get_host_system(HOST_01)
    assert system.needs_reboot is True
    assert system.kernel_version != system.installed_kernel_version
    assert system.reboot_reason is not None
    assert system.reboot_reason.startswith("Kernel version mismatch")
    assert system.boot_time is not None

    info = await client.get_host_info(HOST_01)
    assert info.agent_version == "2.1.8"
    assert info.machine_id is not None

    packages = await client.get_host_packages(HOST_01)
    assert len(packages) == 16
    assert any(p.is_security_update for p in packages)
    assert all(p.needs_update for p in packages)
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["updates_only"] == "true"


async def test_get_package_reports(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Package reports are parsed, newest first; pings have no package count."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/package_reports",
        json=load_fixture("host_03_package_reports.json"),
    )

    reports = await client.get_host_package_reports(HOST_01)
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["limit"] == "20"
    assert [r.status for r in reports] == ["success", "error", "error", "success"]
    ping, rejected, _, accepted = reports
    assert ping.date == datetime(2026, 11, 16, 18, 53, 25, tzinfo=UTC)
    assert not ping.failed
    assert not ping.accepted
    assert rejected.failed
    assert rejected.error_message == (
        "sections claims 'packages' but packages array is empty"
    )
    assert accepted.accepted
    assert (accepted.total_packages, accepted.outdated_packages) == (374, 7)
    assert accepted.security_updates == 0


async def test_package_reports_sorted_newest_first(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """The order of the answer does not matter; entries without a date go last."""
    body = load_fixture("host_02_package_reports.json")
    body["reports"].reverse()
    body["reports"].append({"id": "x", "status": "success", "date": None})
    aioclient_mock.get(f"{API}/hosts/{HOST_01}/package_reports", json=body)

    reports = await client.get_host_package_reports(HOST_01, limit=5)
    assert [r.date.hour if r.date else None for r in reports] == [18, 13, None]
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["limit"] == "5"


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("host_01_package_reports.json", None),
        ("host_02_package_reports.json", None),
        ("host_03_package_reports.json", "c00000010302"),
        ("host_04_package_reports.json", None),
    ],
)
async def test_report_problem(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    fixture: str,
    expected: str | None,
) -> None:
    """A rejected report counts until PatchMon accepts a report again."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/package_reports", json=load_fixture(fixture)
    )

    problem = report_problem(await client.get_host_package_reports(HOST_01))
    assert (problem.id[-12:] if problem else None) == expected


async def test_report_problem_older_than_accepted_report(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A rejection before the last accepted report is over."""
    body = load_fixture("host_03_package_reports.json")
    body["reports"] = body["reports"][3:] + body["reports"][1:3]
    body["reports"][0]["date"] = "2026-11-16T19:00:00Z"
    aioclient_mock.get(f"{API}/hosts/{HOST_01}/package_reports", json=body)

    assert report_problem(await client.get_host_package_reports(HOST_01)) is None


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("host_01_integrations.json", (True, 10, 4, 3)),
        ("host_02_integrations.json", (False, None, None, None)),
    ],
)
async def test_get_docker(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    fixture: str,
    expected: tuple[bool, int | None, int | None, int | None],
) -> None:
    """The Docker part of the integrations answer is parsed."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/integrations", json=load_fixture(fixture)
    )

    docker = await client.get_host_docker(HOST_01)
    assert (docker.enabled, docker.containers, docker.volumes, docker.networks) == (
        expected
    )


async def test_get_docker_missing(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A server without the Docker integration reports it as not enabled."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/integrations",
        json={"host_id": HOST_01, "integrations": {}},
    )

    docker = await client.get_host_docker(HOST_01)
    assert not docker.enabled
    assert docker.containers is None


async def test_get_all_packages(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """updates_only=False asks for every package."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/packages", json=load_fixture("host_01_packages.json")
    )

    assert await client.get_host_packages(HOST_01, updates_only=False) == []
    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert "updates_only" not in url.query


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (401, load_fixture("error_401.json"), AuthFailure.INVALID_CREDENTIALS),
        (401, {"error": "API key is disabled"}, AuthFailure.TOKEN_DISABLED),
        (401, {"error": "API key has expired"}, AuthFailure.TOKEN_EXPIRED),
        (401, None, AuthFailure.INVALID_CREDENTIALS),
        (403, {"error": "IP address not allowed"}, AuthFailure.IP_NOT_ALLOWED),
        (
            403,
            {
                "error": "Access denied",
                "message": "This API key does not have permission to get host",
            },
            AuthFailure.MISSING_PERMISSION,
        ),
        (403, None, AuthFailure.MISSING_PERMISSION),
    ],
)
async def test_auth_errors(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    body: dict[str, str] | None,
    reason: AuthFailure,
) -> None:
    """401 and 403 are classified by PatchMon's error text."""
    aioclient_mock.get(f"{API}/hosts", status=status, json=body)

    with pytest.raises(PatchMonAuthError) as err:
        await client.get_hosts()
    assert err.value.reason is reason
    assert err.value.message


async def test_not_found(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A deleted host answers 404."""
    aioclient_mock.get(
        f"{API}/hosts/{HOST_01}/info", status=404, json=load_fixture("error_404.json")
    )

    with pytest.raises(PatchMonNotFoundError):
        await client.get_host_info(HOST_01)


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError(),
        aiohttp.ClientConnectionError(),
        aiohttp.ClientError("boom"),
    ],
)
async def test_connection_errors(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    """Network problems become PatchMonConnectionError."""
    aioclient_mock.get(f"{API}/hosts", exc=exc)

    with pytest.raises(PatchMonConnectionError) as err:
        await client.get_hosts()
    assert not isinstance(err.value, PatchMonSSLError)
    assert str(err.value)


async def test_requests_logged_without_secrets(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each request is logged with path, status and duration, nothing secret."""
    caplog.set_level(logging.DEBUG, logger="custom_components.patchmon_hass")
    aioclient_mock.get(f"{API}/hosts", json=load_fixture("hosts.json"))
    await client.get_hosts()
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/hosts", exc=aiohttp.ClientConnectionError("down"))
    with pytest.raises(PatchMonConnectionError):
        await client.get_hosts()

    assert "GET /hosts: HTTP 200 in" in caplog.text
    assert "GET /hosts failed after" in caplog.text
    assert "ClientConnectionError" in caplog.text
    assert "patchmon.example" not in caplog.text
    assert "Basic" not in caplog.text


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            aiohttp.ClientConnectorError(
                MagicMock(host="patchmon.example", port=3000, ssl=True),
                OSError(111, "Connect call failed ('192.0.2.1', 3000)"),
            ),
            PatchMonConnectionError,
        ),
        (
            aiohttp.ClientConnectorCertificateError(
                MagicMock(host="patchmon.example", port=443, ssl=True),
                ssl.SSLCertVerificationError(
                    1,
                    "Hostname mismatch, certificate is not valid for 'patchmon.example'.",
                ),
            ),
            PatchMonSSLError,
        ),
        (
            aiohttp.ClientConnectorError(
                MagicMock(host="patchmon.example", port=3000, ssl=True),
                socket.gaierror(-2, "Name or service not known"),
            ),
            PatchMonConnectionError,
        ),
        (aiohttp.InvalidURL("http://patchmon.example:3000/x"), PatchMonConnectionError),
    ],
)
async def test_error_text_without_address(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    exc: Exception,
    expected: type[Exception],
) -> None:
    """aiohttp's messages name host and port; ours do not."""
    caplog.set_level(logging.DEBUG, logger="custom_components.patchmon_hass")
    assert "patchmon.example" in str(exc)
    aioclient_mock.get(f"{API}/hosts", exc=exc)

    with pytest.raises(expected) as err:
        await client.get_hosts()

    assert str(err.value).startswith(type(exc).__name__)
    for text in (str(err.value), caplog.text):
        assert "patchmon.example" not in text
        assert "192.0.2.1" not in text


async def test_ssl_error(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Certificate problems are reported separately."""
    aioclient_mock.get(
        f"{API}/hosts", exc=aiohttp.ClientSSLError(MagicMock(), OSError("bad cert"))
    )

    with pytest.raises(PatchMonSSLError):
        await client.get_hosts()


async def test_server_error(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A 5xx answer counts as a (temporary) connection problem."""
    aioclient_mock.get(f"{API}/hosts", status=500, json={"error": "Failed"})

    with pytest.raises(PatchMonConnectionError, match="HTTP 500"):
        await client.get_hosts()


async def test_host_list_count(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A count above the list length marks it as cut off; no count is fine."""
    body = load_fixture("hosts.json")
    aioclient_mock.get(f"{API}/hosts", json={**body, "total": 9})
    hosts = await client.get_hosts()
    assert hosts.total == 9
    assert hosts.truncated

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/hosts", json={"hosts": body["hosts"]})
    hosts = await client.get_hosts()
    assert hosts.total is None
    assert not hosts.truncated


async def test_host_id_is_encoded(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A host ID stays one path segment, whatever it contains."""
    aioclient_mock.get(
        f"{API}/hosts/a%2Fb%3Fc/system", json=load_fixture("host_01_system.json")
    )

    await client.get_host_system("a/b?c")

    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.raw_path.endswith("/hosts/a%2Fb%3Fc/system")
    assert not url.query


@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_redirect(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker, status: int
) -> None:
    """Redirects are not followed and name no address."""
    aioclient_mock.get(
        f"{API}/hosts",
        status=status,
        headers={"Location": "https://login.example/"},
    )

    with pytest.raises(PatchMonRedirectError) as err:
        await client.get_hosts()

    assert str(err.value) == f"Redirect (HTTP {status})"


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (200, "<!doctype html><title>PatchMon</title>"),
        (200, ""),
        (302, ""),
        (400, '{"error": "Invalid host ID format"}'),
    ],
)
async def test_unexpected_answers(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    text: str,
) -> None:
    """HTML, empty bodies, redirects and other codes are not supported."""
    aioclient_mock.get(f"{API}/hosts", status=status, text=text)

    with pytest.raises(PatchMonUnsupportedError):
        await client.get_hosts()


async def test_undecodable_answer(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A body that is not valid text is not supported."""
    aioclient_mock.get(f"{API}/hosts", content=b"\x89PNG\xff\xfe")

    with pytest.raises(PatchMonUnsupportedError):
        await client.get_hosts()


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"total": 0},
        {"hosts": "nope"},
        {"hosts": [{"hostname": "no id"}]},
        {"hosts": ["not an object"]},
    ],
)
async def test_malformed_host_list(
    client: PatchMonClient, aioclient_mock: AiohttpClientMocker, body: object
) -> None:
    """A host list in an unknown shape is reported as unsupported."""
    aioclient_mock.get(f"{API}/hosts", json=body)

    with pytest.raises(PatchMonUnsupportedError):
        await client.get_hosts()


@pytest.mark.parametrize(
    ("endpoint", "method", "body"),
    [
        ("system", "get_host_system", []),
        ("info", "get_host_info", "text"),
        ("packages", "get_host_packages", {"total": 0}),
        ("packages", "get_host_packages", {"packages": [{"current_version": "1"}]}),
        ("package_reports", "get_host_package_reports", {"total": 0}),
        ("package_reports", "get_host_package_reports", {"reports": [{"a": 1}]}),
        ("integrations", "get_host_docker", []),
        ("integrations", "get_host_docker", {"integrations": []}),
    ],
)
async def test_malformed_host_details(
    client: PatchMonClient,
    aioclient_mock: AiohttpClientMocker,
    endpoint: str,
    method: str,
    body: object,
) -> None:
    """Detail answers in an unknown shape are reported as unsupported."""
    aioclient_mock.get(f"{API}/hosts/{HOST_01}/{endpoint}", json=body)

    with pytest.raises(PatchMonUnsupportedError):
        await getattr(client, method)(HOST_01)
