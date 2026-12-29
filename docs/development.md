[← Back to the README](../README.md)

# How It Works & Development

## How It Works

The application is built with a Python backend and a vanilla JavaScript frontend.

*   **Backend:** A `FastAPI` server that handles API requests, fetches data from Toyota's servers using the `pytoyoda` library, enriches trips with addresses (reverse geocoding) and outdoor temperatures (weather history) in the background, publishes data to an MQTT broker, and serves the web interface.
*   **Frontend:** A clean HTML, CSS, and JavaScript interface that uses Chart.js for graphing and Leaflet/OpenStreetMap for maps, and communicates with the backend via a REST API.
*   **Data Storage:**
    *   **`data/mytoyota.db`**: An SQLite database that stores all historical trip and vehicle reading data.
    *   **`data/vehicle_data.json`**: A cache file holding the latest live data polled from the vehicle to ensure the dashboard loads quickly.
    *   **`data/credentials.json`**: An encrypted file containing your connected services credentials.
    *   **`data/secrets.key`**: The encryption key for `credentials.json` (and domain-separated key material for signing dashboard session cookies).
    *   **`data/dashboard_users.json`**: Salted PBKDF2 password hashes and roles (`admin` / `viewer`) for dashboard user accounts when the login wall is enabled.
    *   **`data/user_config.yaml`**: Your settings. They override the defaults shipped in `backend/default_config.yaml`.

All persistent application data is stored within the `data/` directory, making backups and Docker volume management simple.

## Running the Tests

Set up the project [without Docker](installation.md#without-docker-manualdevelopment), then:

```bash
pip install pytest pytest-asyncio
python -m pytest
```

The `Tests` workflow runs them for every pull request and every push to `main`. The badge in the README shows the latest result for `main`.

## Demo Data & Screenshots

`tools/demo/create_demo.py` creates a separate copy of the dashboard with synthetic vehicles and more than a year of generated trips between landmarks in and around Munich. Use it to try things out without a car (including PHEV and BEV data), or to retake the screenshots in `docs/screenshots`:

```bash
python tools/demo/create_demo.py /tmp/demo           # Corolla Hybrid (default, used for screenshots)
python tools/demo/create_demo.py /tmp/demo --phev    # RAV4 Plug-in Hybrid (pure-EV + mixed trips)
python tools/demo/create_demo.py /tmp/demo --bev     # Toyota bZ4X (battery electric)
python tools/demo/create_demo.py /tmp/demo --all     # All three vehicles in one dashboard
cd /tmp/demo
ALLOW_UNSECURE=true python -m uvicorn backend.main:app
```

On Windows, the script prints the matching start command for the Command Prompt and PowerShell.

The script only writes to a new or empty folder, or replaces a demo it created earlier, so your own data is safe. The routes in `tools/demo/roads.json` come from [OSRM](https://project-osrm.org/) and are based on data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Running in Home Assistant as an Add-on

The published image can run as a Home Assistant add-on, see [myvehicle-dashboard-ha-app](https://github.com/stone17/myvehicle-dashboard-ha-app). The add-on's `config.yaml` has to set two environment variables:

*   `APP_DATA_DIR: /data`: the folder Home Assistant keeps for the add-on and includes in its backups.
*   `APP_INSTALL_CHANNEL: addon`: turns off the dashboard's own update check, because Home Assistant announces and installs updates. Also applies the defaults in `backend/addon_default_config.yaml`, which turn on *Home Assistant extras* and set the MQTT host to `core-mosquitto`, and accepts Home Assistant Ingress sessions forwarded by the Supervisor proxy (`172.30.32.2`).

With `APP_INSTALL_CHANNEL: addon`, the dashboard also reads two switches from `/data/options.json`, which Home Assistant writes from the add-on's Configuration tab before every start:

*   `require_login` (default `true`): `false` disables the login wall, like `ALLOW_UNSECURE=true`.
*   `reset_accounts` (default `false`): deletes all dashboard accounts at the next start, once each time it is turned on.

Home Assistant only offers an update when `version` in `config.yaml` changes, and pulls the image tag with that name. The right value is in the `org.opencontainers.image.version` annotation and label (and `io.hass.version` label) of the `latest` image.

## Publishing a Release

For maintainers: bump `__version__` in `backend/version.py` and push it to `main`. The `Release` workflow first runs the `Docker image` workflow — which runs the tests, starts the image once to check it, and publishes it to `ghcr.io` with the version tag (plus `latest` for full releases) — and then creates the `vX.Y.Z` tag and a GitHub release with generated notes. Versions with a suffix such as `1.0.0-beta1` are published as pre-releases.

The `Docker image` workflow also runs daily and rebuilds the latest release's image when PyPI has a newer pytoyoda. If the tests fail with that pytoyoda, nothing is published and the previous image stays. A rebuild moves the `X.Y.Z` and `latest` tags and is also published as `X.Y.Z.N`, so use at most three numbers in `__version__`. Pull requests build and test the image without publishing.
