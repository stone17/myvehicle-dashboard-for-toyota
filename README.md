# Dashboard for Toyota Vehicles

An independent, self-hosted dashboard for Toyota vehicles, **made to work with Home Assistant**. It shows live status, trip history, and driving statistics in its own web interface, and publishes the car's data to Home Assistant over MQTT.

## Made for Home Assistant

Basic readings like odometer and fuel level don't tell you much about how the car is used. This dashboard records every trip and passes what it learns on to Home Assistant:

*   **No YAML needed for the entities:** They appear through MQTT auto-discovery, grouped under one device per car. You choose which ones to publish.
*   **Trip insights as sensors:** The last trip with addresses, consumption, EV share and score, plus distance, consumption and EV share over the last 30 days.
*   **An event for every new trip:** Use it to trigger automations, for example a notification after a trip with high fuel consumption.
*   **Your car on the map:** A location tracker that also works with Home Assistant zones.
*   **Control from Home Assistant:** A button to fetch fresh data, and MQTT commands to change the polling schedule.
*   **Long-term statistics:** Turn on *Home Assistant extras* in the MQTT settings for statistics, unit conversion and an online/offline status.

You need an MQTT broker and the MQTT integration in Home Assistant. See [Home Assistant via MQTT](#home-assistant-via-mqtt) for all entities and an example automation.

Not using Home Assistant? The dashboard also runs fully on its own, and [Domoticz](#using-mqtt-with-domoticz) is supported too.

## Features

### Vehicle & Trips

*   **Live Dashboard:** Current vehicle stats such as odometer, fuel level, range, EV distance and highway share, plus the car's location on an OpenStreetMap map. Choose which tiles to show.
*   **Historical Charts:** Interactive dual-axis charts of daily distance, fuel consumption, EV ratio, and more.
*   **Detailed Vehicle Status:** A compact, icon-driven panel showing the status of doors, windows, hood, and trunk.
*   **Climate & Heaters:** View cabin temperature, target/preset temperature, front/rear defrosters, steering wheel heater, and per-seat heater levels (*Off / Low / Medium / High*).
*   **Opt-In Remote Vehicle Control (Write-Back):** Read-only by default. When the login wall is active (`ALLOW_UNSECURE=false`) and write-back is enabled in Settings, Full Access users can lock/unlock doors and trunk, wake/refresh status, and start/update/stop climate with bundled temperature and heater options.
*   **Trip History:** A sortable, filterable table of all your trips with configurable, reorderable columns. Click a trip to see its GPS route on the map, and step through trips with *Prev / Next*.
*   **Map Analysis Tools:** Filter trips by drawing an area (or separate start/end areas) on the map, filter by country, and show a heatmap of the selected trips.
*   **CSV Export:** Export the filtered trip list, including the outdoor temperature, to CSV.
*   **Notifications:** View the notifications the vehicle reported.

### Driving Statistics

*   **Shared Time Range Picker:** One-click presets (*7D, 30D, 90D, YTD, 1Y, All*), a custom date range, and arrows to step back or forward a period. It is used on both the Statistics and Trip History pages.
*   **KPI Overview:** Trip count, average consumption, total distance, EV share (distance and time), average speed, and driving score for the selected range.
*   **Trend Over Time:** Any metric per day or per trip, with 7-day and 30-day rolling averages, the period average, and an optional second metric to compare against.
*   **Trip Distribution:** A histogram of any metric showing median and typical (25–75%) range, or a breakdown by weekday, hour of day, month, or day vs. night.
*   **Factor Comparison:** A scatter plot of any two metrics (e.g. outdoor temperature vs. fuel consumption) with a trendline, binned averages, and the correlation coefficient.
*   **Parameter Correlations:** Pick a parameter (fuel consumption by default) or *All Combinations*, then click *Compute Correlations*. You get a table with Pearson *r*, Spearman *ρ*, *R²*, strength, and trip count for every factor. Click a row to plot that pair.
*   **Outlier Handling:** *Hide Outliers* (on by default) removes extreme values, such as very short trips with huge L/100km readings, from the scatter plot and correlations. Trendlines are clipped to physically valid ranges.

### Compare Trips

*   **Repeated Trips:** Finds trips you drove more than once between the same start and stop, and shows how often. A radius (50 m to 1 km, 100 m by default) decides how close two starts or stops must be to count as the same place, and the way back can count as the same trip. All recorded trips are used unless you pick a time range.
*   **Map:** Shows both places and the GPS tracks of up to 200 trips, so detours stand out. Click a track or a trip in the list to highlight it.
*   **Statistics per Route:** Averages, typical ranges and the distribution of any metric, any metric against another parameter (fuel consumption over outdoor temperature by default), and every single trip compared with the median.

### Weather & Location Enrichment

*   **Outdoor Temperature per Trip:** The average outdoor temperature along each trip is fetched automatically for new trips from a weather-history provider. It is available on every Statistics chart, in the correlation table, and as a Trip History column. Providers are [Open-Meteo](https://open-meteo.com/) (free, no API key, default), Visual Crossing, and OpenWeatherMap. Missing temperatures can be backfilled from the Settings page.
*   **Reverse Geocoding:** Trip start/end coordinates are converted to street addresses with Nominatim (free, default), OpenCage, or Google Maps. Includes a provider tester and backfill buttons.

### Integration & Operation

*   **Data Import & Backfill:** Import trip history from a CSV file exported from the Toyota app, or backfill historical data directly from the Toyota API.
*   **MQTT Integration:** Publish vehicle data and trip insights to [Home Assistant](#home-assistant-via-mqtt) through MQTT auto-discovery. Also works with [Domoticz](#using-mqtt-with-domoticz) and other MQTT-based systems.
*   **Dynamic Control via MQTT:** Trigger data refreshes and control application settings (like polling frequency) via MQTT commands.
*   **Configurable Polling:** Set the data refresh schedule to a fixed interval or a specific time of day.
*   **Secure Credential Management:** Securely save your connected services username and password via the web interface. Credentials are encrypted on disk, and API keys are masked in the UI and logs.
*   **Optional Login Wall & Role-Based Accounts:** Enable sign-in via `ALLOW_UNSECURE=false` in Docker Compose with **Full Access** (`admin`) and **View-Only** (`viewer`) accounts; remote vehicle control is refused whenever `ALLOW_UNSECURE=true`.
*   **Localization & Units:** UI in English, German, Spanish, French, and Dutch. Metric, imperial (US) or imperial (UK) units (including °C/°F), and a configurable timezone.
*   **Responsive UI:** Collapsible sidebar on desktop; on phones, a slide-in menu opened from the top-left button. Light and dark themes.
*   **Docker Support:** Ready-made image for `amd64` and `arm64`, or build it yourself with Docker Compose.
*   **Update Notifications:** Optionally checks GitHub once a day and shows a notification in the sidebar when new commits or a new release are available.

## Screenshots

> The screenshots use a synthetic demo vehicle and generated trips. They contain no real vehicle or location data.

**Dashboard**

![Dashboard](docs/screenshots/dashboard.png "Vehicle dashboard")

**Trip History** with route map and time range picker

![Trip History](docs/screenshots/trips.png "Trip history")

**Driving Statistics**: trend, distribution, factor comparison (outdoor temperature vs. fuel consumption), and parameter correlations

![Driving Statistics](docs/screenshots/statistics.png "Driving statistics")

**Mobile**: navigation menu, trip map, and statistics

![Mobile views](docs/screenshots/mobile.png "Mobile views")

**Weather settings**

![Weather settings](docs/screenshots/settings-weather.png "Weather & outdoor temperature settings")

---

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

---

## Installation and Usage

### Docker Image (Recommended)

The ready-made image is the easiest way to run the application. It is available for `amd64` and `arm64` (e.g. a Raspberry Pi 4 or 5 with a 64-bit system). You only need Docker with Docker Compose.

1.  **Create a folder** for the dashboard with this `compose.yaml` in it:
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
          # Set to false to enable the login wall & user accounts (required for remote vehicle control)
          - ALLOW_UNSECURE=true
        restart: unless-stopped
    ```

2.  **Start it:**
    ```bash
    docker compose up -d
    ```

3.  **Open** `http://localhost:8000` and follow the [First-Time Setup](#first-time-setup).

**Updating the image:**
```bash
docker compose pull
docker compose up -d
```

The image is published with every release. It is also rebuilt, usually within a day, when a new [pytoyoda](https://pypi.org/project/pytoyoda/) comes out, because Toyota changes its API often and pytoyoda follows quickly. The tag of the latest version (e.g. `:0.7.0`) gets the new pytoyoda as well.

**Switching from a self-built container:** replace `build: .` in your compose file with the `image:` line above and run the two update commands. Your `data` folder stays as it is.

### Build the Docker Image Yourself

Use this to run the newest commit instead of the latest release, or to change the code.

**Prerequisites:**
*   Docker
*   Docker Compose
*   Git

**Steps:**

1.  **Clone the repository:** 
    ```bash
    git clone https://github.com/stone17/myvehicle-dashboard-for-toyota.git
    cd myvehicle-dashboard-for-toyota
    ```

2.  **Build and run the container:** 
    ```bash
    docker-compose up -d --build
    ```
    or with docker version >2
    ```bash
    docker compose up -d --build
    ```

3.  **Open** `http://localhost:8000` and follow the [First-Time Setup](#first-time-setup).

**Updating the Application:**

To update to the latest version, simply run: 
```bash
git pull
docker-compose up -d --build
```
or with docker version >2
```bash
git pull
docker compose up -d --build
```

Every rebuild that includes new code also installs the newest [pytoyoda](https://pypi.org/project/pytoyoda/). pytoyoda is intentionally not pinned, because Toyota changes its API often and pytoyoda follows quickly. When only a new pytoyoda is out (the dashboard tells you, see [Update Check & Releases](#update-check--releases)), rebuild without the build cache:
```bash
docker compose build --pull --no-cache
docker compose up -d
```
For a manual installation, run `pip install --upgrade pytoyoda` and restart the app.

### Without Docker (Manual/Development)

**Prerequisites:**
*   Python 3.11+
*   Git

**Steps:**

1.  **Clone the repository** and navigate into the project directory.

2.  **Create and activate a virtual environment:**
    ```bash
    python -m venv venv
    # On Windows
    .\venv\Scripts\activate
    # On macOS/Linux
    source venv/bin/activate
    ```

3.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

4.  **Run the application:**
    ```bash
    uvicorn backend.main:app --reload
    ```

5.  **Open** `http://localhost:8000` and follow the [First-Time Setup](#first-time-setup).

### First-Time Setup

1.  Go to the **Settings** page.
2.  Enter your connected services credentials in the "Credentials Management" section and click "Save Credentials". The application can now fetch your vehicle data.
3.  Configure the polling interval.
4.  Optionally, configure the MQTT integration on the Settings page to connect to your home automation system.
5.  Optionally, set your timezone, unit system and language, and review the **Geocoding** and **Weather & Outdoor Temperature** sections.
6.  Go to the **Trip History** page and click *Fetch all* to retrieve your full trip history.
7.  Once the trips are imported, click *Fetch Missing Temperatures* in the **Weather & Outdoor Temperature** settings to add outdoor temperatures to existing trips. New trips get them automatically.

## Configuration

All application settings can be set in the **Settings** and are stored in the `data/user_config.yaml` file.
The defaults are in `backend/default_config.yaml` and should not be changed. Versions up to 0.6.0 kept them in `data/mytoyota_config.yaml`; if you changed that file, move your changes to `data/user_config.yaml`.
 
*   `logging_level`: Set the verbosity of the logs (e.g., `DEBUG`, `INFO`, `WARNING`).
*   `log_history_size`: The number of recent log lines to keep in memory for the web UI.
*   `api_retries`: Number of times to retry a failing API call.
*   `polling`: Configure the data refresh schedule.
    *   `mode`: Can be `interval` (poll every X seconds) or `fixed_time` (poll once per day at a specific time).
    *   `interval_seconds`: The interval for `interval` mode.
    *   `fixed_time`: The time for `fixed_time` mode (e.g., `"07:00"`).
*   `timezone`: IANA timezone used for all displayed dates and day boundaries (e.g., `Europe/Berlin`). Defaults to `UTC`.
*   `unit_system`: `metric` (km, L/100km, °C), `imperial_us` (miles, US MPG, °F) or `imperial_uk` (miles, UK MPG, °C).
*   `geocoding`: Reverse geocoding of trip addresses.
    *   `provider`: `nominatim` (free, default), `opencage` or `google_maps`.
    *   `opencage_api_key` / `google_maps_api_key`: API key for the selected provider.
*   `reverse_geocode_enabled`: Enable or disable converting trip coordinates into addresses.
*   `weather`: Outdoor temperature per trip.
    *   `enabled`: Fetch the average outdoor temperature for new trips automatically.
    *   `provider`: `open_meteo` (free, no API key, default), `visual_crossing` or `openweathermap`.
    *   `visual_crossing_api_key` / `openweathermap_api_key`: API key for the selected provider (OpenWeatherMap needs a *One Call 3.0* subscription for historical data).
*   `dashboard_sensors`: Choose which tiles appear in the dashboard's *Current Statistics* panel.
*   `remote_control`: Opt-in vehicle write-back settings (`enabled: false` by default so the dashboard stays strictly read-only). Requires `ALLOW_UNSECURE=false` (login wall active) and a Full Access (`admin`) account.
    *   `allow_locks` / `allow_climate`: Independently allow door/trunk lock commands and bundled V2 climate + defroster + steering/seat heater commands.
    *   `confirm_actions`: Ask for confirmation in the browser before sending a command.
    *   `auto_refresh_after_command` / `refresh_delay_seconds`: Schedule a lightweight targeted status refresh (5–120 s, default `15`) after a command is accepted.
    *   `allow_mqtt_commands`: Separate opt-in (`false` by default) allowing vehicle commands over the MQTT command topic.
*   `update_check`: GitHub update check (enabled by default, configurable in the **Updates** section of the settings).
    *   `enabled`: Check GitHub automatically.
    *   `interval_hours`: Hours between checks (1–720, default `24`). Failed checks are retried after one hour.
    *   `notify_on`: `commits` (notify about every new commit on the branch, default) or `releases` (only new releases). The ready-made Docker image always uses `releases`.
    *   `repository` / `branch`: Where to look for updates (default `stone17/myvehicle-dashboard-for-toyota`, `main`).
    *   `dismissed`: Set automatically when a notification is dismissed; it reappears as soon as something newer is published.

> **Privacy note:** Reverse geocoding and weather lookups send trip coordinates and timestamps to the selected third-party provider. Disable them in the settings if you don't want that. The update check only reads public data of the GitHub repository and of the pytoyoda package on PyPI; no personal or vehicle data is sent.

### Update Check & Releases

The running version is identified by `__version__` in `backend/version.py` plus the git commit it was built from. The commit is read from the `.git` directory that `git clone` + `docker compose up --build` copies into the image (no `git` binary needed). For images built without `.git`, pass it explicitly: `docker build --build-arg GIT_SHA=$(git rev-parse HEAD) .`

Each check compares that commit with the head of the configured branch (this works without any releases) and the latest GitHub release, falling back to the highest version tag, with `__version__` (this covers installs without git metadata).

It also compares the installed pytoyoda version with the latest release on PyPI. The installed version is shown in the sidebar under the app version and in the **Updates** section of the settings. When only pytoyoda is outdated, the notification says so and tells you how to update: pull the ready-made image, or rebuild your own without cache (see [Installation and Usage](#installation-and-usage)). A dashboard update takes precedence, since it brings the newest pytoyoda as well.

**Publishing a release (maintainers):** bump `__version__` in `backend/version.py` and push it to `main`. The `Release` workflow first runs the `Docker image` workflow — which runs the tests, starts the image once to check it, and publishes it to `ghcr.io` with the version tag (plus `latest` for full releases) — and then creates the `vX.Y.Z` tag and a GitHub release with generated notes. Versions with a suffix such as `1.0.0-beta1` are published as pre-releases.

The `Docker image` workflow also runs daily and rebuilds the latest release's image when PyPI has a newer pytoyoda. If the tests fail with that pytoyoda, nothing is published and the previous image stays. Pull requests build and test the image without publishing.

### Dashboard Access & Login Wall

The login wall is controlled by the `ALLOW_UNSECURE` environment variable (`ALLOW_INSECURE` works too):

*   `ALLOW_UNSECURE=true` (the default in `compose.yaml` / `docker-compose.yml`): no login prompt, so only use it on a trusted network. **Remote vehicle control (write-back) is refused** in this mode: the Settings page explains why, the API answers `403`, and MQTT vehicle commands are ignored.
*   `ALLOW_UNSECURE=false` (also the default when the variable is unset): the login wall is active. There is **no hardcoded default username or password**—on your first visit, `/login` opens a one-time **Create Admin Account** screen where you choose your initial **Full Access** (`admin`) username and password (at least 8 characters). Once that account exists, the setup screen closes permanently.

**Account roles** (managed under **Settings → Dashboard Access & Security**):
*   **Full Access (`admin`)**: Full access to all pages, polling/backfills, system settings, logs, user account management, and (when enabled in Settings) remote vehicle control. The last remaining `admin` account cannot be deleted or demoted.
*   **View Only (`viewer`)**: Can view the Dashboard, Trip History (including CSV export), Driving Statistics, and Notifications, and can change the display language, theme, and their own password—but cannot change system settings, view logs/raw responses, trigger Toyota API fetches, or send remote vehicle commands.

**Optional environment variables:**
*   `DASHBOARD_ADMIN_USER` + `DASHBOARD_ADMIN_PASSWORD` (at least 8 characters): automatically bootstrap the first `admin` account on startup when no accounts exist yet in `data/dashboard_users.json`.
*   `SESSION_TTL_HOURS`: how long a sign-in session lasts in hours (default `168` / 7 days, clamped `1`–`8760`).

Accounts are stored in `data/dashboard_users.json` with salted PBKDF2-HMAC-SHA256 password hashes (`0600` permissions on Linux/macOS). Behind an HTTPS reverse proxy, forward `X-Forwarded-Proto` so the session cookie is marked `Secure`, and preserve the original `Host` (or send `X-Forwarded-Host`).

**Changing or resetting a password:**
1.  **While signed in (any user):** Go to **Settings → Dashboard Access & Security → Change My Password** (also signs out any other open sessions for your account).
2.  **Reset by another admin:** A Full Access user can go to **Settings → Dashboard Access & Security → User Accounts**, click **Reset Password** next to the account, enter a new password, and click **Save**.
3.  **Locked out of the only admin account (host recovery):** Delete `./data/dashboard_users.json` from the mounted `data` folder on the host and reload `/login` (no container restart required). `/login` will re-open the **Create Admin Account** setup screen while keeping your trip database, `user_config.yaml`, and encrypted Toyota `credentials.json` untouched.

## Home Assistant via MQTT

The dashboard announces its entities through MQTT auto-discovery, so they appear in Home Assistant (and Domoticz) automatically. Pick them under **Settings → MQTT Settings → Sensors to Publish**. Besides the basic readings, these show what the car is actually doing, based on the dashboard's trip database:

| Entity | Type | What it shows |
|---|---|---|
| Last Trip | sensor | Distance of the most recent trip; attributes: start/end time and address, duration, average and max speed, fuel consumption, EV distance and share, highway share, score, outside temperature |
| Distance (30 days) | sensor | Distance driven in the last 30 days; attributes: trip count, active days, consumption, EV share, highway share, average speed, score, temperature |
| Fuel Consumption (30 days) | sensor | Distance-weighted consumption over the last 30 days |
| EV Share (30 days) | sensor | Share of the distance driven electrically in the last 30 days |
| Location on Map | device_tracker | The car's last known position on the Home Assistant map and for zone automations (Home Assistant only) |
| New Trip Event | event | Fires once for every newly recorded trip, with the same details as *Last Trip* (Home Assistant only) |
| Poll Now Button | button | Fetches fresh data from Toyota immediately |
| Climate Status | sensor | Current HVAC state (`stopped`, `starting`, `running`, `stopping`); attributes: `is_on`, `using_preset`, `duration_minutes`, `front_defroster`, `rear_defogger`, `steering_heater`, `seat_heaters` |
| Cabin Temperature | sensor | Live measured cabin temperature while climate is active (°C or °F) |
| Climate Target Temperature | sensor | Active target temperature, or saved preset target temperature when stopped (°C or °F) |
| Last Notification | sensor | Text of the newest notification Toyota sent for the car, e.g. that a door is not locked; attributes: full `message`, `date`, `category`, `type` |

Units follow the dashboard's unit system; the attributes also list the units used. New trips are only known after a poll, so the event fires when the trip is fetched, not the moment the car stops. Each event is retried on later polls until the broker confirms it, so it is not lost if the broker drops out; in rare cases the same trip can be announced twice (the `trip_id` attribute stays the same). After an outage, at most 10 trips are announced per poll, oldest first. Trips recorded while the event is switched off are not announced later.

*Last Notification* keeps showing the newest message until another one arrives, so it does not tell you whether the problem still exists; use *Lock Status* for that. New notifications are picked up at the next poll. Messages over 255 characters are shortened in the state, the `message` attribute has the full text.

**Home Assistant extras** (MQTT settings, off by default) add state and device classes to the sensors, which gives you long-term statistics and unit conversion in Home Assistant, and an online/offline status (`<base_prefix>/status`, using an MQTT last will) so the entities show as unavailable while the dashboard is down. Leave it off if you use Domoticz: Domoticz may give existing devices a different type when these fields appear. Without the extras, the existing entities are published exactly as before.

Example automation that reacts to the trip event:

```yaml
automation:
  - alias: "Notify about thirsty trips"
    triggers:
      - trigger: state
        entity_id: event.my_car_trip
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.fuel_consumption | float(0) > 7 }}"
    actions:
      - action: notify.mobile_app_phone
        data:
          message: >
            {{ trigger.to_state.attributes.distance }} {{ trigger.to_state.attributes.distance_unit }} at
            {{ trigger.to_state.attributes.fuel_consumption }} {{ trigger.to_state.attributes.consumption_unit }}
            ({{ trigger.to_state.attributes.end_address }})
```

Example automation that forwards Toyota's notifications. It triggers on the `date` attribute, so the same message sent twice is forwarded twice; the condition avoids a repeat after a Home Assistant restart:

```yaml
automation:
  - alias: "Forward car notifications"
    triggers:
      - trigger: state
        entity_id: sensor.my_car_last_notification
        attribute: date
    conditions:
      - condition: template
        value_template: >
          {{ trigger.from_state is not none and trigger.to_state is not none
             and trigger.from_state.state not in ['unknown', 'unavailable']
             and trigger.to_state.state not in ['unknown', 'unavailable'] }}
    actions:
      - action: notify.mobile_app_phone
        data:
          message: "{{ trigger.to_state.attributes.message }}"
```

## Dynamic Control via MQTT (Recommended)

The application can listen for commands on a dedicated MQTT topic to trigger actions or dynamically change settings. This is the recommended method for integrating with home automation systems as it's flexible and doesn't require opening extra ports in your firewall.

*   **Command Topic:** `<mqtt_base_topic>/command`
*   **Payload Format:** A JSON object.

**Example 1: Triggering an immediate data refresh**

Publish this payload to force the application to poll for new data immediately. This is useful for getting the latest status on demand from your automation system.

*   **Payload:**
    ```json
    {
      "command": "force_poll"
    }
    ```

**Example 2: Changing the polling schedule**

Publish this payload to change a setting, such as the polling frequency.

*   **Payload:**
```json
{
  "setting": "polling",
  "value": {
    "mode": "interval",
    "interval_seconds": 300
  }
}
```

**Example 3: Locking the vehicle or starting climate (opt-in)**

Vehicle commands are refused unless the login wall is active (`ALLOW_UNSECURE=false`) **and** both **Enable Remote Vehicle Control** and **Allow Remote Commands via MQTT** are switched on in Settings. Anyone who can publish to the command topic can then act on the car, so secure your broker first.

Supported commands: `door_lock`, `door_unlock`, `trunk_lock`, `trunk_unlock`, `climate_start`, `climate_stop`. Every command needs the `vin`. `climate_start` also takes `temperature_c` (15–30), `duration` (1–60 minutes), `front_defroster`, `rear_defogger`, `steering_heater` (true/false), `seat_heaters` (`driver_seat`, `passenger_seat`, `rear_driver_seat`, `rear_passenger_seat` set to `off`/`low`/`medium`/`high`) and `save_settings`.

*   **Payload:**
```json
{
  "command": "climate_start",
  "vin": "YOURVIN",
  "temperature_c": 21.5,
  "steering_heater": true,
  "seat_heaters": {"driver_seat": "medium"}
}
```

### Example: Integrating with Domoticz

You can create a Lua script in Domoticz to automatically adjust the dashboard's polling rate based on the status of your car charger.

**Prerequisites:**
*   A device in Domoticz representing your car charger (e.g., a switch that is `On` when charging).
*   The `mosquitto-clients` package (which includes `mosquitto_pub`) must be installed on the system running Domoticz.

**Steps:**

1.  **Create a Lua Event Script:** In Domoticz, navigate to **Setup -> More Options -> Events** and create a new **Lua** script with the **Device** event type.

2.  **Add the Script Logic:** Paste the following code into the script editor.

    ```lua
    -- script_device_dashboard_polling.lua
    -- This script dynamically changes the vehicle-dashboard polling rate via MQTT
    -- based on the status of a car charger device.

    -- =========================================================================
    -- =====                USER CONFIGURATION - CHANGE THIS!                =====
    -- =========================================================================

    -- The IP address or hostname of your MQTT Broker
    local mqtt_broker_ip = "192.168.1.100"
    local mqtt_broker_port = "1883"
    -- local mqtt_user = "myuser" -- Uncomment and set if your broker requires authentication
    -- local mqtt_pass = "mypass" -- Uncomment and set if your broker requires authentication

    -- The base topic configured in the dashboard's MQTT settings
    local dashboard_base_topic = "vehicle"

    -- The EXACT name of your car charger switch device in Domoticz
    local charger_device_name = "Car Charger" 

    -- The polling interval in seconds when charging IS active
    local high_frequency_interval = 300 -- 5 minutes

    -- The polling interval in seconds when charging IS NOT active
    local normal_frequency_interval = 3600 -- 1 hour

    -- =========================================================================
    -- =====                      SCRIPT LOGIC - NO NEED TO EDIT             =====
    -- =========================================================================

    commandArray = {}

    -- The devicechanged table is only populated on a device event.
    if (devicechanged) then
        if devicechanged[charger_device_name] then
            local command_topic = string.format("%s/command", dashboard_base_topic)
            local payload

            if devicechanged[charger_device_name] == 'On' then
                print(string.format("Car charging started. Setting dashboard polling to %d seconds via MQTT.", high_frequency_interval))
                payload = string.format('{"setting": "polling", "value": {"mode": "interval", "interval_seconds": %d}}', high_frequency_interval)
            elseif devicechanged[charger_device_name] == 'Off' then
                print(string.format("Car charging stopped. Resetting dashboard polling to %d seconds via MQTT.", normal_frequency_interval))
                payload = string.format('{"setting": "polling", "value": {"mode": "interval", "interval_seconds": %d}}', normal_frequency_interval)
            end

            if payload then
                local auth_string = ""
                if mqtt_user and mqtt_pass then
                    auth_string = string.format('-u "%s" -P "%s"', mqtt_user, mqtt_pass)
                end
                
                local mqtt_command = string.format(
                    "mosquitto_pub -h %s -p %s %s -t '%s' -m '%s'",
                    mqtt_broker_ip, mqtt_broker_port, auth_string, command_topic, payload
                )
                
                os.execute(mqtt_command)
            end
        end
    end

    return commandArray
    ```

3.  **Customize and Save:**
    *   Update the variables in the `USER CONFIGURATION` section of the script to match your MQTT broker and Domoticz setup.
    *   Save and enable the script.

Now, whenever your charger device turns on or off in Domoticz, it will publish a command to the dashboard's MQTT topic to update its polling interval.

## Dynamic Polling Control via API (Alternative)

The application exposes an API endpoint (`POST /api/settings/polling`) that allows for dynamic control over the data polling schedule. This is particularly useful for integrating with home automation systems to increase the polling frequency only when needed (e.g., when your car is charging) and reduce it at other times to save resources and API calls.

## Using MQTT with Domoticz

Here’s how to get your vehicle’s sensors to appear automatically in Domoticz.

### Step 1: Add MQTT Hardware in Domoticz

1.  In the Domoticz web interface, navigate to Setup -> Hardware.
2.  Add a new hardware device with the following settings:
    * Type: MQTT Auto Discovery Client Gateway with LAN interface
    * Name: Give it a descriptive name, like Toyota MQTT.
    * Remote Address / Port: The IP address and port of your MQTT broker.
    * Username / Password: The credentials for your MQTT broker, if required.
    * Auto Discovery Prefix: Set this to homeassistant. This is the standard prefix the dashboard uses for discovery messages.

### Step 2: Configure the Dashboard

1.  In the Vehicle Dashboard, navigate to the Settings page.
2.  Fill out the MQTT Settings section, making sure the details exactly match what you entered in Domoticz.
3.  Ensure Enable MQTT is checked.
4.  Set the Auto Discovery Prefix to homeassistant.
5.  Click Save MQTT Settings.

### Step 3: See Your Devices

1.  Restart the Vehicle Dashboard application or trigger a manual data fetch from the main dashboard page. This will send the discovery messages to Domoticz.
2.  In Domoticz, navigate to Setup -> Devices.
3.  Your new vehicle sensors (Odometer, Fuel Level, etc.) will appear in the list.
4.  Click the green circular arrow next to each new device to add it. Once added, the device can be used in your floorplans, notifications, and scripts.

<a href="https://www.buymeacoffee.com/mxpwr" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/default-orange.png" alt="Buy Me A Coffee" height="41" width="174"></a>

---

**Disclaimer:** This project is an independent, community-created tool. It is not affiliated with, endorsed by, or in any way officially connected to Toyota Motor Corporation. All product names, logos, and brands are property of their respective owners.
