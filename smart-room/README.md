# Smart bedroom: config files

These are the config files for **04-Smart-Room-Automation.html**. Read that page first.

## Folder contents

| File | Where it goes in Home Assistant |
|---|---|
| `home-assistant/helpers.yaml` | `/config/packages/bedroom_helpers.yaml` (wake time, bedtime, work and sleep modes, AC temperatures, focus timer, voice intents) |
| `home-assistant/scripts.yaml` | Append to `/config/scripts.yaml` (scenes: start/end work, focus, relax, good morning, good night) |
| `home-assistant/automations.yaml` | Append to `/config/automations.yaml` (all the automation recipes) |
| `home-assistant/custom_sentences/en/bedroom.yaml` | `/config/custom_sentences/en/bedroom.yaml` (voice phrases for local Assist) |
| `esphome/bedroom-air.yaml` | ESPHome Builder add-on (CO₂, temperature, humidity, light, desk presence) |

## Setup order

1. Install Home Assistant OS on the hub (Home Assistant Green, Raspberry Pi 5 or a mini PC).
2. Add the **File editor** or **Studio Code Server** add-on, so you can edit `/config`.
3. Add this to `configuration.yaml`, then restart:
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
4. Pair your devices (Zigbee via ZHA or Zigbee2MQTT, Shelly, IR blaster, AC integration, ESPHome sensor).
5. Assign them all to an Area called **Bedroom**, then **rename the entity IDs** to match the table below. If you don't want to rename them, find and replace the IDs in the files instead.
6. Copy in the files, then go to **Developer tools → YAML → Check configuration**, then restart.
7. Open each automation in **Settings → Automations**, read through it, and test it with **Run actions**.
8. Voice: go to **Settings → Voice assistants**, set up Assist (local or Home Assistant Cloud), and expose the scripts. Alexa and Google can be linked through Home Assistant Cloud; Siri through the HomeKit Bridge integration.

## Entity IDs used (rename yours to match)

| Entity ID | Device |
|---|---|
| `light.ceiling` | Ceiling light (tunable-white bulb; wall relay in *detached* mode) |
| `light.desk_lamp` | Desk lamp or monitor light bar |
| `light.bedside_lamp` | Bedside lamp (warm, dimmable) |
| `switch.desk_power` | Smart plug: monitor, speakers, chargers |
| `switch.air_purifier` | Smart plug or native purifier switch |
| `switch.exhaust_fan` | In-wall relay on the exhaust fan |
| `climate.bedroom_ac` | AC (native integration or IR blaster climate entity) |
| `cover.curtains` | Curtain motor |
| `sensor.bedroom_air_co2` / `_temperature` / `_humidity` | ESPHome air sensor |
| `binary_sensor.bedroom_air_desk_presence` | ESPHome mmWave desk presence |
| `binary_sensor.room_motion` | Room motion sensor |
| `binary_sensor.window_contact` | Window contact sensor (on = open) |
| `assist_satellite.bedroom_voice` | Voice speaker (for spoken announcements) |
| `notify.mobile_app_phone` | Your phone's companion app |
| `person.me` | You (for away mode) |

## Missing a device?

Every action that depends on an optional device has `continue_on_error: true`, or sits in an automation you can simply disable. Disable the automations for devices you don't have yet. Re-enable them as you add hardware.

## Safety

Have a licensed electrician install anything that connects to mains wiring, such as in-wall relays or new circuits. Never switch an AC, water heater or room heater through a small relay or smart plug that isn't rated for it.
