# Lissy Library — Home Assistant Integration

Tracks borrowed items from a Lissy-based public library system.

> **Disclaimer:** This project is an independent, community-developed integration and is not affiliated with, endorsed by, or officially supported by sdt.net AG, BIBLIS, or the LISSY system. All product names and trademarks are the property of their respective owners.

> **Note:** Parts of this code were written and reviewed with the help of AI coding agents (opencode).

## Features

- **Sensors** for each borrowed item (state = due date)
- **Summary sensors**: total borrowed count, next due date
- **Card barcode image** (opt-in): renders your library card number as a Code39 barcode, so it can be scanned at the library desk
- **Calendar** entity with all loan deadlines
- **Service** `lissy.renew` to renew items directly from HA
- **Multiple accounts**: set up as many library accounts and portals as you use — each one gets its own device and entities

Loan data refreshes automatically every 4 hours; renewals always contact
the portal live.

## Installation

Requires **Home Assistant 2026.9 or newer**.

### Marketplace (Home Assistant 2026.11 or newer)

Since Home Assistant 2026.11, HACS is built in as the **Marketplace**
(Settings → Marketplace).

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jd1&repository=ha-lissy&category=integration)

1. Click the badge — it opens your own instance and takes you to this
   repository in the Marketplace
2. Install **Lissy Library** (requires a connected GitHub account, as this
   repository is not in the default catalog yet)
3. Restart Home Assistant
4. Go to **Settings → Devices & Services → Add Integration** and search for *Lissy*

If the badge doesn't work, add the repository manually: open
**Settings → Marketplace**, use the menu (⋮) → **Add from link** with
`https://github.com/jd1/ha-lissy`, then install and restart.

### Legacy: HACS (Home Assistant 2026.9–2026.10)

On Home Assistant 2026.10 and older, HACS is a separate custom integration
you install from [hacs.xyz](https://hacs.xyz) first.

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=jd1&repository=ha-lissy&category=integration)

1. Click the badge — it opens your own instance and takes you to this
   repository in HACS
2. Install **Lissy Library**
3. Restart Home Assistant
4. Go to **Settings → Devices & Services → Add Integration** and search for *Lissy*

If the badge doesn't work, add the repository manually: in **HACS**, open
the menu (⋮) → **Custom repositories** and add `https://github.com/jd1/ha-lissy`
with category **Integration**, then install and restart.

## Manual Installation

Copy `custom_components/lissy/` into your HA `config/custom_components/` folder and restart.

## Configuration

During setup you will be asked for:

