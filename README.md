# Dashboard for Toyota Vehicles

An independent, self-hosted dashboard for visualizing data from Toyota vehicles, including live status, trip history, and performance statistics.

## Features

*   **Live Dashboard:** View current vehicle stats like odometer, fuel level, range, and location on a map.
*   **Historical Charts:** Interactive charts to track your driving distance, fuel consumption, EV ratio, and more over time.
*   **Detailed Vehicle Status:** A compact, icon-driven panel showing the status of doors, windows, hood, and trunk.
*   **Trip History:** A sortable and filterable table of all your trips, with an integrated map view for each route.
*   **Data Import & Backfill:** Import trip history from a CSV file exported from the Toyota app, or backfill historical data directly from the Toyota API.
*   **MQTT Integration:** Push live vehicle data to an MQTT broker for integration with home automation systems like Home Assistant and Domoticz. Includes support for Home Assistant MQTT Auto-Discovery.
*   **Secure Credential Management:** Securely save your connected services username and password via the web interface.  Credentials are encrypted on disk.
*   **Configurable Polling:** Set the data refresh schedule to a fixed interval or a specific time of day.
*   **Dynamic Control via MQTT:** Trigger data refreshes and control application settings (like polling frequency) via MQTT commands.
*   **Docker Support:** Easy to deploy and update using Docker and Docker Compose.

## Screenshot

![Dashboard Screenshot](interface1.png "Vehicle Dashboard Interface")
![Trip History Screenshot](interface2.png "Vehicle Dashboard Interface")
---

## How It Works

The application is built with a Python backend and a vanilla JavaScript frontend.

*   **Backend:** A `FastAPI` server that handles API requests, fetches data from Toyota's servers using the `pytoyoda` library, publishes data to an MQTT broker, and serves the web interface.
*   **Frontend:** A clean HTML, CSS, and JavaScript interface that uses Chart.js for graphing and communicates with the backend via a REST API.
*   **Data Storage:**
    *   **`data/mytoyota.db`**: An SQLite database that stores all historical trip and vehicle reading data.
    *   **`data/vehicle_data.json`**: A cache file holding the latest live data polled from the vehicle to ensure the dashboard loads quickly.
    *   **`data/credentials.json`**: An encrypted file containing your connected services credentials.
    *   **`data/secrets.key`**: The encryption key for `credentials.json`.
    *   **`data/mytoyota_config.yaml`**: The base configuration file for the application, including polling schedules and MQTT broker settings.
    *   **`data/user_config.yaml`**: The user-specific configuration file for the application.

All persistent application data is stored within the `data/` directory, making backups and Docker volume management simple.

---

## Installation and Usage

### Docker (Recommended)

Using Docker is the easiest and most reliable way to run the application.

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

3.  **Access the Dashboard:**
    Open your web browser and navigate to `http://localhost:8000`. 

4.  **First-Time Setup:**
    * Go to the **Settings** page. 
    * Enter your connected services credentials in the "Credentials Management" section and click "Save Credentials". 
    * The application will now be able to fetch your vehicle data. 
    * Configure the polling interval. 
    * Optionally, configure the MQTT integration on the Settings page to connect to your home automation system.
    * Go to the **Trip History** page and click *Fetch all* to retrieve your full trip history. 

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

5.  **Access the Dashboard** at `http://localhost:8000` and complete the first-time setup as described in the Docker instructions.

## Configuration

All application settings can be set in the **Settings** and are stored in the `data/user_config.yaml` file.
The base settings are stored on the `data/mytoyota_config.yaml` file and should not be changed.
 
*   `logging_level`: Set the verbosity of the logs (e.g., `DEBUG`, `INFO`, `WARNING`).
*   `log_history_size`: The number of recent log lines to keep in memory for the web UI.
*   `api_retries`: Number of times to retry a failing API call.
*   `polling`: Configure the data refresh schedule.
    *   `mode`: Can be `interval` (poll every X seconds) or `fixed_time` (poll once per day at a specific time).
    *   `interval_seconds`: The interval for `interval` mode.
    *   `fixed_time`: The time for `fixed_time` mode (e.g., `"07:00"`).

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
