"""Implémentation du paquet RTP selon la RFC 3550."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from src.config import RTP_PAYLOAD_TYPE_H264, RTP_VERSION

RTP_HEADER_FORMAT = "!BBHII"
RTP_HEADER_SIZE = struct.calcsize(RTP_HEADER_FORMAT)  # 12 octets


@dataclass(slots=True)
class RTPPacket:
    """Représente un paquet RTP (RFC 3550, section 5.1)."""

    sequence_number: int
    timestamp: int
    ssrc: int
    payload: bytes = b""
    marker: bool = False
    payload_type: int = RTP_PAYLOAD_TYPE_H264
    version: int = RTP_VERSION
    padding: bool = False
    extension: bool = False
    csrc_list: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.version != RTP_VERSION:
            raise ValueError(f"Version RTP invalide : {self.version} (attendu {RTP_VERSION})")
        if not (0 <= self.payload_type <= 0x7F):
            raise ValueError(f"Payload Type hors plage [0, 127] : {self.payload_type}")
        if not (0 <= self.sequence_number <= 0xFFFF):
            raise ValueError(f"Sequence Number hors plage [0, 65535] : {self.sequence_number}")
        if not (0 <= self.timestamp <= 0xFFFFFFFF):
            raise ValueError(f"Timestamp hors plage 32 bits : {self.timestamp}")
        if not (0 <= self.ssrc <= 0xFFFFFFFF):
            raise ValueError(f"SSRC hors plage 32 bits : {self.ssrc}")
        if len(self.csrc_list) > 15:
            raise ValueError(f"Trop de CSRC ({len(self.csrc_list)} > 15)")

    def pack(self) -> bytes:
        """Sérialise le paquet RTP en octets (Big-Endian / Network Byte Order)."""
        cc = len(self.csrc_list)
        first_byte = (
            ((self.version & 0x03) << 6)
            | ((1 if self.padding else 0) << 5)
            | ((1 if self.extension else 0) << 4)
            | (cc & 0x0F)
        )
        second_byte = ((1 if self.marker else 0) << 7) | (self.payload_type & 0x7F)

        header = struct.pack(
            RTP_HEADER_FORMAT,
            first_byte,
            second_byte,
            self.sequence_number,
            self.timestamp,
            self.ssrc,
        )
        if cc > 0:
            csrc_bytes = struct.pack(f"!{cc}I", *self.csrc_list)
            return header + csrc_bytes + self.payload
        return header + self.payload

    @classmethod
    def unpack(cls, data: bytes) -> RTPPacket:
        """Désérialise un datagramme UDP brut en RTPPacket."""
        if len(data) < RTP_HEADER_SIZE:
            raise ValueError(
                f"Paquet RTP trop court : {len(data)} octets (minimum {RTP_HEADER_SIZE})"
            )

        first_byte, second_byte, seq, ts, ssrc = struct.unpack(
            RTP_HEADER_FORMAT, data[:RTP_HEADER_SIZE]
        )

        version = (first_byte >> 6) & 0x03
        if version != RTP_VERSION:
            raise ValueError(f"Version RTP non supportée : {version}")

        padding = bool((first_byte >> 5) & 0x01)
        extension = bool((first_byte >> 4) & 0x01)
        cc = first_byte & 0x0F

        marker = bool((second_byte >> 7) & 0x01)
        payload_type = second_byte & 0x7F

        offset = RTP_HEADER_SIZE
        csrc_end = offset + cc * 4
        if len(data) < csrc_end:
            raise ValueError("Paquet RTP tronqué dans la liste CSRC")

        csrc_list: tuple[int, ...] = ()
        if cc > 0:
            csrc_list = struct.unpack(f"!{cc}I", data[offset:csrc_end])
            offset = csrc_end

        # Gestion éventuelle d'une extension d'en-tête RTP (RFC 3550 section 5.3.1)
        if extension:
            if len(data) < offset + 4:
                raise ValueError("Paquet RTP tronqué dans l'en-tête d'extension")
            _, ext_len_words = struct.unpack("!HH", data[offset : offset + 4])
            offset += 4 + ext_len_words * 4
            if len(data) < offset:
                raise ValueError("Paquet RTP tronqué dans les données d'extension")

        payload = data[offset:]

        # Retrait éventuel du padding en fin de paquet (RFC 3550 section 5.1)
        if padding and payload:
            pad_len = payload[-1]
            if pad_len == 0 or pad_len > len(payload):
                raise ValueError(f"Longueur de padding RTP invalide : {pad_len}")
            payload = payload[:-pad_len]

        return cls(
            sequence_number=seq,
            timestamp=ts,
            ssrc=ssrc,
            payload=payload,
            marker=marker,
            payload_type=payload_type,
            version=version,
            padding=padding,
            extension=extension,
            csrc_list=csrc_list,
        )
