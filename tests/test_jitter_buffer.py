import unittest

from src.network.jitter_buffer import JitterBuffer
from src.protocol.rtp import RTPPacket


def _make_pkt(seq: int) -> RTPPacket:
    return RTPPacket(sequence_number=seq, timestamp=seq * 3000, ssrc=1, payload=b"x")


class TestJitterBuffer(unittest.TestCase):
    def test_in_order_immediate_release(self) -> None:
        jb = JitterBuffer(max_delay_ms=40.0)
        for seq in (10, 11, 12):
            jb.push(_make_pkt(seq), now_sec=1.0)
        out = jb.pop_ready(now_sec=1.0)
        self.assertEqual([p.sequence_number for p in out], [10, 11, 12])
        self.assertEqual(jb.packets_reordered, 0)

    def test_reordering_within_window(self) -> None:
        jb = JitterBuffer(max_delay_ms=50.0)
        jb.push(_make_pkt(10), now_sec=1.000)
        self.assertEqual([p.sequence_number for p in jb.pop_ready(now_sec=1.000)], [10])

        # Paquet 12 arrive avant 11 : doit attendre 11
        jb.push(_make_pkt(12), now_sec=1.005)
        self.assertEqual(jb.pop_ready(now_sec=1.010), [])

        # Paquet 11 arrive : 11 et 12 sortent ensemble dans l'ordre
        jb.push(_make_pkt(11), now_sec=1.015)
        out = jb.pop_ready(now_sec=1.015)
        self.assertEqual([p.sequence_number for p in out], [11, 12])
        self.assertEqual(jb.packets_reordered, 1)

    def test_timeout_skips_lost_packet(self) -> None:
        jb = JitterBuffer(max_delay_ms=40.0)
        jb.push(_make_pkt(1), now_sec=0.000)
        self.assertEqual(len(jb.pop_ready(now_sec=0.000)), 1)

        # Paquet 2 est perdu, paquet 3 arrive à t=0.010
        jb.push(_make_pkt(3), now_sec=0.010)
        self.assertEqual(jb.pop_ready(now_sec=0.030), [])  # Pas encore expiré (20 ms < 40 ms)

        # À t=0.055 (45 ms >= 40 ms), paquet 3 est libéré
        out = jb.pop_ready(now_sec=0.055)
        self.assertEqual([p.sequence_number for p in out], [3])

        # Si le paquet 2 arrive très en retard après coup, il est ignoré
        jb.push(_make_pkt(2), now_sec=0.060)
        self.assertEqual(jb.packets_dropped_late, 1)

    def test_sequence_wraparound(self) -> None:
        jb = JitterBuffer(max_delay_ms=40.0)
        for seq in (65534, 65535, 0, 1):
            jb.push(_make_pkt(seq), now_sec=1.0)
        out = jb.pop_ready(now_sec=1.0)
        self.assertEqual([p.sequence_number for p in out], [65534, 65535, 0, 1])

    def test_duplicate_packet_ignored(self) -> None:
        jb = JitterBuffer(max_delay_ms=40.0)
        jb.push(_make_pkt(5), now_sec=1.0)
        jb.pop_ready(now_sec=1.0)
        jb.push(_make_pkt(7), now_sec=1.0)
        jb.push(_make_pkt(7), now_sec=1.0)
        self.assertEqual(jb.packets_duplicated, 1)


if __name__ == "__main__":
    unittest.main()
