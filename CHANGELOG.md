# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow
[SemVer](https://semver.org/) with release candidates such as `v0.1.0-rc.1`.

## [Unreleased]

## [v0.2.0-rc.3] - 2026-12-18

### Changed

- Each push setup step says whether it happens in PatchMon or in Home
  Assistant.
- The README shows the Containers sensor and the attributes of an event.

## [v0.2.0-rc.2] - 2026-12-16

### Changed

- **Push is saved as soon as you turn it on.** Submitting the first page of
  **Configure** stores push, so closing the page with the URL and the
  signing secret keeps it on. A new signing secret also applies at once.
- The push instructions in **Configure** are shorter and use PatchMon's own
  button names. The README walks through the setup with screenshots.

## [v0.2.0-rc.1] - 2026-12-16

### Added

- **Push from PatchMon.** Turn on **Receive alerts from PatchMon** under
  **Configure**, then add the address and signing secret shown there as a
  webhook destination in PatchMon (#23). Every host and the server device get
  an Event entity, and Home Assistant reads a host again a few seconds after
  an event for it. Home Assistant accepts events only from the local network
  and only with a valid signature.
- **Report problem.** A new diagnostic binary sensor per host turns on when
  PatchMon rejected a report from the agent after its last accepted package
  report. The attributes show PatchMon's error message and when it happened.
- **Containers.** A new sensor counts the containers on hosts where PatchMon
  monitors Docker. It is disabled by default and has its own switch under
  **Configure**.
- New action `patchmon_hass.get_reports`: returns the newest agent contacts
  of one host (package reports, pings and rejected reports).
- Diagnostics show how many events arrived and how many were refused; the
  webhook address and signing secret are removed from the file.

### Changed

- The logo has a new shape.
- README: chapters in a fixed order, a short feature list, screenshots of a
  host device in light and dark, installation and removal through the
  Marketplace (HACS), and manual installation.
- Tests and CI: Home Assistant's own test package for the latest version, a
  weekly test run, issue forms that label new issues, and a contributing guide.

## [v0.1.1] - 2026-12-02

### Changed

- The totals on the server device leave out a host while you have disabled
  the entity of that host a total is based on (for example *Hosts requiring
  restart* leaves out a host whose **Restart required** is disabled), and
  every total leaves out hosts with a disabled device. The totals change as
  soon as you disable or enable an entity or device. The actions still return
  what PatchMon reports; the README shows how to filter their answer.
- The logo says "Your homelab's updates in Home Assistant".
- README: installation from the HACS default store, and a note that the
  integration was written with AI assistance.

## [v0.1.0] - 2026-11-20

### Added

- Project skeleton, CI (hassfest, HACS, Ruff, mypy, pytest) and brand assets.
- Read-only PatchMon API client for the Integration API (`host:get` scope).
- Config flow with connection test, re-authentication, reconfiguration and
  options (polling interval, host group filter, area for new devices, one
  switch per optional entity for all hosts). When reconfiguring, an empty
  token secret keeps the stored one.
- A device for the PatchMon server and one per host, linked to the host page
  in PatchMon. New hosts appear by themselves, deleted hosts are removed.
- Sensors per host: pending updates, security updates, update status, last
  check-in, restart reason, agent version, last boot, running and installed
  kernel, installed packages.
- Binary sensors per host: restart required and reporting.
- Update entity per host (disabled by default) with the package list as
  release notes.
- Totals on the server device: hosts, hosts with (security) updates, hosts
  requiring a restart, hosts not reporting, pending and security updates.
- Repair issue when a group of the host group filter has no hosts any more;
  devices are kept then instead of being removed.
- Actions `get_hosts` (hosts with their patch status, filterable),
  `get_packages` (packages of one host) and `refresh` (read PatchMon now).
- Diagnostics for the entry and every device; the server address, token,
  host names, IP addresses and machine IDs are removed.
- Repair issue when PatchMon answers in a way the integration does not
  understand; it goes away by itself once an answer is understood again.
- Marketplace category "Computers & network › Monitoring" and connectivity
  "Local network" for the Marketplace in Home Assistant 2026.11.
- Quality scale checklist (`quality_scale.yaml`).
- Debug logging: every request to PatchMon (path, status, duration), a
  summary per update (hosts listed, which hosts had their details read again
  and why) and added or removed devices; never the server address or the
  token.

### Fixed

Compared with `v0.1.0-rc.1`:

- A 404 on the details of a host no longer removes the host and its device;
  only the host list decides that a host is gone.
- An empty host list on the first update after a restart no longer removes
  all host devices.
- A host device deleted by the user gets its entities back when the host
  returns, without reloading the entry.
- Two `refresh` actions at the same time both get the details they asked for.
- A wrong address that answers 404 is shown as "did not answer like a
  PatchMon server" instead of "unexpected error" with a traceback in the log.
- Deleting a host device while the entry is not loaded (server unreachable)
  no longer fails.
- Connection and certificate errors no longer contain the server address or
  IP address (aiohttp puts them into its messages).
- The same server can no longer be added a second time under another
  address (e.g. IP and host name): setup and reconfiguration recognise it by
  its hosts and point to **Reconfigure** on the existing entry. Before, the
  second entry could not create its host entities (their IDs were taken).
- If PatchMon reports more hosts (`total`) than its list holds, the list
  counts as cut off and no device is removed.
- Host IDs are encoded in request paths, so an unusual ID cannot change the
  request.
- A redirect (e.g. `http://` to `https://`, or a proxy login page) gets its
  own message in setup and options instead of "did not answer like a
  PatchMon server".
- README: what **Skip** on the update entity does.
- Setup and README name the right PatchMon menu for API tokens:
  **Settings → API integrations → Scoped Credentials**. The README shows it
  with screenshots.
- The repair about filter groups without hosts names a deleted group by its
  name, also after a restart: the options now store the names of the chosen
  groups. The options form shows such a group by that name, too. Entries
  saved before keep showing the group ID until the options are saved again.
