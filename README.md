# Tuya Heat Pump (local)

A Home Assistant integration for an **air-to-water heat pump that is controlled with the Smart Life / Tuya app** (product `jl0ddf8d8pkemc9s`, model PW58411 / PW58384). It talks to the heat pump **directly on your network**, gets its values every few seconds and adds up **electric and heat energy** so you get daily values and the coefficient of performance without any YAML.

> Status: **0.1.0.** Protocol, decoding and energy counting are tested against a real heat pump; the Home Assistant part is covered by automated tests.

<!-- ha-marketplace:exclude-start -->
**Contents:**
[What you get](#what-you-get) ·
[Before you start](#before-you-start) ·
[Installation](#installation) ·
[Set up](#set-up) ·
[Entities](#entities) ·
[Energy dashboard](#energy-dashboard) ·
[Troubleshooting & FAQ](#troubleshooting--faq) ·
[For developers](#for-developers)
<!-- ha-marketplace:exclude-end -->

## What you get

- **Local push, no cloud at runtime:** temperatures, compressor, power and heating power arrive every 3–8 seconds over the LAN (Tuya protocol 3.4). The Smart Life app and the Tuya cloud keep working as before.
- **Energy counters built in:** electric energy and heat energy (kWh, total and today), COP today and since setup. The device only reports power, so the integration integrates it; values survive restarts.
- **All values of the app's status page:** flow, return, outdoor and hot water temperature, heating power, power consumption, COP, water flow, compressor frequency and the technical values (pressures, valves, fans, voltages) as diagnostics.
- **Control:** on/off, operating mode (hot water / heating / cooling and combinations), performance mode (smart / powerful / quiet) and the three setpoints.
- **Fault indicator** with the active error codes (Er03 …).
- **Setup in the UI:** the local key can be fetched with your Tuya cloud project, the heat pump is found on the network automatically.

## Before you start

- [ ] **Home Assistant 2025.1 or newer** and [HACS](https://hacs.xyz).
- [ ] The heat pump is set up in the **Smart Life** (or Tuya Smart) app.
- [ ] The **local key** of the heat pump. The easiest way is a free **Tuya cloud project** – the integration then reads the key itself:
  1. Create an account on [platform.tuya.com](https://platform.tuya.com) and a **cloud project** (Cloud → Development → Create). Pick the data center of your app account (Europe: *Central Europe*).
  2. In the project: **Devices → Link App Account** → scan the QR code with the Smart Life app (Me → ⚙ / scan icon).
  3. Note **Access ID** and **Access Secret** (project Overview → Authorization key).

  The cloud is only used during setup. Access ID and secret are not stored.
- [ ] Home Assistant and the heat pump are in the **same network** (UDP broadcasts on port 6667 for the automatic search, TCP 6668 for the connection). Best give the heat pump a fixed IP address in your router.

<!-- ha-marketplace:exclude-start -->
## Installation

1. HACS → ⋮ → **Custom repositories** → `https://github.com/yannick80/ha-tuya-heat-pump`, type **Integration**.
2. Search for **Tuya Heat Pump (local)** → **Download**.
3. Restart Home Assistant.

Updates then show up in HACS like any other integration.
<!-- ha-marketplace:exclude-end -->

## Set up

Settings → Devices & services → **Add integration** → *Tuya Heat Pump (local)*:

- **Fetch it with my Tuya cloud project (recommended):** enter access ID, secret and data center, pick the heat pump from the list. The integration fetches the local key, finds the heat pump on the network and tests the connection.
- **Enter manually:** device ID and local key (e.g. from `tinytuya wizard`); leave the IP address empty to search for it.

If the heat pump was paired again in the app (new local key) or got a new IP address: on the integration's entry → ⋮ → **Reconfigure**.

## Entities

Entity IDs below are for a device named *Heat pump* (German: *Wärmepumpe* → `sensor.warmepumpe_…`).

| Entity | Unit | Notes |
|---|---|---|
| `switch.heat_pump` | | on/off |
| `select.heat_pump_operating_mode` | | hot water, heating, cooling, hot water + heating, hot water + cooling |
| `select.heat_pump_performance_mode` | | smart, powerful, quiet |
| `number.heat_pump_hot_water_setpoint` / `_heating_setpoint` / `_cooling_setpoint` | °C | 0–99 as declared by the device |
| `sensor.heat_pump_flow_temperature` / `_return_temperature` | °C | |
| `sensor.heat_pump_outdoor_temperature` | °C | |
| `sensor.heat_pump_hot_water_tank` | °C | |
| `sensor.heat_pump_temperature_spread` | K | flow − return |
| `sensor.heat_pump_heating_power` | kW | heat output (0.1 kW steps) |
| `sensor.heat_pump_power_consumption` | W | electric input |
| `sensor.heat_pump_cop` | | instantaneous, as shown in the app |
| `sensor.heat_pump_water_flow` | m³/h | |
| `sensor.heat_pump_compressor_frequency` | Hz | |
| `sensor.heat_pump_electric_energy` / `_heat_energy` | kWh | integrated, total |
| `sensor.heat_pump_electric_energy_today` / `_heat_energy_today` | kWh | reset at midnight |
| `sensor.heat_pump_cop_today` / `_cop_since_setup` | | heat ÷ electric energy (from 0.1 kWh on) |
| `sensor.heat_pump_compressor_starts` / `_compressor_starts_today` | | compressor starts, total and today |
| `sensor.heat_pump_compressor_runtime` | h | compressor runtime, total |
| `sensor.heat_pump_average_cycle_length_today` | min | mean length of the cycles that ended today |
| `sensor.heat_pump_electric_energy_heating` / `_heat_energy_heating` | kWh | heating only (total − hot water) |
| `sensor.heat_pump_electric_energy_hot_water` / `_heat_energy_hot_water` | kWh | during hot water runs |
| `sensor.heat_pump_cop_heating_since_setup` / `_cop_hot_water_since_setup` | | heat ÷ electricity per circuit |
| `sensor.heat_pump_electricity_cost` / `_electricity_cost_today` | currency | only with a price in the options |
| `sensor.heat_pump_defrosts` / `_defrosts_today`, `_defrost_time_today` | –, min | estimated defrosts |
| `binary_sensor.heat_pump_hot_water_run` | | on while the tank is heated (estimated) |
| `binary_sensor.heat_pump_defrosting` | | on while defrosting (estimated) |
| `binary_sensor.heat_pump_fault` | | attribute `error_codes` |
| diagnostics | | discharge/suction gas, evaporator, heat sink, low pressure and its saturation temperature, expansion valves, compressor current, DC bus voltage, fans, utility lock (EVU) and SG Ready signal |

**How exact is the heat?** The heat output is calculated by the heat pump itself, it is not measured. Use the COP values for comparisons and trends; an exact figure (e.g. for a subsidy) needs a calibrated heat meter.

**How exact is the energy?** The heat pump reports power every few seconds; the integration counts each value until the next one arrives. Gaps longer than 5 minutes (heat pump offline, Home Assistant restart) are left out instead of guessed. That is close to, but not the same as, a calibrated meter.

## Is the heat pump cycling?

A start is counted when the compressor frequency goes from 0 to above 0; a stop shorter than one minute does not count as a new start. Starts and runtime are counters with long-term statistics, so Home Assistant keeps them per hour for good:

```yaml
type: statistics-graph
title: Compressor starts per day
chart_type: bar
period: day
days_to_show: 30
stat_types: [change]
entities:
  - entity: sensor.heat_pump_compressor_starts
```

Many starts per hour and short cycles (as a rough guide: more than about 3 starts an hour or cycles under 10 minutes) mean the heat pump cycles; what is normal for your model is in the manufacturer's manual. After a restart a running compressor is not counted as a new start, and gaps (heat pump offline) add no runtime.

## Hot water and heating apart

Hot water needs 45–55 °C instead of 35–40 °C for the floor heating, so its COP is much lower. The integration counts electricity and heat separately for both. The device does not say which circuit it serves; a run counts as **hot water** in a hot water mode when the flow is at least the tank temperature − 2 K and more than 4 K above the heating setpoint (pure hot water mode: every run). `binary_sensor.heat_pump_hot_water_run` shows the estimate live.

## Electricity cost

Integration entry → **Configure** → electricity price per kWh (e.g. your heat pump tariff). Then `sensor.heat_pump_electricity_cost` (total, with long-term statistics) and `…_electricity_cost_today` appear. A price change only applies from then on. Leave the field empty to remove the cost sensors.

## Defrosting

At outdoor temperatures around 0–7 °C the evaporator ices up and the heat pump defrosts it by reversing the circuit: the compressor runs, the outdoor fan stops and heat is taken from the heating water. The device reports no defrost flag, so it is **estimated**: compressor running, fan 1 stopped and flow colder than return (or no heat output) for at least 30 seconds. Many or long defrosts cost efficiency.

## Automation blueprints

| Blueprint | Import |
|---|---|
| Hot water boost with PV surplus – raises the hot water setpoint while enough power is fed into the grid, back when it is gone | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fyannick80%2Fha-tuya-heat-pump%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Ftuya_heat_pump%2Fpv_hot_water_boost.yaml) |
| Notify on a fault (with error codes) and when it is cleared | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fyannick80%2Fha-tuya-heat-pump%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Ftuya_heat_pump%2Ffault_notification.yaml) |
| Notify when the heat pump is offline for a while, and when it is back | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fyannick80%2Fha-tuya-heat-pump%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Ftuya_heat_pump%2Foffline_notification.yaml) |
| Notify on many compressor starts per day | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fyannick80%2Fha-tuya-heat-pump%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Ftuya_heat_pump%2Fstarts_notification.yaml) |

## Energy dashboard

Settings → Dashboards → Energy → **Individual devices** → add `sensor.heat_pump_electric_energy`.

The energy dashboard has no place for heat. For daily or monthly heat and electricity use a *Statistics graph* card:

```yaml
type: statistics-graph
title: Heat pump per day
chart_type: bar
period: day
days_to_show: 30
stat_types: [change]
entities:
  - entity: sensor.heat_pump_electric_energy
    name: Electricity
  - entity: sensor.heat_pump_heat_energy
    name: Heat
```

Monthly and yearly values (and the seasonal COP) come from the same statistics; use `period: month`.

## Troubleshooting & FAQ

**"The local key does not fit".** The heat pump drops the connection at once with a wrong key. Fetch it again with the cloud project (the key changes whenever the heat pump is paired again in the app).

**The heat pump is not found on the network.** Home Assistant must receive UDP broadcasts on port 6667 (same subnet/VLAN, Docker with host network). Otherwise enter the IP address.

**Does this change how the heat pump works?** No. The integration talks to the Wi-Fi module like the app does. Reading is passive; the heat pump keeps reporting to the Tuya cloud, the app keeps working. Several local connections at the same time are accepted.

**Only protocol 3.4 is supported.** That is what this heat pump uses. Other Tuya devices: see [tuya-local](https://github.com/make-all/tuya-local).

**Values stop after some hours?** The integration reconnects on its own after any lost connection and when no values arrived for 3 minutes (from 0.1.1 on). The log shows `Connection to heat pump … lost (…), reconnecting`; the diagnostics count the reconnects.

**Diagnostics:** on the device page → ⋮ → *Download diagnostics* (local key and device ID removed).

<!-- ha-marketplace:exclude-start -->
## For developers

```bash
python3 -m unittest discover -s tests -t .   # pure modules, no Home Assistant needed
pytest                                      # everything (needs pytest-homeassistant-custom-component, Python 3.13)
ruff check custom_components tests tools
```

`tools/live_check.py` runs discovery, the protocol client and the energy counter against a real heat pump (`TUYA_DEVICE_ID` and `TUYA_LOCAL_KEY` as environment variables).

See [AGENTS.md](AGENTS.md) for the structure and rules.

The Tuya protocol details follow the public work of [tinytuya](https://github.com/jasonacox/tinytuya) and [tuya-local](https://github.com/make-all/tuya-local). Not affiliated with Tuya.
<!-- ha-marketplace:exclude-end -->
