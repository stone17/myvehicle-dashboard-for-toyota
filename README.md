# Dashboard for Toyota Vehicles

[![Tests](https://github.com/stone17/myvehicle-dashboard-for-toyota/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/stone17/myvehicle-dashboard-for-toyota/actions/workflows/tests.yml?query=branch%3Amain)
[![Release](https://img.shields.io/github/v/release/stone17/myvehicle-dashboard-for-toyota)](https://github.com/stone17/myvehicle-dashboard-for-toyota/releases/latest)
[![License](https://img.shields.io/github/license/stone17/myvehicle-dashboard-for-toyota)](LICENSE)

An independent, self-hosted dashboard for Toyota vehicles, **made to work with Home Assistant**. It shows live status, trip history and driving statistics in its own web interface, and publishes the car's data to Home Assistant over MQTT. Install it as a [Home Assistant app](#home-assistant-os) (add-on) or run it [with Docker](#docker).

![Dashboard with current statistics, distance chart, vehicle status and location](docs/screenshots/dashboard.png)

## Features

*   **Live status:** Odometer, fuel, range, doors, windows, climate and the car's location on a map.
*   **Trip history:** Every trip with its GPS route, addresses and outdoor temperature. Filter by date, country or map area, and export to CSV.
*   **Driving statistics:** Trends, distributions and correlations, for example how the temperature affects fuel consumption.
*   **Compare trips:** Finds routes you drive repeatedly and shows how each trip did.
*   **Service reminder:** Estimates when the next service is due from how much you drive.
*   **Home Assistant:** Entities appear automatically through MQTT discovery, including trip insights, a location tracker and an event for every new trip. [Domoticz](docs/domoticz.md) works too, and so does running it on its own.
*   **Remote control (opt-in):** Lock, unlock and start the climate. Off by default.
*   **Made for everyday use:** Works on phones, light and dark theme, five languages, metric and imperial units, optional user accounts.

See [all features](docs/features.md) for the details.

## Screenshots

**Trip history**

![Trip list next to a map of the selected trip, with highway, EV driving and driving events marked](docs/screenshots/trips.png)

| Driving statistics | Compare trips |
|:---:|:---:|
| [![Driving statistics](docs/screenshots/statistics.png)](docs/screenshots/statistics.png) | [![Compare trips](docs/screenshots/compare-trips.png)](docs/screenshots/compare-trips.png) |

**On a phone**

![Navigation menu, trip map and statistics on a phone](docs/screenshots/mobile.png)

The screenshots use a synthetic demo vehicle and generated trips.

## Quick Start

There are two ways to run the dashboard. It is the same in both, and both run on `amd64` and `arm64`, e.g. a Raspberry Pi 4 or 5 with a 64-bit system.

### Home Assistant OS

1.  Add the app repository to Home Assistant:

    [![Add this repository to your Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fstone17%2Fmyvehicle-dashboard-ha-app)

2.  Install **Dashboard for Toyota Vehicles** from the app store and start it.
3.  Click **Open Web UI** (or turn on **Show in sidebar**), go to **Settings** and enter the username and password of your Toyota connected services account.

Home Assistant tells you about updates and can include the dashboard in its backups. If you run Home Assistant itself as a plain Docker container, it has no app store; use Docker for the dashboard as well.

### Docker

You need Docker with Docker Compose.

1.  Create a folder with this `compose.yaml` in it:

    ```yaml
    services:
      mytoyota_dashboard:
        image: ghcr.io/stone17/myvehicle-dashboard-for-toyota:latest
        container_name: mytoyota_dashboard
        ports:
          - "8000:8000"
        volumes:
          - ./data:/app/data
        environment:
          # No login: only use this on a trusted network. Set to false to enable user accounts.
          - ALLOW_UNSECURE=true
        restart: unless-stopped
    ```

2.  Start it:

    ```bash
    docker compose up -d
    ```

3.  Open `http://localhost:8000`, go to **Settings** and enter the username and password of your Toyota connected services account.

To update later, run `docker compose pull` and then `docker compose up -d`.

### Next Steps

*   [First-time setup](docs/installation.md#first-time-setup), including how to import your past trips.
*   [Show the car in Home Assistant](docs/home-assistant.md#requirements) by connecting the dashboard to your MQTT broker.

## Documentation

| Page | What's in it |
|---|---|
| [Features](docs/features.md) | Everything the dashboard can do |
| [Installation](docs/installation.md) | Home Assistant app, Docker image, building it yourself, running without Docker, updating, first-time setup |
| [Configuration](docs/configuration.md) | All settings and the update check |
| [Login wall & user accounts](docs/access-control.md) | Sign-in, roles, password reset |
| [Home Assistant](docs/home-assistant.md) | All entities and example automations |
| [Control via MQTT](docs/mqtt-commands.md) | Refresh data, change the polling schedule, send vehicle commands |
| [Domoticz](docs/domoticz.md) | Setup and an example script |
| [How it works & development](docs/development.md) | Architecture, stored data, tests, releases |

> **Privacy:** Address and weather lookups send trip coordinates and timestamps to the selected provider. Both are on by default and can be switched off in the settings.

## Support

Found a bug or missing something? [Open an issue](https://github.com/stone17/myvehicle-dashboard-for-toyota/issues).

<a href="https://www.buymeacoffee.com/mxpwr" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/default-orange.png" alt="Buy Me A Coffee" height="41" width="174"></a>

---

**Disclaimer:** This project is an independent, community-created tool. It is not affiliated with, endorsed by, or in any way officially connected to Toyota Motor Corporation. All product names, logos, and brands are property of their respective owners.
