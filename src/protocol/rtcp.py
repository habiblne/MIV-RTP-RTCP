"""Implémentation des paquets RTCP (SR / RR) et métriques RFC 3550."""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass

from src.config import RTP_CLOCK_RATE, RTP_VERSION

RTCP_PT_SR = 200
RTCP_PT_RR = 201

RTCP_SR_FORMAT = "!BBHIIIIII"   # 28 octets (length = 6 mots de 32 bits - 1)
RTCP_RR_FORMAT = "!BBHIIIIIII"  # 32 octets (1 report block, length = 7)

NTP_EPOCH_OFFSET = 2_208_988_800  # Secondes entre 1900-01-01 et 1970-01-01


def unix_to_ntp(ts_sec: float | None = None) -> tuple[int, int]:
    """Convertit un timestamp Unix (secondes) en paire NTP (MSW, LSW) 32+32 bits."""
    if ts_sec is None:
        ts_sec = time.time()
    ntp_sec = ts_sec + NTP_EPOCH_OFFSET
    msw = int(ntp_sec) & 0xFFFFFFFF
    lsw = int((ntp_sec - int(ntp_sec)) * (1 << 32)) & 0xFFFFFFFF
    return msw, lsw


def ntp_to_unix(msw: int, lsw: int) -> float:
    """Convertit une paire NTP (MSW, LSW) en timestamp Unix (secondes)."""
    return (msw - NTP_EPOCH_OFFSET) + lsw / float(1 << 32)


def ntp_compact_32(msw: int, lsw: int) -> int:
    """Extrait les 32 bits centraux d'un timestamp NTP (utilisés pour LSR/DLSR)."""
    return ((msw & 0xFFFF) << 16) | ((lsw >> 16) & 0xFFFF)


def compute_rtt_ms(lsr: int, dlsr: int, now_unix: float | None = None) -> float:
    """Calcule le RTT en millisecondes côté émetteur à la réception d'un RR (RFC 3550 §6.4.1)."""
    msw, lsw = unix_to_ntp(now_unix)
    now_compact = ntp_compact_32(msw, lsw)
    rtt_compact = (now_compact - lsr - dlsr) & 0xFFFFFFFF
    # Gestion d'un éventuel wrap ou léger écart d'horloge
    if rtt_compact & 0x80000000:
        return 0.0
    return (rtt_compact / 65536.0) * 1000.0


def rtt_from_monotonic(sr_sent_mono: float, rr_recv_mono: float, dlsr: int) -> float:
    """RTT (ms) sans aucune horloge murale : RTT = (arrivée RR - envoi SR) - DLSR.

    - ``sr_sent_mono`` / ``rr_recv_mono`` : lectures de ``time.monotonic()`` de l'**émetteur**.
    - ``dlsr`` : durée (1/65536 s) mesurée par le **récepteur** entre la réception du SR et
      l'envoi du RR ; c'est une durée, donc indépendante de l'horloge de l'autre machine.
    Insensible aux sauts d'horloge (NTP) et au décalage entre les deux machines.
    """
    rtt = (rr_recv_mono - sr_sent_mono) - dlsr / 65536.0
    return max(0.0, rtt) * 1000.0


