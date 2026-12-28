[← Back to the README](../README.md)

# Home Assistant via MQTT

Basic readings like odometer and fuel level don't tell you much about how the car is used. This dashboard records every trip and passes what it learns on to Home Assistant:

*   **No YAML needed for the entities:** They appear through MQTT auto-discovery, grouped under one device per car. You choose which ones to publish.
*   **Trip insights as sensors:** The last trip with addresses, consumption, EV share and score, plus distance, consumption and EV share over the last 30 days.
*   **An event for every new trip:** Use it to trigger automations, for example a notification after a trip with high fuel consumption.
*   **Your car on the map:** A location tracker that also works with Home Assistant zones.
*   **Control from Home Assistant:** A button to fetch fresh data, MQTT commands to change the polling schedule and, if you opt in, a lock and a climate switch.
*   **Long-term statistics:** *Home Assistant extras* in the MQTT settings add statistics, unit conversion and an online/offline status. They are on by default in the Home Assistant app; with Docker, turn them on yourself.

## Requirements

You need an MQTT broker and the MQTT integration in Home Assistant. Enter the broker under **Settings → MQTT Settings** and enable MQTT.

This is the same whether the dashboard runs in Docker or as a [Home Assistant app](installation.md#home-assistant-app). As an app, it reaches the *Mosquitto broker* app at host `core-mosquitto`, port `1883` (already filled in from version 0.8.0 on), with the username and password of a Home Assistant user.

## Entities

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
| Charging Status | sensor | Charging status as Toyota reports it, e.g. `charging`, `plugged`, `chargeComplete` or `none` |
| Charging | binary_sensor | On while the battery is charging |
| Charge Time Remaining | sensor | Minutes until the battery is full, unknown while not charging |
| Doors, Windows | binary_sensor | On when at least one is open; attributes: `open` and `not_reported` list the positions |
| Trunk, Hood | binary_sensor | On when open |
| Door Lock | lock | Shows whether the doors are locked, and locks or unlocks them ([opt-in](#lock-and-climate)) |
| Climate | switch | Shows whether the climate is running, and starts or stops it ([opt-in](#lock-and-climate)) |
| Last Notification | sensor | Text of the newest notification Toyota sent for the car, e.g. that a door is not locked; attributes: full `message`, `date`, `category`, `type` |

Units follow the dashboard's unit system; the attributes also list the units used. New trips are only known after a poll, so the event fires when the trip is fetched, not the moment the car stops. Each event is retried on later polls until the broker confirms it, so it is not lost if the broker drops out; in rare cases the same trip can be announced twice (the `trip_id` attribute stays the same). After an outage, at most 10 trips are announced per poll, oldest first. Trips recorded while the event is switched off are not announced later.

*Last Notification* keeps showing the newest message until another one arrives, so it does not tell you whether the problem still exists; use *Lock Status* for that. New notifications are picked up at the next poll. Messages over 255 characters are shortened in the state, the `message` attribute has the full text.

The charging, door, window, trunk, hood, lock and climate switch entities show *unknown* when the car did not report a value, e.g. because it does not have that sensor. *Lock Status* is older and shows `Open` in that case. All of them are as recent as the last poll, so with the default of one poll per hour, a charge that just started shows up later.

## Home Assistant Extras

**Home Assistant extras** (MQTT settings, on by default in the [Home Assistant app](installation.md#home-assistant-app) from version 0.8.0 on, otherwise off) add state and device classes to the sensors, which gives you long-term statistics and unit conversion in Home Assistant, and an online/offline status (`<base_prefix>/status`, using an MQTT last will) so the entities show as unavailable while the dashboard is down. Leave it off if you use Domoticz: Domoticz may give existing devices a different type when these fields appear. Without the extras, the existing entities are published exactly as before.

## Example Automations

React to the trip event:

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

Forward Toyota's notifications. This triggers on the `date` attribute, so the same message sent twice is forwarded twice; the condition avoids a repeat after a Home Assistant restart:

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

## Control from Home Assistant

The *Poll Now* button fetches fresh data. To change the polling schedule, publish to the command topic: see [Control via MQTT](mqtt-commands.md).

### Lock and Climate

*Door Lock* and *Climate* act on the car, so they only appear when all of this is true:

1.  The [login wall](access-control.md) is active (`ALLOW_UNSECURE=false`, or *Require login* in the Home Assistant app).
2.  **Enable Remote Vehicle Control** and **Allow Remote Commands via MQTT** are on in the settings, as well as the permission for locks or climate. Anyone who can publish to the command topic can then act on the car, so secure your broker first.
3.  *Door Lock Control* or *Climate Control* is selected under **Sensors to Publish**.
4.  The car supports it.

They appear at the next poll (*Poll Now* speeds this up). When you switch remote control off, commands are refused immediately, and the entities disappear at the next poll. The climate starts with the settings saved in the car; to set the temperature or heaters, use the [`climate_start` command](mqtt-commands.md#locking-the-vehicle-or-starting-climate-opt-in).

The new state is shown as soon as Toyota accepted the command. If the command is refused, the entity keeps its state and the reason is in the dashboard's log.
