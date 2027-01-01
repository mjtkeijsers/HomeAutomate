#!/usr/bin/env python3
"""Read power consumption from a Tuya local-network plug."""

import math
import time

import tinytuya

from HomeAutCommon import get_env, logger, safe_task, write_to_influx

TUYA_PP_DEVICE_ID = get_env("TUYA_PP_DEVICE_ID")
TUYA_PP_DEVICE_LOCALKEY = get_env("TUYA_PP_DEVICE_LOCALKEY")
TUYA_PP_DEVICE_IP = get_env("TUYA_PP_DEVICE_IP", "192.1.1.1")
TUYA_PP_PROTOCOL_VERSION = get_env("TUYA_PP_PROTOCOL_VERSION", "3.3", cast=float)
TUYA_PP_POWER_DP = get_env("TUYA_PP_POWER_DP", "19")


def _power_watts(response, power_dp, source):
    """Extract a finite power reading from a TinyTuya response, or return None."""
    logger.debug("Tuya power plug %s response: %r", source, response)
    if not isinstance(response, dict):
        logger.warning("Tuya power plug returned an invalid %s response", source)
        return None

    if response.get("Error") or response.get("Err"):
        logger.warning(
            "Tuya power plug %s request failed: %s",
            source, response.get("Error") or response.get("Err"),
        )
        return None

    dps = response.get("dps")
    if not isinstance(dps, dict):
        logger.warning("Tuya power plug %s response did not contain datapoints", source)
        return None

    logger.debug("Tuya power plug datapoints: %r", dps)
    raw_power = dps.get(str(power_dp))
    if raw_power is None:
        logger.warning(
            "Tuya power plug power datapoint %r was not present in %s; available datapoints: %s",
            str(power_dp), source, ", ".join(map(str, dps)),
        )
        return None

    try:
        # The configured power datapoint reports tenths of a watt.
        if isinstance(raw_power, bool):
            raise ValueError("Boolean is not a power reading")
        power_watts = float(raw_power) / 10.0
        if not math.isfinite(power_watts):
            raise ValueError("Non-finite power reading")
    except (TypeError, ValueError, OverflowError):
        logger.warning(
            "Tuya power plug datapoint %r is not a finite numeric value: %r",
            str(power_dp), raw_power,
        )
        return None

    return power_watts


@safe_task
def tuya_power_plug_task():
    """Read plug power in watts and write it to InfluxDB in kilowatts."""
    if not TUYA_PP_DEVICE_ID or not TUYA_PP_DEVICE_LOCALKEY:
        logger.warning(
            "Tuya power plug task skipped: set TUYA_PP_DEVICE_ID and "
            "TUYA_PP_DEVICE_LOCALKEY in the environment"
        )
        return

    try:
        power_dp = int(TUYA_PP_POWER_DP)
    except ValueError:
        logger.error("Tuya power plug datapoint ID must be an integer: %r", TUYA_PP_POWER_DP)
        return

    logger.info("Running Tuya power plug task...")
    device = tinytuya.Device(
        TUYA_PP_DEVICE_ID,
        TUYA_PP_DEVICE_IP,
        TUYA_PP_DEVICE_LOCALKEY,
        version=TUYA_PP_PROTOCOL_VERSION,
    )
    # updatedps() only triggers a measurement refresh; status() does the reading.
    try:
        device.updatedps(sorted({18, 20, power_dp}), nowait=True)
        time.sleep(1)
    except Exception as exc:
        logger.debug("Tuya power plug refresh request raised %s", type(exc).__name__)

    source = "status"
    power_watts = _power_watts(device.status(), power_dp, source)

    if power_watts is None:
        raise RuntimeError("Tuya power plug: no valid power reading; InfluxDB write skipped")

    power_kw = power_watts / 1000.0
    write_to_influx("tuya_power_plug", "act_power_kw", power_kw)
    logger.info(
        "Tuya power plug: act_power=%s W (%.3f kW) [source=%s]",
        power_watts, power_kw, source,
    )
