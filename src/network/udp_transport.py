"""Transport UDP pour RTP/RTCP et simulateur de dégradations réseau."""

from __future__ import annotations

import heapq
import random
import socket
import threading
import time
from dataclasses import dataclass

from src.config import RTCP_PORT, RTP_PORT


@dataclass(slots=True)
class NetworkImpairment:
    """Simule des conditions réseau dégradées (étape 4 d'évaluation du projet).

    - ``loss_rate`` : probabilité de perte aléatoire uniforme [0.0, 1.0].
    - ``burst_loss_prob`` : probabilité de rester/entrer en rafale (modèle Gilbert simplifié).
    - ``base_delay_ms`` : latence fixe ajoutée (ms).
    - ``jitter_ms`` : gigue aléatoire maximale ajoutée [0, jitter_ms] (ms).
    - ``seed`` : graine aléatoire pour rendre les expériences reproductibles.
    """

    loss_rate: float = 0.0
    burst_loss_prob: float = 0.0
    base_delay_ms: float = 0.0
    jitter_ms: float = 0.0
    seed: int | None = None

    def __post_init__(self) -> None:
        if not (0.0 <= self.loss_rate <= 1.0):
            raise ValueError("loss_rate doit être dans [0.0, 1.0]")
        if not (0.0 <= self.burst_loss_prob <= 1.0):
            raise ValueError("burst_loss_prob doit être dans [0.0, 1.0]")
        if self.base_delay_ms < 0 or self.jitter_ms < 0:
            raise ValueError("Les délais et la gigue doivent être >= 0")


class PacketImpairmentSimulator:
    """Applique pertes et gigue de manière reproductible avant envoi UDP."""

    def __init__(self, config: NetworkImpairment | None = None) -> None:
        self.config = config or NetworkImpairment()
        self._loss_rng = random.Random(self.config.seed)
        seed = self.config.seed
        self._delay_rng = random.Random(None if seed is None else f"delay:{seed}")
        self._in_burst = False
        self.dropped_count = 0
        self.passed_count = 0

    def begin_frame(self, index: int) -> None:
        """Mêmes tirages aux positions communes, même si le nombre de paquets varie."""
        if self.config.seed is not None:
            key = f"{self.config.seed}:{index}"
            self._loss_rng.seed("loss:" + key)
            self._delay_rng.seed("delay:" + key)

    def should_drop(self) -> bool:
        """Détermine si le paquet courant doit être supprimé."""
        if self.config.loss_rate <= 0.0 and self.config.burst_loss_prob <= 0.0:
            self.passed_count += 1
            return False

        if self._in_burst:
            # On reste en rafale avec la probabilité burst_loss_prob
            if self._loss_rng.random() < self.config.burst_loss_prob:
                self.dropped_count += 1
                return True
            self._in_burst = False

        if self._loss_rng.random() < self.config.loss_rate:
            self._in_burst = self.config.burst_loss_prob > 0.0
            self.dropped_count += 1
            return True

        self.passed_count += 1
        return False

    def next_delay_sec(self) -> float:
        """Retourne le délai simulé en secondes (latence fixe + gigue)."""
        delay_ms = self.config.base_delay_ms
        if self.config.jitter_ms > 0.0:
            delay_ms += self._delay_rng.uniform(0.0, self.config.jitter_ms)
        return delay_ms / 1000.0


