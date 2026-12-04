# Changelog

## [Unreleased]

## [0.2.0] – 2026-12-04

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
