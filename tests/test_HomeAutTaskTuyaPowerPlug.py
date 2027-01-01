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

    def test_triggers_refresh_then_reads_status(self):
        self.device.status.return_value = {"dps": {"19": "597"}}

        tuya_power_plug.tuya_power_plug_task()

        self.assertEqual(
            self.device.mock_calls,
            [call.updatedps([18, 19, 20], nowait=True), call.status()],
        )
        self.sleep.assert_called_once_with(1)
        self.assert_power_written(0.0597)

    def test_writes_zero_when_no_load_is_connected(self):
        self.device.status.return_value = {"dps": {"19": 0}}

        tuya_power_plug.tuya_power_plug_task()

        self.assert_power_written(0.0)

    def test_reads_status_when_refresh_raises(self):
        self.device.updatedps.side_effect = TimeoutError()
        self.device.status.return_value = {"dps": {"19": 597}}

        tuya_power_plug.tuya_power_plug_task()

        self.assert_power_written(0.0597)

    def test_invalid_responses_are_never_written(self):
        for invalid in (
            None, [], {}, {"dps": []}, {"dps": {"18": 1}}, {"dps": {"19": None}},
            {"dps": {"19": "bad"}}, {"dps": {"19": True}},
            {"dps": {"19": "NaN"}}, {"dps": {"19": "inf"}},
            {"Error": "bad request", "dps": {"19": 597}},
            {"Err": "905", "dps": {"19": 597}},
        ):
            with self.subTest(invalid=invalid):
                self.device.status.return_value = invalid

                with self.assertLogs("HomeAutCommon", level="WARNING") as captured:
                    tuya_power_plug.tuya_power_plug_task()

                self.write_to_influx.assert_not_called()
                self.assertTrue(any("InfluxDB write skipped" in msg for msg in captured.output))

    def test_status_exception_does_not_write(self):
        self.device.status.side_effect = TimeoutError("timed out")

        with self.assertLogs("HomeAutCommon", level="WARNING"):
            tuya_power_plug.tuya_power_plug_task()

        self.write_to_influx.assert_not_called()

    def test_uses_configured_datapoint(self):
        self.device.status.return_value = {"dps": {"42": 1000}}
        with patch.object(tuya_power_plug, "TUYA_PP_POWER_DP", "42"):
            tuya_power_plug.tuya_power_plug_task()

        self.device.updatedps.assert_called_once_with([18, 20, 42], nowait=True)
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
