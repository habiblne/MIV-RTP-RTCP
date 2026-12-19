"""Buffer de gigue (Jitter Buffer) avec réordonnancement RTP 16 bits."""

from __future__ import annotations

import heapq
import time
from dataclasses import dataclass

from src.protocol.rtp import RTPPacket


@dataclass(slots=True)
class _BufferedPacket:
    ext_seq: int
    arrival_sec: float
    packet: RTPPacket

    def __lt__(self, other: _BufferedPacket) -> bool:
        return self.ext_seq < other.ext_seq


class JitterBuffer:
    """Réordonne les paquets RTP et absorbe la gigue réseau sur une fenêtre bornée.

    - Si le paquet attendu (``next_ext_seq``) est présent, il est libéré immédiatement.
    - En cas de trou dans la séquence, on attend au maximum ``max_delay_ms`` avant de
      considérer le paquet manquant comme définitivement perdu et de libérer la suite.
    """

    def __init__(self, max_delay_ms: float = 40.0, max_capacity: int = 512) -> None:
        if max_delay_ms < 0:
            raise ValueError("max_delay_ms doit être >= 0")
        if max_capacity <= 0:
            raise ValueError("max_capacity doit être > 0")

        self.max_delay_sec = max_delay_ms / 1000.0
        self.max_capacity = max_capacity

        self._heap: list[_BufferedPacket] = []
        self._seen_seqs: set[int] = set()
        self._initialized = False
        self._next_ext_seq = 0
        self._highest_ext_seq = 0

        # Compteurs de diagnostic
        self.packets_in = 0
        self.packets_out = 0
        self.packets_dropped_late = 0
        self.packets_duplicated = 0
        self.packets_reordered = 0

    def _unfold_seq(self, seq16: int) -> int:
        """Convertit un numéro de séquence 16 bits en séquence monotone étendue."""
        if not self._initialized:
            return seq16
        # Différence signée modulo 65536 par rapport à la plus haute séquence vue
        ref16 = self._highest_ext_seq & 0xFFFF
        diff = (seq16 - ref16) & 0xFFFF
        if diff >= 0x8000:
            diff -= 0x10000
        return self._highest_ext_seq + diff

    def push(self, packet: RTPPacket, now_sec: float | None = None) -> None:
        """Insère un paquet RTP reçu dans le buffer."""
        if now_sec is None:
            now_sec = time.monotonic()

        self.packets_in += 1
        ext_seq = self._unfold_seq(packet.sequence_number)

        if not self._initialized:
            self._initialized = True
            self._next_ext_seq = ext_seq
            self._highest_ext_seq = ext_seq
        else:
            if ext_seq < self._next_ext_seq:
                self.packets_dropped_late += 1
                return
            if ext_seq in self._seen_seqs:
                self.packets_duplicated += 1
                return
            if ext_seq < self._highest_ext_seq:
                self.packets_reordered += 1
            else:
                self._highest_ext_seq = ext_seq

        heapq.heappush(self._heap, _BufferedPacket(ext_seq, now_sec, packet))
        self._seen_seqs.add(ext_seq)

        # Garde-fou anti-débordement mémoire
        while len(self._heap) > self.max_capacity:
            oldest = heapq.heappop(self._heap)
            self._seen_seqs.discard(oldest.ext_seq)
            if oldest.ext_seq >= self._next_ext_seq:
                self._next_ext_seq = oldest.ext_seq + 1
            self.packets_dropped_late += 1

    def pop_ready(self, now_sec: float | None = None) -> list[RTPPacket]:
        """Retourne les paquets prêts à être décodés dans l'ordre de séquence."""
        if now_sec is None:
            now_sec = time.monotonic()

        ready: list[RTPPacket] = []
        while self._heap:
            head = self._heap[0]

            if head.ext_seq < self._next_ext_seq:
                # Ne devrait pas arriver sauf nettoyage ; on purge
                heapq.heappop(self._heap)
                self._seen_seqs.discard(head.ext_seq)
                continue

            if head.ext_seq == self._next_ext_seq:
                heapq.heappop(self._heap)
                self._seen_seqs.discard(head.ext_seq)
                ready.append(head.packet)
                self._next_ext_seq += 1
                self.packets_out += 1
                continue

            # Trou dans la séquence : on vérifie si le délai max est expiré
            if (now_sec - head.arrival_sec) >= self.max_delay_sec:
                # On considère les paquets manquants avant head.ext_seq comme perdus
                self._next_ext_seq = head.ext_seq
                heapq.heappop(self._heap)
                self._seen_seqs.discard(head.ext_seq)
                ready.append(head.packet)
                self._next_ext_seq += 1
                self.packets_out += 1
            else:
                break

        return ready

    def reset(self) -> None:
        """Vide le buffer et réinitialise le suivi de séquence."""
        self._heap.clear()
        self._seen_seqs.clear()
        self._initialized = False
        self._next_ext_seq = 0
        self._highest_ext_seq = 0
