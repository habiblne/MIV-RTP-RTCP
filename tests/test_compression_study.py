import unittest

import numpy as np

from src.compression_study import CodecCfg, psnr, run_config, ssim, synthetic_clip


class MetricsTest(unittest.TestCase):
    def test_identical_images(self):
        img = synthetic_clip(1, 64, 64)[0]
        self.assertEqual(psnr(img, img), 99.0)
        self.assertAlmostEqual(ssim(img, img), 1.0, places=6)

    def test_psnr_known_value(self):
        a = np.zeros((16, 16, 3), np.uint8)
        b = np.full((16, 16, 3), 10, np.uint8)  # MSE = 100
        self.assertAlmostEqual(psnr(a, b), 10 * np.log10(255**2 / 100), places=6)

    def test_ssim_decreases_with_noise(self):
        img = synthetic_clip(1, 128, 128)[0]
        noisy = np.clip(img + np.random.default_rng(0).normal(0, 25, img.shape), 0, 255).astype(np.uint8)
        self.assertLess(ssim(img, noisy), 0.95)


class RunConfigTest(unittest.TestCase):
    def test_bframes_add_delay_and_b_pictures(self):
        frames = synthetic_clip(40, 128, 96)
        opts = {"preset": "veryfast", "profile": "main", "rc-lookahead": "0"}
        b0 = run_config(CodecCfg("b0", "libx264", 30, 0, 300_000, options=opts), frames, 30)
        b2 = run_config(CodecCfg("b2", "libx264", 30, 2, 300_000, options=opts), frames, 30)
        self.assertEqual(b0["n_B"], 0)
        self.assertGreater(b2["n_B"], 0)
        self.assertGreater(b2["enc_delay_ms"], b0["enc_delay_ms"])
        self.assertGreater(b0["psnr_db"], 25)


if __name__ == "__main__":
    unittest.main()
