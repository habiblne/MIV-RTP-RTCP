import unittest

try:
    import numpy as np

    from src.media import H264Encoder, H264EncoderConfig
    from src.protocol.h264_packetizer import extract_nal_units

    OK = True
except ImportError:  # pragma: no cover
    OK = False


def _frames(n, seed=0):
    rng = np.random.default_rng(seed)
    base = np.full((480, 640, 3), 90, dtype=np.uint8)
    for _ in range(n):
        yield np.clip(base + rng.integers(-25, 25, base.shape), 0, 255).astype(np.uint8)


def _idr_count(data):
    # zerolatency => plusieurs slices par image : on compte les images IDR, pas les NAL
    return int(any(n[0] & 0x1F == 5 for n in extract_nal_units(data)))


@unittest.skipUnless(OK, "PyAV/numpy requis")
class EncoderBitrateTest(unittest.TestCase):
    def test_live_update_changes_rate_without_recreating_context(self):
        enc = H264Encoder(H264EncoderConfig(bitrate=800_000, gop_size=1000))
        ctx = enc._codec
        list(map(enc.encode_bgr, _frames(60)))  # chauffe le contrôle de débit
        enc.update_bitrate(200_000)
        self.assertIs(enc._codec, ctx)
        list(map(enc.encode_bgr, _frames(60, 1)))
        low = sum(len(enc.encode_bgr(f)) for f in _frames(90, 2)) * 8 / 3
        self.assertLess(low, 400_000)
        enc.close()

    def test_update_does_not_emit_idr_and_force_does(self):
        enc = H264Encoder(H264EncoderConfig(bitrate=800_000, gop_size=1000))
        frames = list(_frames(40))
        first = [enc.encode_bgr(f) for f in frames[:20]]
        self.assertEqual(_idr_count(first[0]), 1)
        enc.update_bitrate(400_000)
        mid = [enc.encode_bgr(f) for f in frames[20:30]]
        self.assertEqual(sum(_idr_count(d) for d in mid), 0)
        forced = enc.encode_bgr(frames[30], force_keyframe=True)
        self.assertEqual(_idr_count(forced), 1)
        enc.close()


if __name__ == "__main__":
    unittest.main()
