import unittest

from src.protocol.rtp import RTP_HEADER_SIZE, RTPPacket


class TestRTPPacket(unittest.TestCase):
    def test_pack_unpack_roundtrip(self) -> None:
        pkt = RTPPacket(
            sequence_number=1234,
            timestamp=90_000,
            ssrc=0xAABBCCDD,
            payload=b"\x65\x88\x84\x21",
            marker=True,
            payload_type=96,
        )
        raw = pkt.pack()
        self.assertEqual(len(raw), RTP_HEADER_SIZE + 4)
        self.assertEqual(raw[0], 0x80)
        self.assertEqual(raw[1], 0x80 | 96)

        decoded = RTPPacket.unpack(raw)
        self.assertEqual(decoded, pkt)

    def test_csrc_and_padding(self) -> None:
        # Paquet avec 1 CSRC et 2 octets de padding simulés
        pkt = RTPPacket(
            sequence_number=65535,
            timestamp=0xFFFFFFFF,
            ssrc=1,
            payload=b"hello\x00\x02",
            padding=True,
            csrc_list=(42,),
        )
        raw = pkt.pack()
        decoded = RTPPacket.unpack(raw)
        self.assertEqual(decoded.csrc_list, (42,))
        self.assertEqual(decoded.payload, b"hello")

    def test_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            RTPPacket(sequence_number=70000, timestamp=0, ssrc=1)
        with self.assertRaises(ValueError):
            RTPPacket.unpack(b"\x80\x60\x00")
        with self.assertRaises(ValueError):
            # Mauvaise version (V=1)
            RTPPacket.unpack(b"\x40\x60" + b"\x00" * 10)


if __name__ == "__main__":
    unittest.main()
