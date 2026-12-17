# HomeAutomate - Home Power and Gas, CO2 Monitoring

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

A comprehensive **home automation and energy monitoring system** built on a Ubuntu server using **Youless energy monitors, QingPing CO2 meter and Vaillant Thermostat/Heat Pump**, **InfluxDB 2.x**, **Grafana**, and **Python**. This project provides real-time[...] 

---

## Features

### Core Monitoring
- **Live Power Consumption** - Real-time electricity usage (1-minute refresh)
- **Live Gas Consumption** - Real-time gas usage tracking (5-minute refresh)
- **Daily Energy Tracking** - Daily electricity and gas usage with live "today" views
- **Baseload Analysis** - Identifies always-on power consumption (fridge, pumps, etc.)
- **Gas Flow Rate Calculation** - Derived m³/hour from meter readings

### Sensor Integration
- **Youless Electra/Gas Meters** - Primary energy monitoring
- **Shelly EM Gen3** - Active power monitoring
- **Tuya Power Plug** - Local active power monitoring
- **Qingping Sensors** - CO₂, temperature, and humidity monitoring
- **Vaillant Heating System** - Outdoor temperature, zone temperatures, and setpoints

### Visualization
- **Grafana Dashboard** - Pre-configured dashboard JSON included
- **Weather-adjusted heating comparison** - Estimate gas-to-heat-pump running-cost savings using matched year-on-year heating degree days (HDD), calculated in Grafana with Flux
- **InfluxDB 2.x** - Time-series data storage with Flux query support

---

## Weather-adjusted gas vs. heat pump comparison

The [Grafana dashboard](GrafanaDashboard.json) includes a **Historic HDD** tab that compares the running cost of the new heat pump against gas space heating over the corresponding period one year earlier, taking differences in outdoor temperature into account. The separate **Historic Data** tab shows daily year-on-year gas and electricity costs alongside outdoor temperatures.

### How it works

