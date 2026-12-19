import csv
import tempfile
import unittest
from pathlib import Path

from src.metrics import CSVLogger, RTCPBitrateController


class TestMetrics(unittest.TestCase):
    def test_csv_logger_writes_header_and_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "sub" / "metrics.csv"
            logger = CSVLogger(path, ["t", "loss"])
            logger.log({"t": 1.0, "loss": 0.5})
            logger.log({"t": 2.0, "loss": 1.0})
            logger.close()

            with path.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["t"], "1.0")
            self.assertEqual(rows[1]["loss"], "1.0")

    def test_rtcp_bitrate_controller_aimd(self) -> None:
        ctrl = RTCPBitrateController(
            initial_bitrate=800_000,
            min_bitrate=200_000,
            max_bitrate=1_000_000,
            cooldown_sec=1.0,
        )

        # Perte sévère (~10 % -> fraction_lost = 26/256) : baisse -25% + forçage IDR
        d1 = ctrl.evaluate(fraction_lost_byte=26, now_sec=10.0)
        self.assertEqual(d1.new_bitrate, 600_000)
        self.assertTrue(d1.force_keyframe)

        # Pendant le cooldown : pas de changement de bitrate
        d2 = ctrl.evaluate(fraction_lost_byte=0, now_sec=10.5)
        self.assertEqual(d2.new_bitrate, 600_000)
        self.assertEqual(d2.reason, "cooldown")

        # Après cooldown, 0% perte : hausse additive +50 kbps
        d3 = ctrl.evaluate(fraction_lost_byte=0, now_sec=12.0)
        self.assertEqual(d3.new_bitrate, 650_000)
        self.assertFalse(d3.force_keyframe)


if __name__ == "__main__":
    unittest.main()
