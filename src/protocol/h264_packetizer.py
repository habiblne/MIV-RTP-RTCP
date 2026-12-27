"""Paquetisation et dépaquetisation H.264 sur RTP selon la RFC 6184.

Gère :
- L'extraction des unités NAL depuis un flux Annex B (start codes 3 ou 4 octets).
- L'encapsulation Single NAL Unit (taille <= MAX_RTP_PAYLOAD_SIZE).
- La fragmentation FU-A (type 28) lorsque la NAL dépasse le MTU utile.
- Le réassemblage côté récepteur avec détection de perte de fragments.
"""

from __future__ import annotations

from src.config import MAX_RTP_PAYLOAD_SIZE

ANNEX_B_START_CODE_4 = b"\x00\x00\x00\x01"
ANNEX_B_START_CODE_3 = b"\x00\x00\x01"

NAL_TYPE_NON_IDR = 1
NAL_TYPE_IDR = 5
NAL_TYPE_SEI = 6
NAL_TYPE_SPS = 7
NAL_TYPE_PPS = 8
NAL_TYPE_FU_A = 28


def nal_type(nal: bytes) -> int:
    """Retourne le type (5 bits faibles du premier octet) d'une unité NAL."""
    if not nal:
        raise ValueError("Unité NAL vide")
    return nal[0] & 0x1F


def is_keyframe_nal(nal: bytes) -> bool:
    """Indique si la NAL correspond à une image clé IDR (type 5)."""
    return bool(nal) and (nal[0] & 0x1F) == NAL_TYPE_IDR


def extract_nal_units(annex_b_data: bytes) -> list[bytes]:
    """Extrait les unités NAL brutes (sans start codes) d'un buffer Annex B."""
    nals: list[bytes] = []
    n = len(annex_b_data)
    i = 0

    def _find_start_code(start: int) -> tuple[int, int]:
        """Retourne (index_debut_code, longueur_code) ou (-1, 0)."""
        idx = start
        while idx < n - 2:
            pos = annex_b_data.find(b"\x00\x00", idx)
            if pos == -1:
                return -1, 0
            if pos + 2 < n and annex_b_data[pos + 2] == 0x01:
                return pos, 3
            if pos + 3 < n and annex_b_data[pos + 2] == 0x00 and annex_b_data[pos + 3] == 0x01:
                return pos, 4
            idx = pos + 1
        return -1, 0

    sc_pos, sc_len = _find_start_code(0)
    if sc_pos == -1:
        # Cas de secours : donnée déjà sans start code
        return [annex_b_data] if annex_b_data else []

    while sc_pos != -1:
        nal_start = sc_pos + sc_len
        next_pos, next_len = _find_start_code(nal_start)
        nal_end = next_pos if next_pos != -1 else n
        if nal_end > nal_start:
            nals.append(annex_b_data[nal_start:nal_end])
        sc_pos, sc_len = next_pos, next_len

    return nals


