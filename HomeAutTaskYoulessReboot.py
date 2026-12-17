#!/usr/bin/env python3
"""Periodically reboot the Youless LS120 as preventive maintenance."""

import time
from urllib.parse import urlsplit

import requests

import HomeAutCommon
from HomeAutCommon import (
    REQUEST_TIMEOUT_DEFAULT,
    logger,
    parse_youless_response,
    safe_request,
    safe_task,
)

RECOVERY_ATTEMPTS = 5
RECOVERY_INTERVAL = 5
PROBE_TIMEOUT = 3


def _youless_origin():
    """Use only the primary configured Youless, never a fallback device."""
    parsed = urlsplit(HomeAutCommon.YOULESS_URL or "http://youless/e")
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("YOULESS_URL must be an HTTP(S) URL without embedded credentials")
    return f"{parsed.scheme}://{parsed.netloc}"


def _get_once(url, timeout):
    """Make one request without redirects (important for a reboot command)."""
    response = safe_request(
        "GET", url, max_retries=1, timeout=timeout, allow_redirects=False
    )
    if response.status_code != 200:
        raise RuntimeError(f"Youless returned HTTP {response.status_code}")
    return response


@safe_task
def youless_reboot_task():
    """Request a single LS120 reboot and check that /e is readable afterward."""
    if HomeAutCommon.TEST_MODE:
        logger.info("Skipping Youless reboot in test mode")
        return

    origin = _youless_origin()
    logger.info("Running Youless reboot task for %s", origin)

    # Confirm the target model before sending the undocumented reboot request.
    device_info = _get_once(f"{origin}/d", PROBE_TIMEOUT).json()
    if not isinstance(device_info, dict) or device_info.get("model") != "LS120":
        raise RuntimeError("Youless reboot skipped: target did not identify itself as LS120")

    # The device may close the connection as it restarts. Never repeat the
    # reboot request: its delivery can be ambiguous if the connection drops.
    acknowledged = False
    try:
        _get_once(f"{origin}/S?rb=", REQUEST_TIMEOUT_DEFAULT)
        acknowledged = True
        logger.info("Youless reboot request acknowledged (HTTP 200)")
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
        logger.warning(
            "Youless reboot response interrupted; command delivery is uncertain. "
            "Checking recovery without retrying the reboot"
        )

    # Give the device time to restart. Check real meter data, not just ping.
    for attempt in range(1, RECOVERY_ATTEMPTS + 1):
        time.sleep(RECOVERY_INTERVAL)
        try:
            response = _get_once(f"{origin}/e", PROBE_TIMEOUT)
        except (requests.exceptions.RequestException, RuntimeError) as exc:
            logger.warning(
                "Youless recovery check %d/%d failed: %s", attempt, RECOVERY_ATTEMPTS, exc
            )
            continue

        data = parse_youless_response(response.text)
        if all(data.get(field) is not None for field in ("p1", "p2", "pwr")):
            logger.info("Youless electricity readings available after reboot request")
            if not acknowledged:
                raise RuntimeError(
                    "Youless is reachable but reboot command delivery could not be confirmed"
                )
            return

        logger.warning(
            "Youless recovery check %d/%d returned incomplete meter data",
            attempt, RECOVERY_ATTEMPTS,
        )

    raise RuntimeError("Youless electricity readings did not recover within the verification window")