| Field | Description |
|---|---|
| Username | Your library card number (the number printed on or under your library card, sometimes labeled *Benutzernr.* in the portal) |
| Password | The PIN or password you use to log in at the portal — not an email address or a separate app account |
| Base URL | Your library's Lissy portal address: the page where you log in to manage your loans online. It must end with `lissy/lissy.ly` (e.g. `https://<your-library>.lissy.ly/lissy/lissy.ly`) |
| Show library card barcode | Optional toggle; creates the barcode image entity (`image.…_barcode`). See [Options](#options) for the details |

## Options

Open **Settings → Devices & Services → Lissy → Configure**:

| Option | Description |
|---|---|
| Show library card barcode | Off by default, also offered during initial setup. When enabled, an image entity (`image.…_barcode`) is created that renders the number encoded on your library card — the portal's canonical number (leading zeros included) when the portal displays it, otherwise the configured username. Lowercase letters are encoded as uppercase; numbers containing characters outside the Code39 alphabet (A-Z, 0-9, space, `- . $ / + %`) are rejected and the entity is not created. |

## What gets created

After setup, your Lissy account appears as a device with these entities
(adjust the entity ids to your account name):

| Entity | State | What it's for |
|---|---|---|
| One sensor per borrowed item, named after the title | Due date | Track each loan; attributes include `days_until_due`, `renewals`, `media_type`, `note`, and the result of the last renewal (`last_renew_ok`, `last_renew_reason`) |
| `sensor.…_borrowed` (diagnostic) | Number of borrowed items | Overview; attributes include `items`, `restrictions` and `last_renew_failed` |
| `sensor.…_next_due` (diagnostic) | Earliest due date | Build "due soon" automations from; attributes include `title` and `days_until_due` |
| `calendar.…` | All loan deadlines | Add to a dashboard or show the library deadlines in a calendar view |
| `image.…_barcode` (opt-in) | — | The Code39 barcode of your card number for desk scanning |

Item sensors appear and disappear automatically as you borrow and return
items — a missing sensor simply means the loan is no longer on your account.
If renewals fail unexpectedly, check the `restrictions` attribute on
`sensor.…_borrowed`: the portal reports account restrictions there (for
example a blocked account), and those prevent renewals.

## Services

### `lissy.renew`

Renews borrowed items — either a single loan or the whole account.

| How you use it | Effect |
|---|---|
| Target an item sensor entity | Renews that specific item only |
| Leave the entity target empty and set the **Device** field to your Lissy account | Renews all loans for that account |

### Examples

Get notified when your next loan is due within 2 days:

```yaml
automation:
  - alias: Lissy — loan due soon
    trigger:
      - platform: time
        at: "09:00:00"
    condition:
      - condition: template
        value_template: >-
          {{ state_attr('sensor.next_due', 'days_until_due') | int(99) <= 2 }}
    action:
      - action: notify.notify
        data:
          message: >-
            Library loan "{{ state_attr('sensor.next_due', 'title') }}"
            is due in
            {{ state_attr('sensor.next_due', 'days_until_due') }} day(s).
```

Renew a single item (an item sensor of your account):

```yaml
action: lissy.renew
target:
  entity_id: sensor.the_hobbit
```

Renew every loan on the account — set the **Device** field instead of an
entity target (in the UI: **Developer Tools → Actions → `lissy.renew`**,
pick your Lissy account under **Device**).

## Automatic renewal

Import the blueprint
[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fjd1%2Fha-lissy%2Frefs%2Fheads%2Fmain%2Fblueprints%2Fautomation%2Flissy_auto_renew.yaml)

or copy `blueprints/automation/lissy_auto_renew.yaml` from this repository into your HA `config/blueprints/automation/` folder.

Go to **Settings → Automations → Blueprints** and create an automation from **Lissy — Auto-renew loans**.

The blueprint runs daily at a configurable time and calls `lissy.renew` only when at least one item is due within the configured number of days (default: 3). It uses the `days_until_due` attribute exposed by each item sensor.

## Troubleshooting

Errors you may see during setup:

| Error | What to try |
|---|---|
| *Invalid credentials* | Use your library card number and the password/PIN you use on the library portal itself. Try logging in there first — if it doesn't work there, it won't work here either. If you recently changed your password on the portal, update it here. |
| *Cannot connect to library portal* | Check that the Base URL opens in a browser and that your Home Assistant has internet access. |
| *The URL must end with `lissy/lissy.ly`* | Copy the full portal address, including the `lissy/lissy.ly` path — not just the library's homepage. |
| *…cannot be encoded as Code39* | Your account number contains characters the Code39 barcode doesn't support. Turn off **Show library card barcode** to continue without it, or change it later under Options. |

If you changed your password or PIN on the library portal, Home Assistant
will ask you to re-enter it — look for the request under **Settings →
Devices & Services → Lissy** (it also shows up as a notification).

If sensors stay empty or updates fail, check **Settings → System → Logs** for `lissy` entries after enabling debug logging for the integration, and [open an issue](https://github.com/jd1/ha-lissy/issues) with what you see.

## Development

A Docker Compose setup is included for local testing:

```bash
./scripts/start-ha.sh
```

Opens Home Assistant at http://localhost:8123 with the integration mounted read-only from `custom_components/`.
The start script pulls the latest `:stable` image first, so each run tests against the current Home Assistant release.
Changes to source files take effect after restarting the HA container (`docker compose restart homeassistant`).

To inspect what the scraper actually sees (label variants, table quirks, the Benutzernr. placement), run `uv run scripts/dump-portal.py` — it performs the same read-only login + loans fetch and saves every page under `portal-dump/`. It needs no Home Assistant installation and never touches the renew flow.
