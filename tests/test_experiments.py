import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from src.benchmark import BY_NAME, _launch, _optional_mean, aggregate, run_campaign, summarize
from src.compression_study import CodecCfg, psnr, run_config, ssim
from src.media import VideoSource
from src.metrics import experiment_dir
from src.network import NetworkImpairment, PacketImpairmentSimulator


class PairedInputs(unittest.TestCase):
    def test_only_adaptation_changes(self):
        off, on = BY_NAME["loss5_no_adapt"], BY_NAME["loss5_adapt_rtcp"]
        self.assertEqual(replace(off, name=on.name, adapt_rtcp=True), on)

    def test_input_independent_of_wall_clock(self):
        a, b = VideoSource("synthetic"), VideoSource("synthetic")
        with patch("time.strftime", side_effect=AssertionError):
            for _ in range(3):
                np.testing.assert_array_equal(a.read(), b.read())

    def test_jitter_does_not_change_drop_pattern(self):
        cfg = NetworkImpairment(loss_rate=.2, seed=7)
        a = PacketImpairmentSimulator(cfg)
        b = PacketImpairmentSimulator(replace(cfg, jitter_ms=15))
        for _ in range(100):
            self.assertEqual(a.should_drop(), b.should_drop())
            b.next_delay_sec()

    def test_extra_packets_do_not_shift_next_frame(self):
        cfg = NetworkImpairment(loss_rate=.2, seed=11, jitter_ms=15)
        a, b = PacketImpairmentSimulator(cfg), PacketImpairmentSimulator(cfg)
        for i in range(10):
            a.begin_frame(i)
            b.begin_frame(i)
            for _ in range(8):
                self.assertEqual(a.should_drop(), b.should_drop())
                self.assertEqual(a.next_delay_sec(), b.next_delay_sec())
            b.should_drop()
            b.next_delay_sec()


class Measurements(unittest.TestCase):
    def setUp(self):
        self.tx = [dict(elapsed_s=i, frames_input=i*30, packets_sent=i*100,
                        sim_dropped=0, bitrate_bps=800000, rtt_ms=rtt)
                   for i, rtt in [(1, 99), (2, 0), (3, 6), (4, float("nan"))]]
        self.rx = [
            dict(elapsed_s=t, interval_s=dt, interval_bytes=size, packets_recv=pkts,
                 cum_lost=loss, frames_seen=n, frames_assembled=n, frames_decoded=n,
                 jitter_ms=j, latency_count=count, latency_ms_avg=lat)
            for t, dt, size, pkts, loss, n, j, count, lat in [
                (1, 1, 10000, 100, 5, 30, 50, 30, 100),
                (2, 1, 1000, 150, 5, 40, 1, 2, 1),
                (4, 2, 5000, 290, 15, 90, 4, 8, 6),
                (5, 1, 0, 290, 15, 90, 0, 0, 0),
            ]
        ]

    def test_rates_from_totals_weighted_latency_and_warmup(self):
        row = summarize(self.tx, self.rx, 120, 1)
        for key, expected in dict(measured_s=3, avg_fps_decoded=20, avg_kbps_recv=16,
                                  avg_loss_pct=5, avg_jitter_ms=3, avg_latency_ms=5,
                                  avg_rtt_ms=3).items():
            self.assertAlmostEqual(row[key], expected)
        self.assertIsNone(row["max_latency_ms"])

    def test_invalid_and_absent_values(self):
        rows = [{"v": v} for v in (-1, None, float("nan"), float("inf"))]
        self.assertIsNone(_optional_mean(rows, "v"))
        self.assertEqual(_optional_mean(rows + [{"v": 0}], "v"), 0)

    def test_incomplete_or_empty_trial_rejected(self):
        for tx, rx in [([], self.rx), (self.tx, []), (self.tx[:-1], self.rx),
                       (self.tx, self.rx[:2]), (self.tx, self.rx[1:])]:
            with self.assertRaises(ValueError):
                summarize(tx, rx, 120, 1)

    def test_summary_counts_valid_trials_and_sample_sd(self):
        rows = [dict(scenario="a", avg_rtt_ms=v) for v in (1, 3, None)]
        result = aggregate(rows)[0]
        self.assertEqual(result["avg_rtt_ms_n"], 2)
        self.assertEqual(result["avg_rtt_ms"], 2)
        self.assertAlmostEqual(result["avg_rtt_ms_sd"], 2**.5)

    def test_psnr_bgr_and_ssim_constant_fields(self):
        a = np.zeros((16, 16, 3), dtype=np.uint8)
        b = np.full_like(a, 10)
        c1 = (.01 * 255)**2
        self.assertAlmostEqual(ssim(a, b), c1 / (100 + c1))
        b[:, :, 1:] = 0
        self.assertAlmostEqual(psnr(a, b), 10 * np.log10(255**2 * 3 / 100))

    def test_empty_clip_rejected(self):
        with self.assertRaises(ValueError):
            run_config(CodecCfg("empty", "libx264", 30), [], 30)


class Isolation(unittest.TestCase):
    def test_fresh_directory_and_stale_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = experiment_dir(Path(tmp), "localhost")
            self.assertNotEqual(first, experiment_dir(Path(tmp), "localhost"))
            (first / "rx.csv").write_text("stale")
            with self.assertRaises(FileExistsError):
                _launch(first, BY_NAME["gop30_clean"], 5010, 90, 42)
            self.assertEqual((first / "rx.csv").read_text(), "stale")

    def test_duplicate_seeds_rejected(self):
        with self.assertRaises(ValueError):
            run_campaign(seeds=[1, 1])

    @patch("src.benchmark.subprocess.Popen")
    def test_receiver_startup_failure(self, popen):
        popen.return_value.poll.return_value = 1
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(RuntimeError):
            _launch(Path(tmp) / "trial", BY_NAME["gop30_clean"], 5010, 90, 42)
        self.assertEqual(popen.call_count, 1)

    def test_either_process_failing_stops_peer(self):
        for tx_code, rx_code in [(1, None), (None, 1)]:
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "trial"
                tx, rx = Mock(), Mock()
                tx.poll.return_value = tx_code
                rx.poll.return_value = rx_code

                def launch(cmd, **kwargs):
                    if "src.receiver" in cmd:
                        (folder / "rx.csv").write_text("header")
                        return rx
                    return tx

                with patch("src.benchmark.subprocess.Popen", side_effect=launch), self.assertRaises(RuntimeError):
                    _launch(folder, BY_NAME["gop30_clean"], 5010, 90, 42)
                (tx if tx_code is None else rx).kill.assert_called_once()
                tx.wait.assert_called_once()
                rx.wait.assert_called_once()
