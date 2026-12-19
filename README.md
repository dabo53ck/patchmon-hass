<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/patchmon_hass/brand/dark_logo.png">
    <img src="custom_components/patchmon_hass/brand/logo.png" alt="PatchMon for Home Assistant" height="96">
  </picture>
</p>

# PatchMon for Home Assistant

[![Release](https://img.shields.io/github/v/release/dabo53ck/patchmon-hass?label=release)](https://github.com/dabo53ck/patchmon-hass/releases)
[![Marketplace (HACS)](https://img.shields.io/badge/Marketplace%20%28HACS%29-Catalog-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)
[![Validate](https://github.com/dabo53ck/patchmon-hass/actions/workflows/validate.yml/badge.svg)](https://github.com/dabo53ck/patchmon-hass/actions/workflows/validate.yml)
[![Tests](https://github.com/dabo53ck/patchmon-hass/actions/workflows/tests.yml/badge.svg)](https://github.com/dabo53ck/patchmon-hass/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

An unofficial, **read-only** Home Assistant integration for
[PatchMon](https://github.com/PatchMon/PatchMon): see the patch status of every
host PatchMon monitors (pending and security updates, required restarts,
agent check-ins) in Home Assistant.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/host-sensors-dark.png">
    <img src="docs/images/host-sensors-light.png" alt="Sensors of a host in Home Assistant: containers, pending updates, reporting, restart required, security updates and update status" width="500">
  </picture>
</p>

> [!NOTE]
> **Not affiliated** with or endorsed by the PatchMon project.
>
> This integration was written with [Claude](https://claude.ai) (AI-assisted)
> and is reviewed and tested by the maintainer on a live Home Assistant instance.
> See [AI-DECLARATION.md](AI-DECLARATION.md) for details.

## Features

- **Read-only by design:** the integration uses only the official PatchMon
  Integration API with the `host:get` permission. It never patches hosts,
  approves updates or deletes anything.
- **A device per host:** pending and security updates, update status, required
  restarts and agent check-ins, with a link to the host page in PatchMon.
- **Totals on the server device:** hosts, hosts with (security) updates, hosts
  requiring a restart and hosts not reporting.
- **Update entity:** lists the packages with updates as release notes.
- **Report problems:** a binary sensor per host turns on when PatchMon
  rejected a report from its agent.
- **Push from PatchMon (optional):** PatchMon sends its alerts to an Event
  entity on each host and on the server device, and Home Assistant reads the
  host again within seconds.
- **Actions:** return the host list, or the packages or newest reports of one
  host, to scripts, automations and voice assistants.

## Requirements

- Home Assistant 2026.9.0 or newer
- PatchMon 2.x server reachable from Home Assistant
- For [push](#push-from-patchmon): PatchMon in the same local network as
  Home Assistant, so it can reach Home Assistant

## Installation

### Marketplace (HACS), recommended

[![Open in the Marketplace (HACS)](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=dabo53ck&repository=patchmon-hass&category=integration)

1. Open the link above, or go to **Settings → Marketplace** and search for **PatchMon**.
2. Select **Install**. If Home Assistant asks for a restart, restart it, then
   continue with [Setup](#setup).

On Home Assistant before 2026.11, the link opens the older Marketplace (HACS)
from the sidebar: select **Download**, then restart Home Assistant.

### Manual

1. Copy `custom_components/patchmon_hass` into `/config/custom_components/`.
2. Restart Home Assistant.

## Setup

### Create an API token in PatchMon

Create a dedicated token for Home Assistant, so you can revoke it on its own:

1. In PatchMon, open **Settings → API integrations → Scoped Credentials** and
   click **New Credential**.

   ![Scoped Credentials in the PatchMon settings](docs/images/token-list.png)

2. Give the token a name and tick only **GET** under **Host Permissions**
   (`host:get`). Never tick DELETE or any other permission.
3. Optional: under **Allowed IP Addresses**, enter the IP address of your
   Home Assistant.
4. Click **Create Token** and copy the token key and secret. PatchMon shows
   the secret only once.

   ![New token with only the GET permission](docs/images/token-create.png)

### Add the integration

[![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=patchmon_hass)

1. **Settings → Devices & services → Add integration → PatchMon**, or use the
   button above.
2. Enter:

   | Field | Example |
   | --- | --- |
   | Server address | `http://192.0.2.10:3000` or `https://patchmon.example.com` |
   | Token key / secret | from the token you created above |
   | Verify SSL certificate | only applies to https; turn off for a self-signed certificate |
   | Area | optional: new hosts and the server device are placed in this area |
   | Optional entities | one switch each for updates, running kernel, installed kernel, installed packages and containers on every host |

The area only applies when a device is added, so devices you move later stay
where you put them.

Options (polling interval, host group filter, area, optional entities, push
from PatchMon) are under **Configure** on the integration entry. The five
entities that are disabled by default (updates, running kernel, installed
kernel, installed packages, containers) each have a switch there: switching
it enables or disables that entity on every host, and new hosts get it as
the switch says. Single entities can still be switched by hand afterwards.

If the token is changed or expires, Home Assistant asks for a new one.
**Reconfigure** changes the address, the token or the certificate check
without losing anything (leave the secret empty to keep the current one).

Each PatchMon server can be added once. Setup recognises the same server
under a second address (IP and name, LAN and reverse proxy) by its hosts and
stops; use **Reconfigure** on the existing entry to switch it to the new
address instead.

## Devices and entities

The PatchMon server is a device of its own; every host is a device linked to
it, with a link to the host page in PatchMon. Hosts added in PatchMon appear by
themselves, hosts deleted in PatchMon are removed together with their entities.
Only the host list decides that a host is gone: if it is suddenly empty (also
right after a restart), nothing is removed. Home Assistant lets you delete a
host device yourself only while PatchMon does not list that host (or while the
entry is not loaded); the server device cannot be deleted. A deleted host
device gets its entities back when PatchMon lists the host again.

### Per host

| Entity | Type | Notes |
| --- | --- | --- |
| Pending updates | Sensor | |
| Security updates | Sensor | |
| Update status | Sensor | Up to date, updates pending, security update required |
| Restart required | Binary sensor | |
| Restart reason | Sensor | Diagnostic; PatchMon's reason while a restart is needed, otherwise unknown |
| Report problem | Binary sensor | Diagnostic; on when PatchMon rejected a report from the agent after its last accepted package report; attributes `error_message` and `rejected_at` |
| Reporting | Binary sensor | Off when the agent is overdue or stale (PatchMon's own limits); attribute `reporting_state` |
| Last check-in | Sensor | Diagnostic |
| Agent version | Sensor | Diagnostic |
| Last boot | Sensor | Diagnostic |
| Running kernel, installed kernel | Sensor | Diagnostic, disabled by default |
| Installed packages | Sensor | Diagnostic, disabled by default |
| Containers | Sensor | Disabled by default; only on hosts with Docker monitoring in PatchMon |
| Updates | Update | Diagnostic, disabled by default, see below |
| Event | Event | Only with [push](#push-from-patchmon) |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/host-diagnostic-dark.png">
    <img src="docs/images/host-diagnostic-light.png" alt="Diagnostic entities of a host in Home Assistant: agent version, last boot, last check-in, restart reason and the update entity" width="500">
  </picture>
</p>

### On the server device

Totals over all hosts. A host is left out of a total while you have disabled
the entity of that host the total is based on:

| Total | Leaves out a host while this entity of the host is disabled |
| --- | --- |
| Hosts | the host device itself |
| Hosts with updates, total pending updates | Pending updates |
| Hosts with security updates, total security updates | Security updates |
| Hosts requiring restart | Restart required |
| Hosts not reporting | Reporting |

A host whose device is disabled counts in no total. For example, if one host
always reports a required restart that you do not care about, disable its
**Restart required** and *Hosts requiring restart* no longer counts it. The
totals change as soon as you disable or enable an entity. Hidden entities
still count. The actions do not look at disabled entities, see
[Actions](#actions).

With [push](#push-from-patchmon), the server device also has an **Event**
entity for events that concern the whole server.

### The update entity

PatchMon has no version number for a whole host, so the update entity uses
labels instead of versions:

| Situation | Installed version | Latest version |
| --- | --- | --- |
| No pending updates | `current` | `current` |
| One pending update | `current` | `1 update` |
| Pending updates | `current` | `16 updates` |
| Pending updates, some for security | `current` | `16 updates (1 security)` |

**Release notes** shows the packages with updates (security updates first,
at most 50). There is no install button: the integration is read-only.
**Skip** hides only the label shown at that moment: once the number of
updates changes, the update shows up again.
The update entity is disabled by default so that many hosts do not crowd the
update list in the Home Assistant settings; enable it per host if you want it.

### Host group filter

With a host group filter, only hosts of the selected groups are added. If a
selected group has no hosts in PatchMon any more (deleted or emptied),
Home Assistant shows a repair issue and keeps the devices of those hosts as
unavailable instead of removing them. Update the filter under **Configure**.

## Actions

All actions only read; none of them changes anything in PatchMon.

| Action | What it does |
| --- | --- |
| `patchmon_hass.get_hosts` | Returns the hosts with their patch status as of the last update, without asking PatchMon. Optional filters: PatchMon server, update status, restart required, reporting. |
| `patchmon_hass.get_packages` | Reads the packages of one host from PatchMon and returns them, security updates first. Options: only with updates (default on), only security updates, limit (default 50, at most 1000), include descriptions (default off, makes the answer much longer). |
| `patchmon_hass.get_reports` | Reads the newest agent contacts of one host from PatchMon and returns them, newest first: package reports, pings and reports PatchMon rejected. Option: limit (default 10, at most 100). |
| `patchmon_hass.refresh` | Reads the host list and the host details from PatchMon now, for all hosts or the selected devices. It does **not** make the agents report: values only change after their next check-in. |

`get_hosts` returns `count` and a list `hosts`. Each host has the name it has
in Home Assistant (your own name if you renamed the device), PatchMon's name as
`patchmon_name`, the device ID, the server, the operating system, update
status, pending and security updates, whether a restart is required and why,
the reporting state, the last check-in and the agent version.

`get_hosts` always returns what PatchMon reports, also for hosts whose
entities you disabled. A host whose **Restart required** is disabled still
has `restart_required: true` and is returned by the filter
`restart_required: true`. To leave hosts out, filter the answer in your
script or automation, by name or by a label on their devices (see
[Examples](#examples)).

`get_packages` returns the host's `name` and `device_id`, `total` (packages
matching the options), `truncated` (more than the limit) and a list
`packages`, each with `name`, `current_version`, `available_version`,
`needs_update`, `security_update` and, if asked for, `description`.

`get_reports` returns the host's `name` and `device_id`, `report_problem` and
`error_message` (as the **Report problem** sensor sees them) and a list
`reports`. Each report has `date`, `status` (`success` or `error`),
`package_report` (whether PatchMon accepted it as a package report),
`installed_packages`, `updates` and `security_updates` (only for package
reports, otherwise empty) and `error_message`.

## How data is updated

- The host list with the update counters is read every 5 minutes (1 to 60,
  under **Configure**).
- Kernel, restart reason, last boot, agent version, Docker monitoring and the
  newest reports (for **Report problem**) are read for a host only when its
  agent has reported again since, and at least every 6 hours.
- With [push](#push-from-patchmon), an event for a host makes Home Assistant
  read that host a few seconds later. After *Host enrolled* and *Host deleted*
  it reads the whole host list.
- The package list is read only when you open the release notes of an update
  entity or call `get_packages`.
- PatchMon itself only knows what the agents report, on their own schedule.

## Push from PatchMon

PatchMon can send its alerts to Home Assistant as they happen. The PatchMon
server device and every host then have an **Event** entity, and a few seconds
after an event Home Assistant reads the host again instead of waiting for the
next poll. All other entities still get their values from polling, so a lost
event never leaves a wrong value behind. Automations that must not miss
anything should also watch the sensors.

### Turn on push

1. Open **Settings → Devices & services → PatchMon → Configure**. Under
   **Push from PatchMon**, turn on **Receive alerts from PatchMon** and
   select **Submit**. Home Assistant accepts events from then on.

   <p align="center">
     <picture>
       <source media="(prefers-color-scheme: dark)" srcset="docs/images/ha-push-section-dark.png">
       <img src="docs/images/ha-push-section-light.png" alt="The Push from PatchMon section of the options, with Receive alerts from PatchMon turned on" width="450">
     </picture>
   </p>

2. The next page shows the URL and the signing secret. Keep it open while
   you set up PatchMon. To see both again later, open **Configure** and
   select **Submit**.

   <p align="center">
     <picture>
       <source media="(prefers-color-scheme: dark)" srcset="docs/images/ha-push-page-dark.png">
       <img src="docs/images/ha-push-page-light.png" alt="The Push from PatchMon page with an example URL, an example signing secret and the steps for PatchMon" width="450">
     </picture>
   </p>

3. In PatchMon, open **Reporting → Destinations** and select **Add
   destination**. Select **Webhook** and **Next**, enter a display name
   such as *Home Assistant*, the URL and the signing secret, then select
   **Create**.

   <p align="center">
     <picture>
       <source media="(prefers-color-scheme: dark)" srcset="docs/images/patchmon-destination-dark.png">
       <img src="docs/images/patchmon-destination-light.png" alt="The Configure destination dialog in PatchMon with the display name Home Assistant, the webhook URL and the signing secret" width="450">
     </picture>
   </p>

4. Select **Test** next to the new destination. In Home Assistant, the
   Event entity of the **PatchMon** device shows *Test notification*.
5. Under **Event Rules**, select **Add event rule**. Select the new
   destination and the events Home Assistant should receive (**All
   events** sends everything), then select **Add**.

   <p align="center">
     <picture>
       <source media="(prefers-color-scheme: dark)" srcset="docs/images/patchmon-event-rule-dark.png">
       <img src="docs/images/patchmon-event-rule-light.png" alt="The event rule dialog in PatchMon with the destination Home Assistant and All events ticked" width="400">
     </picture>
   </p>

Home Assistant accepts events only from the local network and only with a
valid signature. It refuses requests with a missing or wrong signature and
counts them in the diagnostics.
If PatchMon reaches Home Assistant under another address than the one shown,
keep the path `/api/webhook/…` and replace only the start.

**Create a new signing secret** in the options replaces the secret. The old
one stops working at once, so enter the new one in PatchMon. Turning push off
removes the Event entities but keeps the address and the secret, so PatchMon
needs no change when you turn it on again.

### Events

| Event entity | Event types |
| --- | --- |
| Each host | `host_down`, `host_recovered`, `host_security_updates_exceeded`, `host_security_updates_resolved`, `host_pending_updates_exceeded`, `host_pending_updates_resolved`, `patch_run_started`, `patch_run_completed`, `patch_run_failed`, `patch_run_cancelled`, `patch_run_approved`, `patch_reboot_required`, `container_started`, `container_stopped`, `container_image_update_available`, `compliance_scan_completed`, `compliance_scan_failed`, `ssh_session_started`, `rdp_session_started` |
| PatchMon server device | `host_enrolled`, `host_deleted`, `server_update`, `agent_update`, `user_login`, `user_login_failed`, `account_locked`, `sso_fallback_login`, `sso_fallback_refused`, `user_created`, `user_role_changed`, `user_tfa_disabled`, `test` |

Each event has the attributes `severity` (`informational`, `warning`, `error`
or `critical`), `title` and `message` as PatchMon sends them. Container events
also have `container_name` and `image_name`. Events for hosts this entry does
not list (for example hosts outside the host group filter) and event types
the integration does not know are ignored.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/host-event-dark.png">
    <img src="docs/images/host-event-light.png" alt="Attributes of a host's Event entity after a failed patch run: event type, severity, title and message" width="450">
  </picture>
</p>

Notify when a patch run fails on a host:

```yaml
triggers:
  - trigger: event.received
    target:
      entity_id: event.backup_event
    options:
      event_type:
        - patch_run_failed
actions:
  - action: notify.notify
    data:
      title: "{{ trigger.to_state.attributes.title }}"
      message: "{{ trigger.to_state.attributes.message }}"
```

## Examples

Notify when a host needs security updates:

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.patchmon_hosts_with_security_updates
    above: 0
actions:
  - action: patchmon_hass.get_hosts
    data:
      update_status: security_required
    response_variable: result
  - action: notify.notify
    data:
      title: Security updates
      message: >
        {{ result.hosts | map(attribute='name') | join(', ') }}
```

A script for a voice assistant ("Which servers need a restart?"):

```yaml
sequence:
  - action: patchmon_hass.get_hosts
    data:
      restart_required: true
    response_variable: result
  - stop: done
    response_variable: result
```

The same script, but leaving out hosts you do not want to hear about.
`get_hosts` returns every host PatchMon reports, so the script removes them
from the answer:

```yaml
sequence:
  - action: patchmon_hass.get_hosts
    data:
      restart_required: true
    response_variable: result
  - variables:
      answer:
        hosts: >
          {{ result.hosts
             | rejectattr('device_id', 'in', label_devices('PatchMon ignore'))
             | list }}
  - stop: done
    response_variable: answer
```

- **By label** (as above): create a label, for example *PatchMon ignore*, and
  add it to the device of each host to leave out (**Settings → Devices &
  services → Devices** → the host → edit). To leave out another host
  later, only add the label to its device; the script stays the same.
- **By name:** replace the filter line with
  `| rejectattr('name', 'in', ['backup', 'test-vm'])`. Use the device names as
  shown in Home Assistant (your own name if you renamed the device).

## Troubleshooting

- **Repair "answer from PatchMon not understood":** the server answered in a
  way the integration does not understand, for example because the address
  points to the web interface behind a proxy or the PatchMon version is not
  supported yet. Check the address with **Reconfigure**. The repair goes away
  by itself once an answer is understood again.
- **"The address redirects to another one":** the address answers with a
  redirect, typically from `http://` to `https://` or to the login page of a
  proxy. Redirects are not followed, so the token never goes to another
  address; enter the address PatchMon answers on directly.
- **Token rejected:** Home Assistant asks for a new token (re-authentication).
  Check that the token is enabled, not expired, has `host:get` and, if
  restricted, allows the IP address of Home Assistant.
- **No events arrive:** press **Test** in PatchMon. If the Event entity of
  the server device stays unchanged, check the address and that PatchMon runs
  in the local network. Under `push`, the diagnostics show how many events
  arrived (`received`) and how many requests were refused (`rejected`).
  Refused requests had no valid signature, so enter the signing secret again
  in PatchMon. The log shows a warning for the first
  rejected request.
- **Report problem is on:** PatchMon rejected the newest report of the agent,
  for example because it was too large or incomplete. The attribute
  `error_message` shows PatchMon's reason, `get_reports` lists the newest
  reports. The sensor turns off once PatchMon accepts a package report again.
- **Diagnostics:** the integration entry and every device offer **Download
  diagnostics**. The server address, the token, the webhook address and
  signing secret, host names, IP addresses and machine IDs are removed from
  the file. Host group names, PatchMon's restart reason text and the error
  messages of rejected reports stay in it.
- **Debug logging:** enable it on the integration entry, or add
  `custom_components.patchmon_hass: debug` under `logger:` → `logs:` in
  `configuration.yaml`. The log then shows every request to PatchMon (path,
  HTTP status, duration), how many hosts were listed, which hosts had their
  details read again and why (no details yet, reported again, older than 6
  hours, refresh action, PatchMon event), which devices were added or removed,
  and every event from PatchMon with its type and host. Host names appear in
  it. The integration's own messages never contain the server address or the
  token, but lines from Home Assistant itself show the entry title, which
  contains the address; check before sharing.

## Known limitations

- Only PatchMon 2.x is supported (tested with 2.1.8).
- Push only works when PatchMon is in the same local network as Home
  Assistant. Without push, changes arrive with the next poll.
- Events sent while Home Assistant is offline are lost; the sensors catch up
  with the next poll.

## Removal

1. **Settings → Devices & services → PatchMon** → three-dot menu →
   **Delete**. This removes all devices and entities of that server.
2. Optional: **Settings → Marketplace** → **PatchMon** → three-dot menu →
   **Uninstall**, then restart Home Assistant.
3. Delete the API token in PatchMon (**Settings → API integrations →
   Scoped Credentials**).
4. If you used push, delete the destination in PatchMon (**Reporting →
   Destinations**).

## License

[MIT](LICENSE)
