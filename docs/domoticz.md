[← Back to the README](../README.md)

# Domoticz via MQTT

Here’s how to get your vehicle’s sensors to appear automatically in Domoticz.

## Step 1: Add MQTT Hardware in Domoticz

1.  In the Domoticz web interface, navigate to Setup -> Hardware.
2.  Add a new hardware device with the following settings:
    * Type: MQTT Auto Discovery Client Gateway with LAN interface
    * Name: Give it a descriptive name, like Toyota MQTT.
    * Remote Address / Port: The IP address and port of your MQTT broker.
    * Username / Password: The credentials for your MQTT broker, if required.
    * Auto Discovery Prefix: Set this to homeassistant. This is the standard prefix the dashboard uses for discovery messages.

## Step 2: Configure the Dashboard

1.  In the Vehicle Dashboard, navigate to the Settings page.
2.  Fill out the MQTT Settings section, making sure the details exactly match what you entered in Domoticz.
3.  Ensure Enable MQTT is checked.
4.  Set the Auto Discovery Prefix to homeassistant.
5.  Leave *Home Assistant extras* off: Domoticz may give existing devices a different type when it is switched on.
6.  Click Save MQTT Settings.

## Step 3: See Your Devices

1.  Restart the Vehicle Dashboard application or trigger a manual data fetch from the main dashboard page. This will send the discovery messages to Domoticz.
2.  In Domoticz, navigate to Setup -> Devices.
3.  Your new vehicle sensors (Odometer, Fuel Level, etc.) will appear in the list.
4.  Click the green circular arrow next to each new device to add it. Once added, the device can be used in your floorplans, notifications, and scripts.

## Example: Change the Polling Rate While Charging

You can create a Lua script in Domoticz to automatically adjust the dashboard's polling rate based on the status of your car charger. It uses the dashboard's [MQTT commands](mqtt-commands.md).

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

    -- The base topic configured in the dashboard's MQTT settings, without "/{vin}"
    local dashboard_base_topic = "mytoyota"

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
