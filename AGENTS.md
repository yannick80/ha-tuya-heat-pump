# Notes for contributors and coding agents

## Project structure

```text
custom_components/tuya_heat_pump/
  __init__.py       setup/unload, platforms
  config_flow.py    options: price (fixed or sensor), cycling thresholds, setpoint limits; reauth; menu: Tuya cloud project (key fetched, not stored) or manual; IP by
                    broadcast or entered; connection test; reconfigure (IP / key)
  coordinator.py    COP gating, events, repairs (offline > 30 min, implausible), reauth trigger; owns the LAN client, merges pushed DPs, feeds the energy and cycle
                    counters, stores both (Store {energy, cycles}, 60 s delay; reads the
                    energy-only store of 0.1.x), midnight roll-over
  entity.py         base entity (device info, available = connected)
  sensor.py         measured values, energy totals/today, COP today/total
  switch.py select.py number.py binary_sensor.py   control, fault, compressor, cycling, hot water run, defrost
  water_heater.py climate.py  native entities (one work mode for both: heating off keeps hot water)
  event.py          hot water charge / defrost finished (coordinator.async_add_event_listener)
  button.py         reconnect
  diagnostics.py    redacted dump
  protocol.py       pure: Tuya 3.4 framing, session key, probe(), persistent client
  decode.py         pure: DP ids, raw packet layout (DP 101/140), settings (DP 118), fault labels, is_dhw_run, CorruptFilter
  energy.py         pure: left Riemann integration, hot water share, costs, day roll-over, COP
  cycles.py         pure: compressor starts, runtime, cycle length (min. off time, gaps)
  defrost.py        pure: defrost estimate (compressor on, fan off, flow < return / no heat)
  discovery.py      pure: UDP broadcast listener (port 6666/6667)
  cloud.py          pure: Tuya OpenAPI signing, device list, local key
tests/
  packets.py        real packets + the app's values at the same time
  fake_device.py    a 3.4 device on localhost (key exchange, query, pushes, control)
  test_protocol.py  framing, HMAC, probe, client pushes/control/reconnect/heartbeat, wrong key,
                    undecodable frame, silent device, failing callback
  test_decode.py    all values vs. the app, negatives, broken data, faults, device clock, settings
  test_energy.py    integration, gaps, midnight, COP threshold, persistence
  test_cycles.py    starts, short dips, startup while running, gaps, midnight, persistence
  test_split_defrost.py  hot water estimate, split + costs, defrost detection
  test_cloud_discovery.py  signature vs. SDK formula, cloud client, broadcast decode, discover()
  test_translations.py     strings/en/de parity, every sensor key named
  test_integration.py      (Home Assistant) flows, entities, control, energy, offline, retry
tools/live_check.py  run the pure modules against a real heat pump
blueprints/automation/tuya_heat_pump/  PV hot water boost, fault, offline, starts notifications
```

## Rules

- **Pure modules stay pure:** `protocol.py`, `decode.py`, `energy.py`, `cycles.py`, `defrost.py`, `discovery.py`, `cloud.py` import nothing from Home Assistant and stay Python 3.9 compatible (`from __future__ import annotations`, `typing` generics). They are tested locally with `python3 -m unittest discover -s tests -t .`.
- **Never write to the device in tests against real hardware** except `tools/live_check.py --write-same` (writes the cooling setpoint with its current value).
- **No secrets or personal data in the repo:** no local keys, real device IDs, IP addresses of users, names. Test packets contain measured values only.
- **Raw packet layout is from observation** (app status page vs. packets). A new field needs the app value it was matched with in `tests/packets.py`.
- **Settings (DP 118) are read only.** One packet holds 20 settings, most of them for installers; the integration never writes it. The device sends it on its own (when a setting is changed at the panel or the heating setpoint changes), neither a query nor `UPDATEDPS` brings it, so the last packet is stored (`settings` in the Store). A value outside the manual's range is not shown.
- **DP 101/102/140 come only as pushes** after `UPDATEDPS`; a DP query does not include them.
- **The client loop never ends on its own:** every error except cancellation leads to a reconnect (auth errors with the long backoff). Errors in the `on_dps` callback are logged, not raised. A session with heartbeats but no data for `STALE_TIMEOUT` is reconnected. Each such case has a fake-device test (`trouble` modes).
- **A wrong local key = connection reset during the key exchange** (the device accepts several correct connections at once), mapped to `TuyaAuthError` / `invalid_local_key`.
- **Never switch the heat pump off as a side effect:** climate OFF with hot water active → work mode "wth"; water heater OFF only when heating/cooling remains.
- **Stopping is not going offline:** `async_stop` sets `_stopping` before closing the client, so the intended disconnect starts no offline timer; the timer is cancelled after the client is closed (test: reload leaves no offline issue).
- **Corrupt packets are dropped whole** (`decode.CorruptFilter`, limits no sensor can reach), but pass after 5 in a row so that a broken sensor cannot freeze all values; merely odd temperatures raise the `implausible` repair.
- **Hot water runs** count from 3 min on (the valve swings to the tank for up to 70 s before a compressor stop) and once across interruptions up to 15 min (`CycleCounter.dhw_last`).
- **The COP is gated** (compressor on ≥ 2 min, not defrosting, signed heat ≥ 0.3 kW, COP ≤ 8); a gated sensor is *unknown*, not unavailable (`unknown_when_none`).
- **Estimates are labelled as such** (hot water run, defrost) in README and docstrings; the dashboard card uses the integration's `dhw_run` sensor (its own temperature rule is only a fallback for integrations before 0.2.0).
- **Heat is signed** (`decode.effective_heat_kw`): negative while flow < return (defrost; never in the cooling modes), 0 with the compressor off; `EnergyAccumulator` pays it back from later heat (`heat_deficit`) so total_increasing counters never fall.
- **Blueprints** are validated in `test_integration.py` (HA schema, every `!input` declared and used, `source_url` matches the file).
- Translations: `strings.json` == `translations/en.json`; `de.json` has the same keys. Placeholders: `{version}`, and in issues `{host}`, `{minutes}`, `{error}`, `{values}`.

## Tests

```bash
python3 -m unittest discover -s tests -t .
pytest
ruff check custom_components tests tools
```

## Docs to update with every change

- **README:** entities, setup, FAQ.
- **CHANGELOG:** entries under `[Unreleased]`, describing what the user sees.
- **This file:** structure and test list.
