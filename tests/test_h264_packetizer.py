import unittest

from src.protocol.h264_packetizer import (
    ANNEX_B_START_CODE_4,
    H264Depacketizer,
    H264Packetizer,
    extract_nal_units,
    is_keyframe_nal,
    nal_type,
)


class TestH264Packetizer(unittest.TestCase):
    def test_extract_nal_units_mixed_start_codes(self) -> None:
        sps = b"\x67\x42\x00\x1e"
        pps = b"\x68\xce\x3c\x80"
        idr = b"\x65\x88\x84\x21\xaa\xbb"
        annex_b = b"\x00\x00\x00\x01" + sps + b"\x00\x00\x01" + pps + b"\x00\x00\x00\x01" + idr

        nals = extract_nal_units(annex_b)
        self.assertEqual(nals, [sps, pps, idr])
        self.assertEqual(nal_type(nals[0]), 7)
        self.assertEqual(nal_type(nals[1]), 8)
        self.assertTrue(is_keyframe_nal(nals[2]))

    def test_single_nal_roundtrip(self) -> None:
        packetizer = H264Packetizer(max_payload_size=1400)
        depacketizer = H264Depacketizer()

        sps = b"\x67\x42\x00\x1e"
        p_frame = b"\x41\x9a\x24\x6c\x11\x22"
        frame = ANNEX_B_START_CODE_4 + sps + ANNEX_B_START_CODE_4 + p_frame

        pkts = packetizer.packetize_frame(frame)
        self.assertEqual(len(pkts), 2)
        self.assertFalse(pkts[0][1])  # marker False sur SPS
        self.assertTrue(pkts[1][1])   # marker True sur dernière NAL

        out1 = depacketizer.push_packet(pkts[0][0], pkts[0][1], sequence_number=10)
        self.assertIsNone(out1)
        out2 = depacketizer.push_packet(pkts[1][0], pkts[1][1], sequence_number=11)
        self.assertEqual(out2, frame)

    def test_fua_fragmentation_and_reassembly(self) -> None:
        packetizer = H264Packetizer(max_payload_size=100)
        depacketizer = H264Depacketizer()

        # Grande image IDR de 350 octets -> doit être fragmentée en FU-A
        idr = b"\x65" + bytes(range(250)) + bytes(range(99))
        frame = ANNEX_B_START_CODE_4 + idr

        pkts = packetizer.packetize_frame(frame)
        self.assertGreater(len(pkts), 3)
        for idx, (payload, marker) in enumerate(pkts):
            self.assertLessEqual(len(payload), 100)
            self.assertEqual(payload[0] & 0x1F, 28)  # Type FU-A = 28
            self.assertEqual(marker, idx == len(pkts) - 1)

        reconstructed = None
        for seq, (payload, marker) in enumerate(pkts, start=500):
            res = depacketizer.push_packet(payload, marker, sequence_number=seq)
            if res is not None:
                reconstructed = res

        self.assertEqual(reconstructed, frame)

    def test_fua_packet_loss_aborts_corrupted_nal(self) -> None:
        packetizer = H264Packetizer(max_payload_size=100)
        depacketizer = H264Depacketizer()

        idr = b"\x65" + b"\xaa" * 300
        pkts = packetizer.packetize_frame(ANNEX_B_START_CODE_4 + idr)
        self.assertGreaterEqual(len(pkts), 3)

        # On saute le 2e fragment (perte réseau simulée)
        depacketizer.push_packet(pkts[0][0], pkts[0][1], sequence_number=1)
        res = depacketizer.push_packet(pkts[-1][0], pkts[-1][1], sequence_number=len(pkts))
        self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