@dataclass(slots=True)
class RTCPSenderReport:
    """RTCP Sender Report (PT=200, RC=0) — 28 octets."""

    ssrc: int
    ntp_msw: int
    ntp_lsw: int
    rtp_timestamp: int
    packet_count: int
    octet_count: int

    def pack(self) -> bytes:
        """Sérialise le Sender Report en 28 octets."""
        first_byte = (RTP_VERSION << 6) | 0  # V=2, P=0, RC=0
        length = 6  # (28 / 4) - 1
        return struct.pack(
            RTCP_SR_FORMAT,
            first_byte,
            RTCP_PT_SR,
            length,
            self.ssrc & 0xFFFFFFFF,
            self.ntp_msw & 0xFFFFFFFF,
            self.ntp_lsw & 0xFFFFFFFF,
            self.rtp_timestamp & 0xFFFFFFFF,
            self.packet_count & 0xFFFFFFFF,
            self.octet_count & 0xFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> RTCPSenderReport:
        """Désérialise 28 octets en RTCPSenderReport."""
        expected_size = struct.calcsize(RTCP_SR_FORMAT)
        if len(data) < expected_size:
            raise ValueError(f"RTCP SR trop court : {len(data)} octets")

        first_byte, pt, _, ssrc, msw, lsw, rtp_ts, pkt_cnt, oct_cnt = struct.unpack(
            RTCP_SR_FORMAT, data[:expected_size]
        )
        version = (first_byte >> 6) & 0x03
        if version != RTP_VERSION or pt != RTCP_PT_SR:
            raise ValueError(f"En-tête RTCP SR invalide (V={version}, PT={pt})")

        return cls(
            ssrc=ssrc,
            ntp_msw=msw,
            ntp_lsw=lsw,
            rtp_timestamp=rtp_ts,
            packet_count=pkt_cnt,
            octet_count=oct_cnt,
        )


@dataclass(slots=True)
class RTCPReceiverReport:
    """RTCP Receiver Report (PT=201, RC=1) — 32 octets."""

    ssrc: int               # SSRC du récepteur (Machine B)
    source_ssrc: int        # SSRC de l'émetteur évalué (Machine A)
    fraction_lost: int      # 0..255 (taux de perte * 256)
    cumulative_lost: int    # Entier signé 24 bits [-8388608, 8388607]
    ext_highest_seq: int    # 32 bits : (cycles << 16) | max_seq
    jitter: int             # Gigue inter-arrivée en unités de timestamp RTP
    lsr: int                # Last SR (32 bits centraux du NTP du dernier SR reçu)
    dlsr: int               # Delay since last SR (en unités de 1/65536 s)

    def pack(self) -> bytes:
        """Sérialise le Receiver Report en 32 octets."""
        first_byte = (RTP_VERSION << 6) | 1  # V=2, P=0, RC=1
        length = 7  # (32 / 4) - 1
        frac = max(0, min(255, self.fraction_lost))
        cum_clamped = max(-0x800000, min(0x7FFFFF, self.cumulative_lost))
        frac_and_cum = ((frac & 0xFF) << 24) | (cum_clamped & 0xFFFFFF)

        return struct.pack(
            RTCP_RR_FORMAT,
            first_byte,
            RTCP_PT_RR,
            length,
            self.ssrc & 0xFFFFFFFF,
            self.source_ssrc & 0xFFFFFFFF,
            frac_and_cum,
            self.ext_highest_seq & 0xFFFFFFFF,
            self.jitter & 0xFFFFFFFF,
            self.lsr & 0xFFFFFFFF,
            self.dlsr & 0xFFFFFFFF,
        )

    @classmethod
    def unpack(cls, data: bytes) -> RTCPReceiverReport:
        """Désérialise 32 octets en RTCPReceiverReport."""
        expected_size = struct.calcsize(RTCP_RR_FORMAT)
        if len(data) < expected_size:
            raise ValueError(f"RTCP RR trop court : {len(data)} octets")

        (
            first_byte,
            pt,
            _,
            ssrc,
            source_ssrc,
            frac_and_cum,
            ext_seq,
            jitter,
            lsr,
            dlsr,
        ) = struct.unpack(RTCP_RR_FORMAT, data[:expected_size])

        version = (first_byte >> 6) & 0x03
        if version != RTP_VERSION or pt != RTCP_PT_RR:
            raise ValueError(f"En-tête RTCP RR invalide (V={version}, PT={pt})")

        fraction_lost = (frac_and_cum >> 24) & 0xFF
        raw_cum = frac_and_cum & 0xFFFFFF
        # Extension de signe sur 24 bits
        cumulative_lost = raw_cum - 0x1000000 if (raw_cum & 0x800000) else raw_cum

        return cls(
            ssrc=ssrc,
            source_ssrc=source_ssrc,
            fraction_lost=fraction_lost,
            cumulative_lost=cumulative_lost,
            ext_highest_seq=ext_seq,
            jitter=jitter,
            lsr=lsr,
            dlsr=dlsr,
        )


class RTCPSessionStats:
    """Calcule les statistiques de réception RTP selon la RFC 3550 (pertes, gigue, LSR/DLSR)."""

    def __init__(self, clock_rate: int = RTP_CLOCK_RATE) -> None:
        self.clock_rate = clock_rate
        self.initialized = False
        self.base_seq = 0
        self.max_seq = 0
        self.cycles = 0
        self.received = 0
        self.expected_prior = 0
        self.received_prior = 0

        # Calcul de la gigue (RFC 3550 §6.4.1 & Annexe A.8)
        self.jitter: float = 0.0
        self._last_transit: int | None = None

        # Suivi du dernier Sender Report reçu
        self.last_sr_lsr: int = 0
        self.last_sr_recv_time: float | None = None
        # Correspondance horloge RTP <-> horloge murale de l'émetteur (dernier SR)
        self._sr_unix: float | None = None
        self._sr_rtp_ts: int = 0

    def update_rtp(self, sequence_number: int, rtp_timestamp: int, arrival_sec: float | None = None) -> None:
        """Met à jour les compteurs de séquence et la gigue pour chaque paquet RTP reçu."""
        if arrival_sec is None:
            arrival_sec = time.monotonic()

        if not self.initialized:
            self.base_seq = sequence_number
            self.max_seq = sequence_number
            self.initialized = True
        else:
            udelta = (sequence_number - self.max_seq) & 0xFFFF
            if udelta < 3000:
                if sequence_number < self.max_seq:
                    self.cycles += 1
                self.max_seq = sequence_number
            # Si udelta >= 62536, c'est un paquet en retard (réordonnancement)

        self.received += 1

        # Gigue inter-arrivée en unités d'horloge RTP (90 kHz)
        arrival_rtp_units = int(arrival_sec * self.clock_rate)
        transit = arrival_rtp_units - rtp_timestamp
        if self._last_transit is not None:
            # Différence signée sur 32 bits, y compris au bouclage RTP.
            delta = (transit - self._last_transit) & 0xFFFFFFFF
            d = min(delta, (1 << 32) - delta)
            self.jitter += (d - self.jitter) / 16.0
        self._last_transit = transit

    def record_sr(self, sr: RTCPSenderReport, recv_time: float | None = None) -> None:
        """Enregistre la réception d'un Sender Report pour calculer LSR et DLSR."""
        if recv_time is None:
            recv_time = time.monotonic()
        self.last_sr_lsr = ntp_compact_32(sr.ntp_msw, sr.ntp_lsw)
        self.last_sr_recv_time = recv_time
        self._sr_unix = ntp_to_unix(sr.ntp_msw, sr.ntp_lsw)
        self._sr_rtp_ts = sr.rtp_timestamp

    def capture_unix(self, rtp_timestamp: int) -> float | None:
        """Instant de capture (horloge murale émetteur) d'une image, d'après le dernier SR.

        RFC 3550 §6.4.1 : le SR associe un instant NTP à un timestamp RTP, ce qui permet
        de dater chaque paquet. Retourne None tant qu'aucun SR n'a été reçu.
        """
        if self._sr_unix is None:
            return None
        delta = (rtp_timestamp - self._sr_rtp_ts) & 0xFFFFFFFF
        if delta >= 0x80000000:  # timestamp antérieur au SR
            delta -= 0x100000000
        return self._sr_unix + delta / self.clock_rate

    def build_receiver_report(
        self, receiver_ssrc: int, sender_ssrc: int, now_sec: float | None = None
    ) -> RTCPReceiverReport:
        """Construit un RTCPReceiverReport à partir des statistiques accumulées."""
        if now_sec is None:
            now_sec = time.monotonic()

        ext_max = (self.cycles << 16) | self.max_seq
        expected = (ext_max - self.base_seq + 1) if self.initialized else 0
        cumulative_lost = expected - self.received

        expected_interval = expected - self.expected_prior
        self.expected_prior = expected
        received_interval = self.received - self.received_prior
        self.received_prior = self.received
        lost_interval = expected_interval - received_interval

        if expected_interval <= 0 or lost_interval <= 0:
            fraction_lost = 0
        else:
            fraction_lost = min(255, int((lost_interval << 8) / expected_interval))

        if self.last_sr_recv_time is not None:
            dlsr = int((now_sec - self.last_sr_recv_time) * 65536.0) & 0xFFFFFFFF
        else:
            dlsr = 0

        return RTCPReceiverReport(
            ssrc=receiver_ssrc,
            source_ssrc=sender_ssrc,
            fraction_lost=fraction_lost,
            cumulative_lost=cumulative_lost,
            ext_highest_seq=ext_max,
            jitter=int(self.jitter),
            lsr=self.last_sr_lsr,
            dlsr=dlsr,
        )
