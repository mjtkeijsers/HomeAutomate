import unittest
from unittest.mock import Mock, call, patch

import HomeAutTaskTuyaPowerPlug as tuya_power_plug


class TuyaPowerPlugTaskTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock()
        self.device.updatedps.return_value = {"dps": {"18": 1, "20": 2}}
        self.device.status.return_value = {"dps": {"18": 1, "20": 2}}
        patchers = (
            patch.multiple(
                tuya_power_plug,
                TUYA_PP_DEVICE_ID="test-device",
                TUYA_PP_DEVICE_LOCALKEY="test-key",
                TUYA_PP_DEVICE_IP="192.0.2.1",
                TUYA_PP_PROTOCOL_VERSION=3.3,
                TUYA_PP_POWER_DP="19",
            ),
            patch.object(tuya_power_plug.tinytuya, "Device", return_value=self.device),
            patch.object(tuya_power_plug, "write_to_influx"),
            patch.object(tuya_power_plug.time, "sleep"),
        )
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write_to_influx = tuya_power_plug.write_to_influx
        self.sleep = tuya_power_plug.time.sleep

    def assert_power_written(self, expected_kw):
        self.write_to_influx.assert_called_once()
        measurement, field, power_kw = self.write_to_influx.call_args.args
        self.assertEqual((measurement, field), ("tuya_power_plug", "act_power_kw"))
        self.assertAlmostEqual(power_kw, expected_kw)

    def test_prefers_refreshed_power_over_cached_status(self):
        self.device.updatedps.return_value = {"dps": {"19": "597"}}
        self.device.status.return_value = {"dps": {"19": 599}}
        with self.assertLogs("HomeAutCommon", level="INFO") as captured:
            tuya_power_plug.tuya_power_plug_task()

        self.device.updatedps.assert_called_once_with([19])
        self.device.status.assert_not_called()
        self.sleep.assert_not_called()
        self.assert_power_written(0.0597)
        self.assertTrue(any("source=updatedps" in msg for msg in captured.output))

    def test_writes_zero_when_no_load_is_connected(self):
        self.device.updatedps.return_value = {"dps": {"19": 0}}

        tuya_power_plug.tuya_power_plug_task()

        self.device.updatedps.assert_called_once_with([19])
        self.device.status.assert_not_called()
        self.sleep.assert_not_called()
        self.assert_power_written(0.0)

    def test_retries_once_when_power_datapoint_is_missing(self):
        self.device.updatedps.side_effect = [
            {"dps": {"18": 1, "20": 2}},
            {"dps": {"19": "1234"}},
        ]

        tuya_power_plug.tuya_power_plug_task()

        self.assertEqual(self.device.mock_calls, [call.updatedps([19]), call.updatedps([19])])
        self.sleep.assert_called_once_with(0.2)
        self.assert_power_written(0.1234)

    def test_refresh_error_or_exception_retries_then_uses_valid_update(self):
        for error in ({"Error": "Network Error", "Err": "905"}, TimeoutError()):
            with self.subTest(error=error):
                self.device.reset_mock()
                self.write_to_influx.reset_mock()
                self.sleep.reset_mock()
                self.device.updatedps.side_effect = [error, {"dps": {"19": 597}}]

                tuya_power_plug.tuya_power_plug_task()

                self.assertEqual(self.device.mock_calls, [call.updatedps([19]), call.updatedps([19])])
                self.sleep.assert_called_once_with(0.2)
                self.assert_power_written(0.0597)

    def test_uses_status_as_logged_fallback_after_two_failed_refreshes(self):
        self.device.status.return_value = {"dps": {"18": 255, "19": "597", "20": 2362}}

        with self.assertLogs("HomeAutCommon", level="INFO") as captured:
            tuya_power_plug.tuya_power_plug_task()

        self.assertEqual(
            self.device.mock_calls,
            [call.updatedps([19]), call.updatedps([19]), call.status()],
        )
        self.sleep.assert_called_once_with(0.2)
        self.assert_power_written(0.0597)
        self.assertTrue(any("power may be cached" in msg for msg in captured.output))
        self.assertTrue(any("source=status" in msg for msg in captured.output))

    def test_fallback_accepts_zero(self):
        self.device.status.return_value = {"dps": {"19": 0}}

        tuya_power_plug.tuya_power_plug_task()

        self.device.status.assert_called_once_with()
        self.assert_power_written(0.0)

    def test_does_not_write_when_power_datapoint_is_missing_from_both(self):
        with self.assertLogs("HomeAutCommon", level="WARNING") as captured:
            tuya_power_plug.tuya_power_plug_task()

        self.device.status.assert_called_once_with()
        self.assertEqual(self.device.updatedps.call_count, 2)
        self.write_to_influx.assert_not_called()
        self.assertTrue(any("available datapoints: 18, 20" in msg for msg in captured.output))
        self.assertTrue(any("InfluxDB write skipped" in msg for msg in captured.output))

    def test_invalid_responses_are_never_written(self):
        for invalid in (
            None, [], {}, {"dps": []}, {"dps": {"19": None}},
            {"dps": {"19": "bad"}}, {"dps": {"19": True}},
            {"dps": {"19": "NaN"}}, {"dps": {"19": "inf"}},
            {"Error": "bad request", "dps": {"19": 597}},
            {"Err": "905", "dps": {"19": 597}},
        ):
            with self.subTest(invalid=invalid):
                self.device.reset_mock()
                self.write_to_influx.reset_mock()
                self.sleep.reset_mock()
                self.device.updatedps.return_value = invalid
                self.device.status.return_value = invalid

                with self.assertLogs("HomeAutCommon", level="WARNING") as captured:
                    tuya_power_plug.tuya_power_plug_task()

                self.assertEqual(
                    self.device.mock_calls,
                    [call.updatedps([19]), call.updatedps([19]), call.status()],
                )
                self.write_to_influx.assert_not_called()
                self.assertTrue(any("InfluxDB write skipped" in msg for msg in captured.output))

    def test_status_exception_does_not_write(self):
        self.device.status.side_effect = TimeoutError("timed out")

        with self.assertLogs("HomeAutCommon", level="WARNING"):
            tuya_power_plug.tuya_power_plug_task()

        self.device.status.assert_called_once_with()
        self.write_to_influx.assert_not_called()

    def test_uses_configured_datapoint(self):
        self.device.updatedps.return_value = {"dps": {"42": 1000}}
        with patch.object(tuya_power_plug, "TUYA_PP_POWER_DP", "42"):
            tuya_power_plug.tuya_power_plug_task()

        self.device.updatedps.assert_called_once_with([42])
        self.device.status.assert_not_called()
        self.assert_power_written(0.1)

    def test_skips_when_configuration_is_missing(self):
        with patch.object(tuya_power_plug, "TUYA_PP_DEVICE_ID", None):
            tuya_power_plug.tuya_power_plug_task()

        tuya_power_plug.tinytuya.Device.assert_not_called()
        self.write_to_influx.assert_not_called()

    def test_skips_invalid_datapoint_configuration(self):
        with patch.object(tuya_power_plug, "TUYA_PP_POWER_DP", "invalid"):
            tuya_power_plug.tuya_power_plug_task()

        tuya_power_plug.tinytuya.Device.assert_not_called()
        self.write_to_influx.assert_not_called()


if __name__ == "__main__":
    unittest.main()
