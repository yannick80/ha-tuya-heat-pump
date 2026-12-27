# Changelog

## [Unreleased]

## [0.6.0] – 2026-12-27

- Three more read-only diagnostic sensors for the heating curve page of the control panel: automatic on/off (P22), "curve" (P23) and "shift" (P24). While the automatic is off, curve and shift have no effect on the heating setpoint (seen on a real device: changing the curve left the setpoint as it was).
- A change at the control panel arrives at once: the heat pump sends its settings right after one of them was changed.

## [0.5.0] – 2026-12-27

- New diagnostic sensors for four settings of the control panel, read only: restart difference (P01), hot water restart difference (P02), disinfection interval (P17) and "lower speed at target temperature" (P25). The heat pump sends its settings only now and then (seen when the heating setpoint changes), so the sensors are *unknown* until the first packet arrived; after that the values are kept over restarts. A change at the control panel shows up in the history. The diagnostics download lists them under `settings`.

## [0.4.3] – 2026-12-12

- Fix (since 0.4.1): in the cooling modes the flow is colder than the return on purpose, but that counted like a defrost: no energy while cooling, a debt subtracted from the next heating season's heat, and (0.4.2) no COP. Heating and hot water were not affected.

## [0.4.2] – 2026-12-12

- Corrupt packets from the heat pump (seen once in a week: evaporator at 50 million °C, tank at 89 °C for 7 seconds) are dropped; the last good values stay.
- Hot water runs: only runs of at least 3 minutes are counted and fire the event (the valve swings to the tank for up to a minute before a compressor stop), and a run that goes on after a lost connection or a restart is counted once.
- "Hot water run" no longer switches on for some seconds while heating with a flow of 43 °C and more.
- COP: no more spikes up to 120 when the compressor stops or a defrost begins (*unknown* instead).

## [0.4.1] – 2026-12-07

- Fix: heat taken back from the heating water while defrosting was counted as heat produced (the device reports |ΔT| × flow, always positive), and the noise while the compressor stands still counted as heat. Now defrost heat counts negative and is subtracted from the following heat (counters still only rise), and there is no heat without the compressor. On two days around 0–4 °C this lowered heat by 15–25 % and the COP accordingly. Totals counted so far are not recalculated.
- Hot water runs are recognised from the water flow: the 3-way valve to the tank lowers it at once (learned reference, below 80 % = tank). The temperature rule stays as second criterion. Runs after a long shower are no longer counted as heating for the first minutes.

## [0.4.0] – 2026-12-06

- New sensors "Hot water runs" and "Hot water runs today": hot water runs (estimate) that lasted at least a minute, counted while they run. A run can start without a compressor start (switch from heating).

## [0.3.1] – 2026-12-05

- The repair "heat pump not reachable" no longer appears 30 minutes after the integration was reloaded (e.g. after changing the options) while the heat pump is connected. A stale note of this kind disappears when the integration starts.

## [0.3.0] – 2026-12-04

- **Reauthentication:** when the heat pump rejects the local key, Home Assistant asks for the new one (or fetches it with the cloud project) instead of only logging an error.
- **Repairs:** a note when the heat pump is offline for more than 30 minutes or reports implausible temperatures.
- **COP only while running steadily:** unknown while the compressor is off, starting (2 min), defrosting or at very low output, with the reason as attribute.
- **Standby electricity** counted apart; heating no longer includes it.
- **Cycling:** short cycles today, shortest pause today, starts in the last hour and a "cycling" binary sensor; thresholds in the options.
- **Compressor running** binary sensor.
- **Connection** diagnostic sensor and a **reconnect** button.
- **Price sensor** for dynamic tariffs (ct/kWh and per-MWh converted, negative prices allowed).
- **Setpoint limits** in the options (defaults: hot water 30–60 °C, heating 20–55 °C, cooling 7–25 °C).
- **Native entities:** `water_heater` for hot water and `climate` for the heating circuit (heating off keeps hot water running).
- **Events:** hot water charge finished and defrost finished, with duration and energy.
- Calculated sensors show `derived_from`, estimates `estimated: true`.

## [0.2.0] – 2026-12-04

- Hot water and heating apart: electricity and heat during hot water runs and for heating, COP per circuit since setup, and a "hot water run" binary sensor (estimated from flow, tank temperature and heating setpoint).
- Electricity cost: set a price per kWh in the integration's options to get the cost in total and today.
- Defrost detection (estimated): defrosts in total and today, defrost time today and a "defrosting" binary sensor.
- Automation blueprints: hot water boost with PV surplus, notifications on a fault, when the heat pump is offline, and on many compressor starts.
- New sensors to see whether the heat pump cycles: compressor starts (total and today), compressor runtime and the average cycle length today. Starts and runtime keep counting across restarts and are in the long-term statistics. A stop under one minute is no new start; a compressor already running at startup is not counted.

## [0.1.1] – 2026-12-04

- The connection to the heat pump no longer stops for good after an unexpected answer from the device or an error while handling its data. Until now the entities stayed unavailable until the integration was reloaded; now the integration reconnects by itself.
- If the heat pump keeps the connection open but sends no values for 3 minutes, the integration reconnects.
- Lost and restored connections are logged (warning / info), and the diagnostics show the number of reconnects.

## [0.1.0] – 2026-12-04

First version.

- Local connection to the heat pump (Tuya protocol 3.4) with push updates every few seconds and automatic reconnect.
- Setup in the UI: local key via a Tuya cloud project (not stored) or manual; IP address found by broadcast; connection test; reconfigure for a new IP address or key.
- Sensors for all values of the app's status page, technical values as diagnostics.
- Electric and heat energy (total and today), COP today and since setup, temperature spread.
- Control: on/off, operating mode, performance mode, setpoints for hot water, heating and cooling.
- Fault indicator with error codes; diagnostics download with redacted key.