- **Historical weather**: both comparison periods use hourly Open-Meteo ERA5-Land temperatures from `historical_weather.outdoor_temperature`, with the `source=open_meteo_era5_land` tag. The [historical weather task](#historical-weather-for-hdd-comparisons) keeps this input up to date; historical data for both periods must already be available.
- **Heating degree days (HDD)**: calculate the daily mean outdoor temperature in the Europe/Amsterdam time zone, then use `HDD = max(0, HDDBase - mean outdoor temperature)`. Higher HDD totals indicate a greater weather-related heating demand.
- **Matched dates**: compare the same calendar days one year apart. The HDD statistics match weather dates, and the savings calculations use the intersection of dates with weather and gas readings for both years and heat-pump electricity readings for this year. The dashboard exposes both **Compared Days** and **Matched Energy Days**. The Historic HDD panels use a rolling 30-day range shifted back five days to accommodate the historical weather data delay; summary queries truncate their ranges to local-day boundaries. Missing dates are excluded, but a day with only partial readings may still be included.
- **Gas heating baseline**: daily gas cost is calculated from `gas_actuals.gas_m3_hr` using the configured gas tariff. Current gas usage is assumed to be domestic hot water only; subtracting it from previous-year gas usage estimates the former space-heating cost. The heat pump is assumed to provide all space heating without gas backup.
- **Heat-pump electricity**: integrate the dedicated Shelly EM measurement `shelly.act_power_kw` over the day (kWh) and multiply by the configured electricity tariff. This excludes unrelated household electricity consumption.

### Cost and savings indicators

For the matched energy dates, let `G_last` and `G_this` be the total gas costs, `P_this` the heat-pump electricity cost, and `H_last` and `H_this` the total heating degree days.

| Indicator | Calculation |
|-----------|-------------|
| Previous gas space-heating cost | `G_last - G_this` |
| Gas cost per HDD | `(G_last - G_this) / H_last` |
| Heat pump cost per HDD | `P_this / H_this` |
| Actual heating savings | `G_last - G_this - P_this` |
| Weather-adjusted savings | `(G_last - G_this) × (H_this / H_last) - P_this` |
| Weather-adjusted cost reduction | `(1 - (P_this / H_this) / ((G_last - G_this) / H_last)) × 100%` |

The normalized metrics require positive HDD totals; the percentage reduction also requires a positive estimated gas-heating cost. Positive savings indicate lower estimated running costs with the heat pump. The dashboard also plots daily HDD and heat-pump electricity cost and displays an estimate of daily hot-water gas cost. The normalization assumes that space-heating costs vary in proportion to HDD; differences in heating schedules, comfort settings, hot-water use, solar gains or incomplete meter data can still affect the comparison. It is an operating-cost comparison at the selected tariffs, not a measured COP or a total investment/payback calculation.

### Dashboard-only implementation

**The entire weather adjustment and heating-cost comparison is defined in `GrafanaDashboard.json`.** The Flux queries stored in the panels are executed by InfluxDB when Grafana requests data; the Python scheduler collects, prepares and stores the input measurements (including the historical weather and derived gas flow rate). No additional Python analytics task, calculated savings measurement or external spreadsheet is needed.

After importing the dashboard, select the appropriate Flux data source, update the queries if your bucket is not named `youless`, and set the dashboard variables `GasPrice` (€/m³), `KwhPrice` (€/kWh) and `HDDBase` (°C, e.g. 19.5 for this setup). Set a numeric HDD base explicitly if it is blank after import. Changing these variables recalculates the comparison without changes to the collector.

The result in our case is like below where it must be considered:

-the heat pump is in service as of July 2026, last year heating was on CV by gas.

-last year heating was focussed on mornings and evenings plus weekends. Off during office hours.

-its now a hybrid setup, the CV is still in use for hot water and below -10 degrees celsius for heating support (which never happened so far).

<img width="1493" height="694" alt="image" src="https://github.com/user-attachments/assets/46eefaa9-0c2d-41a9-ba54-2252a011ce2d" />

---

## Architecture Overview

```text
+----------------------------------------------------------------------------------------+
|                                      HomeAutomate                                      |
|                                                                                        |
|  +----------------------------------------------------------------------------------+  |
|  | HomeAutSchedulerMain.py                                                         |  |
|  |                                                                                  |  |
|  | Scheduler ---> Task modules ---> HomaAutInfluxWrite ---> InfluxDB 2.x ---> Grafana |
|  |                      |                       ^              |                    |  |
|  |                      |                       |              |                    |  |
|  |                      +-- poll APIs            +-- writes     +-- queries         |  |
|  |                          Youless, Shelly EM, Qingping, Vaillant                  |  |
|  |                                                                                  |  |
|  | InfluxDB query tasks: gas rate and lowest power                                  |  |
|  +----------------------------------------------------------------------------------+  |
|                                                                                        |
+----------------------------------------------------------------------------------------+
```

---

## Design Principles

### 1. Consolidated Scheduling
Instead of multiple cron jobs, **HomeAutSchedulerMain.py** uses a single Python process with the `schedule` library. This provides:
- **Centralized control** - One process to monitor and manage
- **Consistent error handling** - Unified logging and retry logic
- **Precise timing** - Tasks run at exact minute marks (e.g., :00, :05, :10)

### 2. Shared InfluxDB Client
- **Client reuse**: `HomeAutCommon.get_influx_client()` reuses a persistent client across task writes
- **Stale-client recovery**: The shared client is reconnected after one hour to avoid stale connections
- **Per-write API lifecycle**: `HomaAutInfluxWrite.write_to_influx()` closes the write API it creates while keeping the shared client open

### 3. Error Handling Strategy
- **Task-Level Decorators**: `@safe_task` decorator wraps every task with consistent error handling
- **Exponential Backoff**: HTTP requests automatically retry with increasing delays (0.5s, 1s, 2s)
- **Graceful Degradation**: Failed tasks log errors but don't crash the entire application
- **Comprehensive Logging**: All operations logged with timestamps, durations, and error details

### 4. Configuration Management
- **Environment Variables**: All sensitive data (tokens, credentials) loaded from `.env` file
- **Sensible Defaults**: Non-critical settings have fallback values
- **Type Safety**: Environment variables are cast to appropriate types (int, float, bool)

---

## Data Flow

### Task Scheduling
| Task | Frequency | Data Source | Measurements |
|------|-----------|--------------|--------------|
| Youless Electra | Every minute (:00) | Youless API | system (p1, p2, pwr) |
| Youless LS120 reboot | Every 2 days at 04:15 | Youless HTTP | Device reboot and meter-read verification |
| Solar Power State | Every 5 minutes | Youless API | Logs state changes after three consecutive power readings |
| Shelly EM | Every minute (:00) | Shelly EM Gen3 | shelly (act_power_kw) |
| Shelly EM reboot | Every 2 days at 04:00 | Shelly EM Gen3 RPC | Device reboot |
| Tuya Power Plug | Every minute (:00) | Local Tuya device | tuya_power_plug (act_power_kw) |
| Youless Gas | Every 5 min (:01, :06, ...) | Youless API | gasmeter (gas) |
| Influx Gas Rate | Every 5 min (:02, :07, ...) | InfluxDB | gas_actuals (gas_m3_hr) |
| Lowest Power | Daily at 05:45 | InfluxDB | sluip (low) |
| Qingping Sensors | Every 10 min | Qingping API | qingping (co2, temperature, humidity) |
| Vaillant Heating | Every 10 min | MyPyllant API | vaillant_system, vaillant_zone_* |

### InfluxDB Schema
```text
Bucket: youless (configurable via INFLUX_BUCKET)

Measurements:
  system          - Electricity: electra_low (p1), electra_high (p2), pwr
  gasmeter        - Gas: gas (m³)
  gas_actuals     - Gas rate: gas_m3_hr (m³/h)
  sluip           - Baseload: low (W)
  tuya_power_plug - Tuya plug: act_power_kw (kW)
  qingping        - Sensors: co2 (ppm), temperature (°C), humidity (%)
  vaillant_system  - Heating: outdoor_temperature (°C),
                     system_flow_temperature (°C), system_water_pressure (bar)
  vaillant_circuit_* - Circuits: current_circuit_flow_temperature (°C),
                        heating_circuit_flow_setpoint (°C)
  vaillant_zone_*  - Zones: current_temperature (°C), desired_temperature (°C),
                     current_room_humidity (%)
```

---

## Project Structure

```text
HomeAutomate/
├── HomeAutSchedulerMain.py       # Scheduling configuration and main loop
├── HomeAutTestAllTasks.py        # Run each scheduled task once in test mode
├── HomeAutCommon.py             # Shared configuration, logging, and service helpers
├── HomeAutTask*.py              # One module per scheduled task
├── HomaAutInfluxWrite.py        # InfluxDB write helper
├── GrafanaDashboard.json # Pre-configured Grafana dashboard
├── requirements.txt      # Python dependencies
├── .env.example         # Environment variable template (create from .env)
└── README.md
```

---

## Quick Start

### Prerequisites
- Raspberry Pi (or any Linux system)
- Python 3.8+
- **Youless energy monitor** (LS120 or similar) connected to your meters
- **Qingping CO2 measurement device**, readout via QP cloud
- **Vaillant Heat Pump and Thermostat**, readout via Vaillant Cloud
- InfluxDB 2.x server (local or remote)
- Grafana server (local or remote)

### Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/mjtkeijsers/HomeAutomate.git
   cd HomeAutomate
   ```

2. **Install dependencies:**
   ```bash
   pip3 install -r requirements.txt
   ```

3. **Configure environment:**
   ```bash
   cp .env.example .env
   nano .env
   ```
   Replace the example values you use with your own configuration. Never put real
   credentials in `.env.example` or commit your `.env` file.

4. **Set up InfluxDB:**
   - Create a bucket (default: `youless`)
   - Create an API token with write access
   - Configure in `.env` or export variables in `.bashrc` for interactive runs:
     ```
     INFLUX_URL=http://localhost:8086
     INFLUX_TOKEN=your-api-token
     INFLUX_ORG=your-org
     INFLUX_BUCKET=youless
     ```
   - The systemd service does not load `.bashrc`. Set variables in the
     service's `EnvironmentFile` instead (this deployment uses
     `/etc/homeautomate.env`) and restart `homeautomate.service` after changes.

5. **Configure data sources:**
   - Youless: Ensure device is on network (default: `http://youless/e`)
   - Qingping: Set `QINGPING_APP_KEY` and `QINGPING_APP_SECRET`
   - Vaillant: Set `MYVAILLANT_USERNAME`, `MYVAILLANT_PASSWORD`

6. **Run the application:**
   ```bash
   python3 HomeAutSchedulerMain.py
   ```

   To run in test mode, which prints each would-be InfluxDB measurement to stdout
   instead of writing it, runs each scheduled task once with a one-second pause
   between tasks, enables debug logging, and then exits, use:
   ```bash
   python3 HomeAutSchedulerMain.py --test
   ```
   This mode still polls configured devices and APIs; InfluxDB-backed calculations
   may read existing data, but the application will not write measurements or
   perform live-device actions such as rebooting the Shelly or Youless.

7. **Set up Grafana:**
   - Add InfluxDB 2.x data source
   - Import `GrafanaDashboard.json`

---

## Configuration Reference

### Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `INFLUX_URL` | No | `http://127.0.0.1:8086` | InfluxDB server URL |
| `INFLUX_TOKEN` | Yes | - | InfluxDB API token |
| `INFLUX_ORG` | No | `ASML` | InfluxDB organization |
| `INFLUX_BUCKET` | No | `youless` | InfluxDB bucket |
| `YOULESS_URL` | No | `http://youless/e` | Primary Youless endpoint (also used for LS120 reboot); use its fixed IP address to avoid local DNS issues |
| `YOULESS_FALLBACK_URLS` | No | - | Comma-separated fallback Youless endpoint URLs, tried in order |
| `SHELLY_IP` | No | `192.168.1.217` | Shelly EM Gen3 device IP address |
| `QINGPING_APP_KEY` | No | - | Qingping API key |
| `QINGPING_APP_SECRET` | No | - | Qingping API secret |
| `MYVAILLANT_USERNAME` | No | - | Vaillant/MyPyllant username |
| `MYVAILLANT_PASSWORD` | No | - | Vaillant/MyPyllant password |
| `MYVAILLANT_BRAND` | No | `vaillant` | Heating system brand |
| `MYVAILLANT_COUNTRY` | No | `netherlands` | Country for API |
| `TUYA_PP_DEVICE_ID` | No | - | Tuya power plug device ID |
| `TUYA_PP_DEVICE_LOCALKEY` | No | - | Tuya power plug local key; keep private and store only in `.env` |
| `TUYA_PP_DEVICE_IP` | No | `192.1.1.1` | Tuya power plug local IP address; replace the placeholder |
| `TUYA_PP_PROTOCOL_VERSION` | No | `3.3` | Tuya local protocol version for the plug |
| `TUYA_PP_POWER_DP` | No | `19` | Tuya datapoint ID containing active power (in tenths of a watt) |

Youless URLs may be specified with or without the `/e` path. The electricity,
gas and solar power monitoring tasks try `YOULESS_URL`, then each URL in
`YOULESS_FALLBACK_URLS`, and finally
`http://youless/e`. For example:

```text
YOULESS_URL=http://192.168.1.50/e
YOULESS_FALLBACK_URLS=http://192.168.1.51/e,http://youless/e
```

### requirements.txt
```text
influxdb-client>=1.18.0
requests>=2.28.0
schedule>=1.1.0
python-dotenv>=1.0.0
myPyllant>=0.9.18
tinytuya>=1.17.0
```

---

## Code Architecture

### HomeAutSchedulerMain.py

The scheduler follows a **single-process, scheduled-task** architecture. Each scheduled task
is implemented in its own `HomeAutTask*.py` module, shared services are in
`HomeAutCommon.py`, and `HomeAutTestAllTasks.py` runs the scheduled tasks once in test mode:

```python
# Task Decorator
@safe_task
def example_task():
    """All tasks use this decorator for consistent error handling."""
    # Read API data, transform it, then write to InfluxDB
    write_to_influx("measurement", "field", value)

# Scheduler Setup
def setup_schedule():
    schedule.every().minute.at(":00").do(youless_electra_task)
    schedule.every().hour.at(":01").do(youless_gas_task)
    # ... etc

# Main Loop
def main():
    setup_schedule()
    while True:
        schedule.run_pending()
        time.sleep(1)
```

### Key Components

#### 1. **HomaAutInfluxWrite write helper**
```python
def write_to_influx(measurement_name, key1, value1, key2=None, value2=None,
                   key3=None, value3=None, bucket=None, org=None):
    """Create a fresh client for each write and close it immediately."""
    client = InfluxDBClient(url=ifurl, token=iftoken, org=iforg)
    write_api = client.write_api(write_options=SYNCHRONOUS)
    try:
        write_api.write(bucket=ifbucket, org=iforg, record=body)
    finally:
        write_api.close()
        client.close()
```

This design intentionally avoids long-lived pooled Influx clients, because stale clients can become unusable and are difficult to recover reliably.

#### 2. **Safe Task Decorator**
```python
def safe_task(func):
    @wraps(func)
    def wrapper():
        start_time = time.time()
        success = False
        try:
            func()
            success = True
        except Exception as err:
            logger.error(f"{func.__name__} failed: {err}", exc_info=True)
        finally:
            duration = time.time() - start_time
            status = "success" if success else "failed"
            logger.info(f"{func.__name__} {status} in {duration:.2f}s")
    return wrapper
```

#### 3. **HTTP Request with Retry**
```python
def safe_request(method, url, max_retries=3, timeout=10, **kwargs):
    """Exponential backoff retry: 0.5s, 1s, 2s"""
    session = get_http_session()
    for attempt in range(max_retries):
        try:
            response = session.request(method, url, timeout=timeout, **kwargs)
            response.raise_for_status()
            return response
        except (Timeout, ConnectionError) as e:
            last_error = e
            wait_time = 0.5 * (2 ** attempt)
            time.sleep(wait_time)
    raise last_error
```

---

## Task Details

### Youless Electra Task
- **Frequency**: Every minute at :00
- **API**: `http://youless/e`
- **Data**: p1 (low tariff kWh), p2 (high tariff kWh), pwr (instantaneous power W)
- **Output**: `system` measurement with electra_low, electra_high, pwr fields

### Youless LS120 Reboot Task
- **Frequency**: Every 2 days at 04:15 (server local time), 15 minutes after the Shelly maintenance slot. The interval is scheduled from process startup, as for the existing Shelly job.
- **Configuration**: Uses the host and port from `YOULESS_URL` (defaults to `http://youless/e`). A fixed IP is recommended; the reboot never targets `YOULESS_FALLBACK_URLS`. The current implementation expects an accessible local interface without embedded credentials.
- **API**: Checks the model at `/d`, then sends one GET request to `/S?rb=` (an undocumented LS120 reboot endpoint). No automatic retry or redirect is allowed for the reboot request.
- **Verification**: Polls `/e` for electricity data up to five times at five-second intervals. Logs a failure if valid readings do not return, or if reboot delivery is uncertain.
- **Test mode**: Tagged as a live-device action and independently skipped if test mode is enabled. No InfluxDB writes.
- **Limitation**: Preventive maintenance only; an already unresponsive device may need a physical power cycle. A successful response and recovered readings do not prove a restart occurred.

### Shelly EM Task
- **Frequency**: Every minute at :00
- **API**: `http://192.168.1.217/rpc/EM1.GetStatus?id=0` (configurable with `SHELLY_IP`)
- **Data**: active power in watts, converted to kilowatts
- **Output**: `shelly` measurement with act_power_kw field

### Shelly EM Reboot Task
- **Frequency**: Every 2 days at 04:00
- **API**: Shelly RPC `Shelly.Reboot` (using the same `SHELLY_IP` setting)
- **Test mode**: Skipped to avoid rebooting the device during a test run

### Tuya Power Plug Task
- **Frequency**: Every minute at :00
- **API**: Local Tuya connection using TinyTuya
- **Configuration**: Set `TUYA_PP_DEVICE_ID` and `TUYA_PP_DEVICE_LOCALKEY` in `.env`; replace the `TUYA_PP_DEVICE_IP` placeholder and confirm the device protocol version and power datapoint for your plug
- **Data**: Active power datapoint (default DP 19) in tenths of a watt, converted to kilowatts
- **Readout**: Request an explicit datapoint refresh using `updatedps()` each minute and use the returned power directly. If no valid reading is returned, retry once after 200 ms, then fall back to `status()`. The fallback may return cached power. If neither method returns a valid reading, skip the InfluxDB write and log a task failure.
- **Output**: `tuya_power_plug` measurement with `act_power_kw` field
- **Diagnostics**: The power log includes `source=updatedps` or `source=status`; fallback use is logged as a warning because it may return cached power. Debug logging reports returned datapoints so the configured power DP can be checked; the local key is never logged

### Youless Gas Task
- **Frequency**: Every 5 minutes (offset by 1 minute)
- **API**: `http://youless/e` (same endpoint, different field)
- **Data**: gas (meter reading m³)
- **Output**: `gasmeter` measurement with gas field

### Influx Gas Rate Task
- **Frequency**: Every 5 minutes (offset by 2 minutes)
- **Data Source**: InfluxDB query of last 2 gas readings
- **Calculation**: `(latest - previous) * (60 / minutes_elapsed)` = m³/hour
- **Output**: `gas_actuals` measurement with gas_m3_hr field

### Lowest Power Task
- **Frequency**: Daily at 01:00
- **Data Source**: InfluxDB query
- **Calculation**: Minimum power consumption during evening (20:00-23:59) and night (00:01-05:00)
- **Output**: `sluip` measurement with low field (baseload in watts)

### Qingping Sensor Task
- **Frequency**: Every 10 minutes
- **API**: ClearGrass OAuth2 + Devices API
- **Authentication**: Client credentials flow
- **Data**: CO₂ (ppm), temperature (°C), humidity (%) for each device
- **Output**: `qingping` measurement with co2, temperature, humidity fields

### Vaillant Heating Task
- **Frequency**: Every 10 minutes
- **API**: MyPyllant API (async)
- **Data**: Outdoor temperature, system flow temperature and water pressure, circuit flow temperature and setpoint, zone temperatures, humidity, desired setpoints
- **Output**: `vaillant_system` (outdoor_temperature, system_flow_temperature, system_water_pressure), `vaillant_circuit_*` (current_circuit_flow_temperature, heating_circuit_flow_setpoint), `vaillant_zone_*` (current_temperature, desired_temperature, current_room_humidity)

---

## Best Practices

### For Production Use
1. **Use systemd service** for automatic startup and restart on crash
2. **Rotate logs** - Configure log rotation for `homeautomation.log`
3. **Monitor the monitor** - Set up alerts if data stops flowing
4. **Backup InfluxDB** - Regular backups of your time-series data
5. **Use HTTPS** - If exposing APIs, use HTTPS and proper authentication

### For Development
1. **Mock APIs** - Use mock responses for testing without hardware
2. **Test individual tasks** - Run tasks manually for debugging (see below)
3. **Check InfluxDB queries** - Verify Flux queries in InfluxDB UI
4. **Validate data** - Spot-check measurements against physical meters

---

## Troubleshooting

### Common Issues

| Symptom | Cause | Solution |
|---------|-------|----------|
| No data in InfluxDB | Missing INFLUX_TOKEN | Set INFLUX_TOKEN in .env |
| Connection errors | InfluxDB not running | Start InfluxDB service |
| Youless timeout | Device offline | Check Youless device network connection |
| Qingping auth fail | Invalid credentials | Verify QINGPING_APP_KEY and QINGPING_APP_SECRET |
| Vaillant auth fail | Invalid credentials | Verify MYVAILLANT_USERNAME and MYVAILLANT_PASSWORD |

### Debug Mode
Enable verbose logging:
```python
# In HomeAutCommon.py, change:
logging.basicConfig(level=logging.DEBUG, ...)
```

### Test Individual Tasks
You can test individual task functions by importing them from their task modules:

```python
# Import and run specific tasks
from HomeAutTaskYoulessElectra import youless_electra_task
from HomeAutTaskYoulessGas import youless_gas_task

# Run manually
youless_electra_task()
youless_gas_task()
```

Note: These tasks require proper environment configuration (InfluxDB, API access, etc.) to run successfully.

---

## License

This project is licensed under the **MIT License** - see the [LICENSE](LICENSE) file for details.

---

## Contributing

Contributions are welcome! Please:
1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Submit a pull request

---

## Change History

| Date | Change |
|------|--------|
| 2026-10-11 | Refactored InfluxDB writes to use fresh clients per write to avoid stale/unrecoverable connection issues; updated docs to remove pooled-client guidance |
| 2026-10-10 | Refactored InfluxWriter to use connection pooling from HomeAutomation; Removed legacy files; Updated comprehensive documentation |
| 2025-11-30 | Updated README, adapted NestReader with Copilot |
| 2024-12-08 | Added outside weather to dashboard |
| 2024-12-04 | Added Nest thermostat monitoring (legacy, now removed) |
| 2024-12-01 | First version of Nest integration (legacy, now removed) |
| 2024-11-28 | Recreated project after Raspberry Pi crash |

## Historical weather for HDD comparisons

The scheduler refreshes 14 days of hourly Open-Meteo ERA5-Land data daily at 06:03 (server local time), ending five days before the current UTC date. Configure `WEATHER_LATITUDE` and `WEATHER_LONGITUDE` using the exact coordinates from the initial import, in `.env` or `/etc/homeautomate.env` for systemd. Without both settings the task skips with a warning. Existing InfluxDB credentials are reused. The measurement is `historical_weather`, field `outdoor_temperature` (°C), tag `source=open_meteo_era5_land`, with UTC timestamps. Only complete UTC days are written; overlapping points overwrite matching records. Local-time Grafana day boundaries may still require completeness checks. Test mode fetches weather but suppresses writes. Outages exceeding the rolling window may require a manual backfill.
