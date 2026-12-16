import unittest
from unittest.mock import Mock, patch

import HomeAutTaskTuyaPowerPlug as tuya_power_plug


class TuyaPowerPlugTaskTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock()
        self.device.status.return_value = {"dps": {"18": 1, "20": 2}}
        self.device_patcher = patch.object(
            tuya_power_plug.tinytuya, "Device", return_value=self.device
        )
        self.write_patcher = patch.object(tuya_power_plug, "write_to_influx")
        self.device_patcher.start()
        self.write_to_influx = self.write_patcher.start()
        self.addCleanup(self.device_patcher.stop)
        self.addCleanup(self.write_patcher.stop)

    def test_reads_power_from_full_status(self):
        self.device.status.return_value = {
            "dps": {"18": 255, "19": "597", "20": 2362}
        }

        tuya_power_plug.tuya_power_plug_task()

        self.device.status.assert_called_once_with()
        self.device.updatedps.assert_not_called()
        self.write_to_influx.assert_called_once()
        measurement, field, power_kw = self.write_to_influx.call_args.args
        self.assertEqual((measurement, field), ("tuya_power_plug", "act_power_kw"))
        self.assertAlmostEqual(power_kw, 0.0597)

    def test_writes_zero_when_no_load_is_connected(self):
        self.device.status.return_value = {
            "dps": {"18": 0, "19": 0, "20": 2354}
        }

        tuya_power_plug.tuya_power_plug_task()

        self.device.status.assert_called_once_with()
        self.write_to_influx.assert_called_once_with(
            "tuya_power_plug", "act_power_kw", 0.0
        )

    def test_does_not_write_when_power_datapoint_is_missing_from_status(self):
        with self.assertLogs("HomeAutCommon", level="WARNING") as captured:
            tuya_power_plug.tuya_power_plug_task()

        self.device.status.assert_called_once_with()
        self.write_to_influx.assert_not_called()
        self.assertTrue(
            any("available datapoints: 18, 20" in message for message in captured.output)
        )


if __name__ == "__main__":
    unittest.main()