class RTPTransport:
    """Paire de sockets UDP pour RTP (port pair) et RTCP (port impair)."""

    def __init__(
        self,
        local_ip: str = "0.0.0.0",
        local_rtp_port: int | None = None,
        remote_ip: str | None = None,
        remote_rtp_port: int = RTP_PORT,
        impairment: NetworkImpairment | None = None,
        recv_timeout_sec: float = 0.01,
    ) -> None:
        self.remote_ip = remote_ip
        self.remote_rtp_port = remote_rtp_port
        self.remote_rtcp_port = remote_rtp_port + 1 if remote_rtp_port != RTP_PORT else RTCP_PORT

        self.rtp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtcp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        self.rtp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.rtcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            if local_rtp_port is not None and local_rtp_port > 0:
                local_rtcp_port = local_rtp_port + 1 if local_rtp_port != RTP_PORT else RTCP_PORT
                self.rtp_sock.bind((local_ip, local_rtp_port))
                self.rtcp_sock.bind((local_ip, local_rtcp_port))
            else:
                # Ports éphémères (ex. en test local)
                self.rtp_sock.bind((local_ip, 0))
                self.rtcp_sock.bind((local_ip, 0))
        except Exception:
            self.rtp_sock.close()
            self.rtcp_sock.close()
            raise

        self.rtp_sock.settimeout(recv_timeout_sec)
        self.rtcp_sock.settimeout(recv_timeout_sec)

        self.simulator = PacketImpairmentSimulator(impairment)
        self._use_delay_queue = (
            self.simulator.config.base_delay_ms > 0.0
            or self.simulator.config.jitter_ms > 0.0
        )

        # File d'envoi différé non-bloquante si délai/gigue simulés
        self._delay_heap: list[tuple[float, int, bytes, tuple[str, int]]] = []
        self._seq_counter = 0
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._delay_thread: threading.Thread | None = None

        if self._use_delay_queue:
            self._delay_thread = threading.Thread(target=self._delay_worker, daemon=True)
            self._delay_thread.start()

    @property
    def local_rtp_port(self) -> int:
        return int(self.rtp_sock.getsockname()[1])

    @property
    def local_rtcp_port(self) -> int:
        return int(self.rtcp_sock.getsockname()[1])

    def _delay_worker(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            to_send: list[tuple[bytes, tuple[str, int]]] = []
            with self._lock:
                while self._delay_heap and self._delay_heap[0][0] <= now:
                    _, _, data, addr = heapq.heappop(self._delay_heap)
                    to_send.append((data, addr))
            for data, addr in to_send:
                try:
                    self.rtp_sock.sendto(data, addr)
                except OSError:
                    pass
            time.sleep(0.001)

    def send_rtp(self, data: bytes, addr: tuple[str, int] | None = None) -> bool:
        """Envoie un paquet RTP (avec simulation éventuelle de perte/gigue).

        Retourne False si le paquet a été volontairement supprimé par le simulateur.
        """
        target = addr or (
            (self.remote_ip, self.remote_rtp_port) if self.remote_ip else None
        )
        if target is None:
            raise ValueError("Adresse de destination RTP non spécifiée")

        if self.simulator.should_drop():
            return False

        if self._use_delay_queue:
            send_at = time.monotonic() + self.simulator.next_delay_sec()
            with self._lock:
                self._seq_counter += 1
                heapq.heappush(self._delay_heap, (send_at, self._seq_counter, data, target))
        else:
            self.rtp_sock.sendto(data, target)
        return True

    def recv_rtp(self, bufsize: int = 4096) -> tuple[bytes, tuple[str, int]] | None:
        """Reçoit un paquet RTP ou retourne None en cas de timeout."""
        return self._receive(self.rtp_sock, bufsize)

    @staticmethod
    def _receive(sock: socket.socket, bufsize: int) -> tuple[bytes, tuple[str, int]] | None:
        try:
            return sock.recvfrom(bufsize)
        except (TimeoutError, BlockingIOError):
            return None
        except ConnectionResetError as exc:
            # Windows signale un port UDP distant fermé à la lecture suivante.
            if getattr(exc, "winerror", None) != 10054:
                raise
            return None

    def send_rtcp(self, data: bytes, addr: tuple[str, int] | None = None) -> None:
        """Envoie un paquet RTCP (non soumis aux pertes simulées sauf réseau réel)."""
        target = addr or (
            (self.remote_ip, self.remote_rtcp_port) if self.remote_ip else None
        )
        if target is None:
            raise ValueError("Adresse de destination RTCP non spécifiée")
        self.rtcp_sock.sendto(data, target)

    def recv_rtcp(self, bufsize: int = 2048) -> tuple[bytes, tuple[str, int]] | None:
        """Reçoit un paquet RTCP ou retourne None en cas de timeout."""
        return self._receive(self.rtcp_sock, bufsize)

    def close(self) -> None:
        """Ferme proprement les sockets et le thread d'envoi différé."""
        self._stop_event.set()
        if self._delay_thread is not None and self._delay_thread.is_alive():
            self._delay_thread.join(timeout=0.5)
        self.rtp_sock.close()
        self.rtcp_sock.close()
