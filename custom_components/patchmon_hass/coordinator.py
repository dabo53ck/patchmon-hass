"""Data update coordinator for PatchMon: host list plus per-host details."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    DockerStatus,
    Host,
    HostInfo,
    HostSystem,
    PackageReport,
    PatchMonAuthError,
    PatchMonClient,
    PatchMonConnectionError,
    PatchMonError,
    PatchMonUnsupportedError,
)
from .const import (
    CONF_HOST_GROUP_NAMES,
    CONF_HOST_GROUPS,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

if TYPE_CHECKING:
    from . import PatchMonConfigEntry

_LOGGER = logging.getLogger(__name__)

# Details only change when the agent reports; re-read them at least this often.
DETAILS_MAX_AGE = timedelta(hours=6)
# Reason in the debug log when details are read on request.
FORCE_REASON = "refresh action"
ISSUE_GROUPS_WITHOUT_HOSTS = "host_groups_without_hosts"
# The server answers in a way this version does not understand.
ISSUE_UNSUPPORTED = "unsupported_answer"


@dataclass(frozen=True, slots=True)
class HostDetails:
    """The detail answers of one host, as of one agent report."""

    system: HostSystem
    info: HostInfo
    fetched_at: datetime
    last_update: datetime | None
    # Extras: None when PatchMon did not answer them; the rest still counts.
    reports: tuple[PackageReport, ...] | None = None
    docker: DockerStatus | None = None


@dataclass(slots=True)
class PatchMonData:
    """What the entities read."""

    hosts: dict[str, Host]
    # Hosts whose details could not be read in the last attempt are missing.
    details: dict[str, HostDetails]
    # False when the host list may be incomplete (a filtered group has no
    # hosts, the list is suddenly empty or shorter than PatchMon's count):
    # then nothing must be removed.
    complete: bool = True
    groups_without_hosts: tuple[str, ...] = field(default=())


def _update_state(host: Host) -> Host:
    """Fill ``update_state`` like PatchMon does, for servers without it."""
    if host.update_state is not None or host.updates_count is None:
        return host
    if host.security_updates_count:
        state = "security_required"
    elif host.updates_count:
        state = "updates_pending"
    else:
        state = "up_to_date"
    return replace(host, update_state=state)


class PatchMonCoordinator(DataUpdateCoordinator[PatchMonData]):
    """Poll the host list; read details only when a host reported again."""

    config_entry: PatchMonConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PatchMonConfigEntry,
        client: PatchMonClient,
    ) -> None:
        """Set up polling with the interval from the options."""
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
            always_update=False,
        )
        self.client = client
        self._host_groups: list[str] = list(entry.options.get(CONF_HOST_GROUPS, []))
        # Names stored with the filter, updated from the hosts of each answer.
        self._group_names: dict[str, str] = dict(
            entry.options.get(CONF_HOST_GROUP_NAMES, {})
        )
        # Hosts whose details the next update reads in any case (refresh action).
        self._force_all_details = False
        self._force_details: set[str] = set()
        # Why they are read, for the debug log.
        self._force_reason = FORCE_REASON

    async def async_refresh_now(
        self, host_ids: Iterable[str] | None = None, *, reason: str = FORCE_REASON
    ) -> None:
        """Read the host list now, plus the details of ``host_ids`` (all if None).

        ``reason`` only shows in the debug log. Raises a translated error when
        the update failed.
        """
        self._force_reason = reason
        if host_ids is None:
            self._force_all_details = True
        else:
            self._force_details.update(host_ids)
        await self.async_refresh()
        if self.last_update_success:
            return
        err = self.last_exception
        if isinstance(err, HomeAssistantError) and err.translation_key:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=err.translation_key,
                translation_placeholders=err.translation_placeholders,
            ) from err
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="refresh_failed",
            translation_placeholders={"error": str(err)},
        ) from err

    async def _async_update_data(self) -> PatchMonData:
        # Take the refresh flags over: a refresh asked for meanwhile gets its
        # own update.
        force_all, force = self._force_all_details, self._force_details
        reason = self._force_reason
        self._force_all_details, self._force_details = False, set()
        self._force_reason = FORCE_REASON
        try:
            hosts = await self.client.get_hosts(self._host_groups or None)
        except PatchMonAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"error": err.message},
            ) from err
        except PatchMonConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        except PatchMonError as err:
            self._unsupported_issue(err)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unsupported",
                translation_placeholders={"error": str(err)},
            ) from err

        by_id = {host.id: _update_state(host) for host in hosts}
        for host in hosts:
            self._group_names.update({g.id: g.name for g in host.host_groups})

        missing = self._groups_without_hosts(hosts)
        suddenly_empty = not by_id and self._had_hosts()
        if suddenly_empty:
            _LOGGER.warning(
                "PatchMon returned no hosts; keeping the known devices for now"
            )
        if hosts.truncated:
            _LOGGER.warning(
                "PatchMon listed %d of %d hosts; keeping the known devices for now",
                len(hosts),
                hosts.total,
            )

        forced = force_all or bool(force)
        details, unsupported = await self._async_update_details(
            by_id, None if force_all else force, reason
        )
        _LOGGER.debug(
            "%d hosts listed, details available for %d%s%s",
            len(by_id),
            len(details),
            f" ({reason})" if forced else "",
            f"; filter groups without hosts: {', '.join(missing)}" if missing else "",
        )
        self._unsupported_issue(unsupported)
        return PatchMonData(
            hosts=by_id,
            details=details,
            complete=not missing and not suddenly_empty and not hosts.truncated,
            groups_without_hosts=missing,
        )

    def _had_hosts(self) -> bool:
        """Whether hosts were known: from the last update, else the registry.

        After a restart there is no last update yet, but the devices of the
        last run are still in the device registry.
        """
        data: PatchMonData | None = self.data
        if data is not None:
            return bool(data.hosts)
        entry_id = self.config_entry.entry_id
        return any(
            ident != entry_id
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), entry_id
            )
            for domain, ident in device.identifiers
            if domain == DOMAIN
        )

    def _groups_without_hosts(self, hosts: list[Host]) -> tuple[str, ...]:
        """Return filter groups no host belongs to, and raise a repair for them.

        PatchMon answers a filter on a deleted group ID with an empty list
        instead of an error, so its hosts would look deleted. A host of a
        filtered group is always part of the answer, so a group without any
        host in the answer is either deleted or empty.
        """
        present = {group.id for host in hosts for group in host.host_groups}
        missing = tuple(g for g in self._host_groups if g not in present)
        issue_id = f"{ISSUE_GROUPS_WITHOUT_HOSTS}_{self.config_entry.entry_id}"
        if missing:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_GROUPS_WITHOUT_HOSTS,
                translation_placeholders={
                    "title": self.config_entry.title,
                    "groups": ", ".join(self._group_names.get(g, g) for g in missing),
                },
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        return missing

    def _unsupported_issue(self, err: PatchMonError | None) -> None:
        """Raise the repair for answers we do not understand, or remove it.

        The issue ID holds only the entry ID: diagnostics list issue IDs.
        """
        issue_id = f"{ISSUE_UNSUPPORTED}_{self.config_entry.entry_id}"
        if err is None:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_UNSUPPORTED,
            translation_placeholders={
                "title": self.config_entry.title,
                "error": str(err),
            },
        )

    async def _async_update_details(
        self,
        hosts: dict[str, Host],
        force: set[str] | None,
        force_reason: str,
    ) -> tuple[dict[str, HostDetails], PatchMonError | None]:
        """Keep fresh details, re-read the others (the client limits parallelism).

        ``force`` are hosts to re-read in any case; None means all of them.
        Also returns the last answer that was not understood, if any.
        """
        old = self.data.details if self.data is not None else {}
        now = dt_util.utcnow()
        details: dict[str, HostDetails] = {}
        stale: list[Host] = []
        # Why each host is read again, for the debug log.
        reasons: dict[str, list[str]] = {}
        for host_id, host in hosts.items():
            known = old.get(host_id)
            if force is None or host_id in force:
                reason = force_reason
            elif known is None:
                reason = "no details yet"
            elif known.last_update != host.last_update:
                reason = "reported again"
            elif now - known.fetched_at >= DETAILS_MAX_AGE:
                reason = f"older than {DETAILS_MAX_AGE / timedelta(hours=1):g} hours"
            else:
                details[host_id] = known
                continue
            stale.append(host)
            reasons.setdefault(reason, []).append(host.friendly_name)

        if stale:
            _LOGGER.debug(
                "Reading details of %d hosts: %s",
                len(stale),
                "; ".join(
                    f"{reason}: {', '.join(sorted(names, key=str.casefold))}"
                    for reason, names in reasons.items()
                ),
            )
        results = await asyncio.gather(
            *(self._async_fetch_details(host, now) for host in stale),
            return_exceptions=True,
        )
        unsupported: PatchMonError | None = None
        for host, result in zip(stale, results, strict=True):
            if isinstance(result, HostDetails):
                details[host.id] = result
            elif isinstance(result, PatchMonAuthError):
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="auth_failed",
                    translation_placeholders={"error": result.message},
                ) from result
            elif isinstance(result, PatchMonError):
                # Also a 404: the host may have been deleted in the meantime,
                # but a proxy or another server version can answer 404 too.
                # Only the host list decides whether a host is gone.
                if isinstance(result, PatchMonUnsupportedError):
                    unsupported = result
                _LOGGER.debug(
                    "Could not read details of %s: %s", host.friendly_name, result
                )
            else:
                raise result
        return details, unsupported

    async def _async_fetch_details(self, host: Host, now: datetime) -> HostDetails:
        system = await self.client.get_host_system(host.id)
        info = await self.client.get_host_info(host.id)
        reports = await self._async_extra(
            host, "reports", self.client.get_host_package_reports(host.id)
        )
        docker = await self._async_extra(
            host, "Docker status", self.client.get_host_docker(host.id)
        )
        return HostDetails(
            system=system,
            info=info,
            fetched_at=now,
            last_update=host.last_update,
            reports=tuple(reports) if reports is not None else None,
            docker=docker,
        )

    @staticmethod
    async def _async_extra[T](host: Host, what: str, request: Awaitable[T]) -> T | None:
        """Answer of an extra endpoint, or None if PatchMon did not give one.

        Only the entities built on it become unavailable. A rejected token
        still ends the update, as for the other details.
        """
        try:
            return await request
        except PatchMonAuthError:
            raise
        except PatchMonError as err:
            _LOGGER.debug("Could not read %s of %s: %s", what, host.friendly_name, err)
            return None
