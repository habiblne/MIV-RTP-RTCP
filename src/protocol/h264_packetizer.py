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
        self._fu_expected_seq: int | None = None

    def reset(self) -> None:
        """Réinitialise l'état de réassemblage courant."""
        self._frame_nals.clear()
        self._fu_buffer.clear()
        self._fu_active = False
        self._fu_expected_seq = None

    def _abort_fu(self) -> None:
        self._fu_buffer.clear()
        self._fu_active = False
        self._fu_expected_seq = None

    def push_packet(
        self, payload: bytes, marker: bool, sequence_number: int
    ) -> bytes | None:
        """Traite un payload RTP reçu.

        Retourne une image complète au format Annex B lorsque ``marker`` est True
        et qu'au moins une NAL valide a été assemblée, sinon ``None``.
        """
        if not payload:
            if marker:
                return self._flush_frame()
            return None

        pkt_nal_type = payload[0] & 0x1F

        if 1 <= pkt_nal_type <= 23:
            # Single NAL Unit : si un FU-A était resté ouvert (perte de fin), on l'abandonne
            if self._fu_active:
                self._abort_fu()
            self._frame_nals.append(payload)

        elif pkt_nal_type == NAL_TYPE_FU_A:
            if len(payload) < 2:
                self._abort_fu()
                return self._flush_frame() if marker else None

            fu_indicator = payload[0]
            fu_header = payload[1]
            is_start = bool(fu_header & 0x80)
            is_end = bool(fu_header & 0x40)
            orig_type = fu_header & 0x1F
            frag_data = payload[2:]

            if is_start:
                # Début d'une nouvelle NAL fragmentée
                self._fu_buffer.clear()
                reconstructed_nal_header = (fu_indicator & 0xE0) | orig_type
                self._fu_buffer.append(reconstructed_nal_header)
                self._fu_buffer.extend(frag_data)
                self._fu_active = True
                self._fu_expected_seq = (sequence_number + 1) & 0xFFFF
            elif self._fu_active:
                if self._fu_expected_seq is not None and sequence_number != self._fu_expected_seq:
                    # Discontinuité détectée : un fragment intermédiaire a été perdu
                    self._abort_fu()
                else:
                    self._fu_buffer.extend(frag_data)
                    self._fu_expected_seq = (sequence_number + 1) & 0xFFFF
                    if is_end:
                        self._frame_nals.append(bytes(self._fu_buffer))
                        self._abort_fu()
        else:
            # Autres types non utilisés (STAP-A, etc.) ignorés proprement
            pass

        if marker:
            return self._flush_frame()
        return None

    def _flush_frame(self) -> bytes | None:
        if self._fu_active:
            # Image terminée alors qu'un FU-A n'a jamais reçu son bit E
            self._abort_fu()
        if not self._frame_nals:
            return None
        annex_b = b"".join(ANNEX_B_START_CODE_4 + nal for nal in self._frame_nals)
        self._frame_nals.clear()
        return annex_b
