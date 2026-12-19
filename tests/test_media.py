import unittest

from src.media.codec import AV_AVAILABLE, H264Decoder, H264Encoder, H264EncoderConfig
from src.media.video_io import VideoSource


class TestMediaLayer(unittest.TestCase):
    def test_synthetic_video_source(self) -> None:
        src = VideoSource(source="synthetic", width=320, height=240, fps=30)
        try:
            frame = src.read()
            self.assertIsNotNone(frame)
            assert frame is not None
            self.assertEqual(frame.shape, (240, 320, 3))
        finally:
            src.close()

    def test_encoder_config_validation(self) -> None:
        with self.assertRaises(ValueError):
            H264EncoderConfig(width=0)
        with self.assertRaises(ValueError):
            H264EncoderConfig(gop_size=0)

    @unittest.skipUnless(AV_AVAILABLE, "PyAV ('av') non installé dans cet environnement")
    def test_h264_encode_decode_roundtrip(self) -> None:
        src = VideoSource(source="synthetic", width=320, height=240, fps=30)
        enc = H264Encoder(H264EncoderConfig(width=320, height=240, fps=30, gop_size=15))
        dec = H264Decoder()
        try:
            decoded_count = 0
            for i in range(5):
                frame = src.read()
                assert frame is not None
                bitstream = enc.encode_bgr(frame, force_keyframe=(i == 0))
                self.assertGreater(len(bitstream), 0)
                out_frames = dec.decode(bitstream)
                decoded_count += len(out_frames)
            self.assertGreater(decoded_count, 0)
        finally:
            src.close()
            enc.close()
            dec.close()


if __name__ == "__main__":
    unittest.main()
