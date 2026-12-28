[← Back to the README](../README.md)

# Control via MQTT

The application can listen for commands on a dedicated MQTT topic to trigger actions or dynamically change settings. This is the recommended method for integrating with home automation systems as it's flexible and doesn't require opening extra ports in your firewall.

*   **Command Topic:** `<base_prefix>/command`. The base prefix is the part of the *Base Topic* setting before `/{vin}`, so the default `mytoyota/{vin}` gives `mytoyota/command`.
*   **Payload Format:** A JSON object.

## Triggering an immediate data refresh

Publish this payload to force the application to poll for new data immediately. This is useful for getting the latest status on demand from your automation system.

*   **Payload:**
    ```json
    {
      "command": "force_poll"
    }
    ```

## Changing the polling schedule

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

## Locking the vehicle or starting climate (opt-in)

Vehicle commands are refused unless the login wall is active (`ALLOW_UNSECURE=false`) **and** both **Enable Remote Vehicle Control** and **Allow Remote Commands via MQTT** are switched on in Settings. Anyone who can publish to the command topic can then act on the car, so secure your broker first. See [Login Wall & User Accounts](access-control.md).

In Home Assistant, you can use the [lock and climate entities](home-assistant.md#lock-and-climate) instead of sending these messages yourself.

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

## Control via the HTTP API (Alternative)

The same can be done over HTTP. Fetch new data with `POST /api/force_poll`, or change the polling schedule with `POST /api/config`:

```bash
curl -X POST http://localhost:8000/api/config \
  -H "Content-Type: application/json" \
  -d '{"web_server": {"polling": {"mode": "interval", "interval_seconds": 300}}}'
```

This works without signing in only when `ALLOW_UNSECURE=true`. With the login wall active, the request needs the session cookie of a Full Access account, so MQTT is easier.