class H264Packetizer:
    """Découpe un flux H.264 (Annex B) en payloads RTP conformes à la RFC 6184."""

    def __init__(self, max_payload_size: int = MAX_RTP_PAYLOAD_SIZE) -> None:
        if max_payload_size < 16:
            raise ValueError("max_payload_size doit être >= 16 octets")
        self.max_payload_size = max_payload_size

    def packetize_nal(self, nal: bytes, is_last_nal_of_frame: bool) -> list[tuple[bytes, bool]]:
        """Encapsule une seule NAL en un ou plusieurs payloads (payload, marker)."""
        if not nal:
            return []

        # Cas A : Single NAL Unit Packet
        if len(nal) <= self.max_payload_size:
            return [(nal, is_last_nal_of_frame)]

        # Cas B : Fragmentation Unit FU-A (type 28)
        nal_header = nal[0]
        f_nri = nal_header & 0xE0  # Conserve F (bit 7) et NRI (bits 6..5)
        orig_type = nal_header & 0x1F
        fu_indicator = f_nri | NAL_TYPE_FU_A

        body = nal[1:]
        max_frag_size = self.max_payload_size - 2  # 2 octets pour FU Indicator + FU Header
        fragments: list[tuple[bytes, bool]] = []

        total_len = len(body)
        offset = 0
        while offset < total_len:
            end = min(offset + max_frag_size, total_len)
            is_start = offset == 0
            is_end = end == total_len

            fu_header = orig_type
            if is_start:
                fu_header |= 0x80  # Bit S (Start)
            if is_end:
                fu_header |= 0x40  # Bit E (End)

            payload = bytes((fu_indicator, fu_header)) + body[offset:end]
            marker = is_end and is_last_nal_of_frame
            fragments.append((payload, marker))
            offset = end

        return fragments

    def packetize_frame(self, annex_b_frame: bytes) -> list[tuple[bytes, bool]]:
        """Découpe toutes les NAL d'une image H.264 en liste de (payload_rtp, marker)."""
        nals = [nal for nal in extract_nal_units(annex_b_frame) if nal]
        if not nals:
            return []

        packets: list[tuple[bytes, bool]] = []
        last_idx = len(nals) - 1
        for idx, nal in enumerate(nals):
            packets.extend(self.packetize_nal(nal, is_last_nal_of_frame=(idx == last_idx)))
        return packets


class H264Depacketizer:
    """Réassemble les payloads RTP H.264 (Single NAL et FU-A) en images Annex B."""

    def __init__(self) -> None:
        self._frame_nals: list[bytes] = []
        self._fu_buffer = bytearray()
        self._fu_active: bool = False
        self._timestamp: int | None = None
        self._next_seq: int | None = None
        self._damaged = False

    def reset(self) -> None:
        self._clear_frame()
        self._next_seq = None
        self._timestamp = None

    def _clear_frame(self) -> None:
        self._frame_nals.clear()
        self._fu_buffer.clear()
        self._fu_active = False
        self._damaged = False

    def push_packet(
        self, payload: bytes, marker: bool, sequence_number: int, timestamp: int | None = None
    ) -> bytes | None:
        """Une seule image par timestamp. En cas de doute, abandonner toute l'image."""
        if timestamp != self._timestamp:
            self._clear_frame()  # Marqueur précédent perdu : ne jamais mélanger deux images.
            self._timestamp = timestamp
        if self._next_seq is not None and sequence_number != self._next_seq:
            # Même en début d'image, le trou peut cacher ses premières tranches.
            self._damaged = True
        self._next_seq = (sequence_number + 1) & 0xFFFF

        if not self._damaged and not self._append_payload(payload):
            self._damaged = True
        if not marker:
            return None

        frame = None
        if not self._damaged and not self._fu_active and any(
            nal_type(nal) in (NAL_TYPE_NON_IDR, NAL_TYPE_IDR) for nal in self._frame_nals
        ):
            frame = b"".join(ANNEX_B_START_CODE_4 + nal for nal in self._frame_nals)
        self._clear_frame()
        return frame

    def _append_payload(self, payload: bytes) -> bool:
        if not payload or payload[0] & 0x80:
            return False
        kind = nal_type(payload)
        if 1 <= kind <= 23:
            if self._fu_active or len(payload) < 2:
                return False
            self._frame_nals.append(payload)
            return True
        if kind != NAL_TYPE_FU_A or len(payload) < 2:
            return False

        start, end = bool(payload[1] & 0x80), bool(payload[1] & 0x40)
        original = payload[1] & 0x1F
        if (start and end) or not 1 <= original <= 23:
            return False
        header = (payload[0] & 0xE0) | original
        if start:
            if self._fu_active:
                return False
            self._fu_buffer.append(header)
            self._fu_active = True
        elif not self._fu_active or header != self._fu_buffer[0]:
            return False
        self._fu_buffer.extend(payload[2:])
        if end:
            if len(self._fu_buffer) < 2:
                return False
            self._frame_nals.append(bytes(self._fu_buffer))
            self._fu_buffer.clear()
            self._fu_active = False
        return True
