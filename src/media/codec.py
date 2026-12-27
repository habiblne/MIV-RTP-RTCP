"""Couche média : encodage et décodage H.264 temps réel via PyAV (libavcodec)."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING

try:
    import av
    from av.video.frame import PictureType

    AV_AVAILABLE = True
except ImportError:  # pragma: no cover - géré proprement si PyAV n'est pas encore installé
    av = None  # type: ignore[assignment]
    PictureType = None  # type: ignore[assignment]
    AV_AVAILABLE = False

if TYPE_CHECKING:
    import numpy as np

from src.config import DEFAULT_BITRATE, DEFAULT_GOP_SIZE, VIDEO_FPS, VIDEO_HEIGHT, VIDEO_WIDTH


def _require_pyav() -> None:
    if not AV_AVAILABLE:
        raise ImportError(
            "PyAV ('av') est requis pour l'encodage/décodage H.264. "
            "Installez-le avec : pip install av"
        )


@dataclass(slots=True)
class H264EncoderConfig:
    """Paramètres de compression H.264 orientés faible latence."""

    width: int = VIDEO_WIDTH
    height: int = VIDEO_HEIGHT
    fps: int = VIDEO_FPS
    bitrate: int = DEFAULT_BITRATE
    gop_size: int = DEFAULT_GOP_SIZE
    preset: str = "ultrafast"
    tune: str = "zerolatency"
    profile: str = "baseline"

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Les dimensions vidéo doivent être strictement positives")
        if self.fps <= 0:
            raise ValueError("Le framerate (fps) doit être strictement positif")
        if self.bitrate <= 0:
            raise ValueError("Le bitrate doit être strictement positif")
        if self.gop_size <= 0:
            raise ValueError("La taille du GOP doit être strictement positive")


class H264Encoder:
    """Encodeur H.264 image par image (sans B-frames, sortie Annex B)."""

    def __init__(self, config: H264EncoderConfig | None = None) -> None:
        _require_pyav()
        self.config = config or H264EncoderConfig()
        self._pts = 0
        self._codec = self._create_context(self.config)

    @staticmethod
    def _create_context(cfg: H264EncoderConfig):
        codec = av.CodecContext.create("libx264", "w")
        codec.width = cfg.width
        codec.height = cfg.height
        codec.pix_fmt = "yuv420p"
        codec.time_base = Fraction(1, cfg.fps)
        codec.framerate = Fraction(cfg.fps, 1)
        codec.bit_rate = cfg.bitrate
        # Contrainte VBV (débit max + buffer) : indispensable pour que libx264 accepte
        # un changement de débit à chaud (x264_encoder_reconfig) sans recréer l'encodeur.
        codec.max_bit_rate = cfg.bitrate
        codec.rc_buffer_size = max(1, cfg.bitrate // 2)
        codec.gop_size = cfg.gop_size
        codec.max_b_frames = 0  # Pas de B-frames : zéro délai de réordonnancement

        # repeat-headers=1 force l'insertion de SPS/PPS avant chaque image IDR,
        # indispensable en streaming UDP si le début de session a été perdu.
        codec.options = {
            "preset": cfg.preset,
            "tune": cfg.tune,
            "profile": cfg.profile,
            "x264-params": "repeat-headers=1",
            # Une image I forcée doit être une vraie IDR (point de resynchronisation
            # du décodeur), pas une simple image I.
            "forced-idr": "1",
        }
        codec.open()
        return codec

    def encode_bgr(self, frame_bgr: np.ndarray, force_keyframe: bool = False) -> bytes:
        """Encode une image BGR (OpenCV) et retourne les octets H.264 (Annex B)."""
        frame = av.VideoFrame.from_ndarray(frame_bgr, format="bgr24")
        frame.pts = self._pts
        self._pts += 1

        if force_keyframe and PictureType is not None:
            frame.pict_type = PictureType.I

        packets = self._codec.encode(frame)
        if not packets:
            return b""
        return b"".join(bytes(pkt) for pkt in packets)

    def update_bitrate(self, new_bitrate: int) -> None:
        """Change le débit cible à chaud (adaptation RTCP), sans recréer l'encodeur.

        Le contexte, les images de référence et le compteur de GOP sont conservés :
        pas de coupure et pas d'IDR parasite. Pour resynchroniser le décodeur après
        une perte, l'appelant doit demander explicitement ``force_keyframe=True``.
        """
        if new_bitrate <= 0:
            raise ValueError("new_bitrate doit être > 0")
        if new_bitrate == self.config.bitrate:
            return
        self.config.bitrate = new_bitrate
        codec = self._codec
        codec.bit_rate = new_bitrate
        codec.max_bit_rate = new_bitrate
        codec.rc_buffer_size = max(1, new_bitrate // 2)

    def close(self) -> None:
        """Libère les ressources de l'encodeur."""
        if getattr(self, "_codec", None) is not None:
            try:
                self._codec.close()
            except Exception:
                pass
            self._codec = None


class H264Decoder:
    """Décodeur H.264 résilient aux pertes pour flux temps réel Annex B."""

    def __init__(self) -> None:
        _require_pyav()
        self._codec = av.CodecContext.create("h264", "r")
        self._codec.open()

    def decode(self, annex_b_data: bytes) -> list[np.ndarray]:
        """Décode un buffer H.264 Annex B en une liste d'images BGR (numpy)."""
        if not annex_b_data or self._codec is None:
            return []

        frames_bgr: list[np.ndarray] = []
        try:
            packet = av.packet.Packet(annex_b_data)
            decoded_frames = self._codec.decode(packet)
            for frame in decoded_frames:
                frames_bgr.append(frame.to_ndarray(format="bgr24"))
        except av.error.FFmpegError:
            # En cas de perte de paquets sur UDP, une image corrompue est ignorée
            # proprement en attendant la prochaine image de référence (IDR).
            return []
        return frames_bgr

    def close(self) -> None:
        """Libère les ressources du décodeur."""
        if getattr(self, "_codec", None) is not None:
            try:
                self._codec.close()
            except Exception:
                pass
            self._codec = None
