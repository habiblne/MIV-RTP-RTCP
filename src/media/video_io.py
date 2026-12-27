"""Capture vidéo (webcam, fichier ou mire synthétique) et affichage OpenCV."""

from __future__ import annotations

import time
from typing import Union

import cv2
import numpy as np

from src.config import VIDEO_FPS, VIDEO_HEIGHT, VIDEO_WIDTH


class VideoSource:
    """Source vidéo unifiée : webcam (int), fichier vidéo (str) ou mire ('synthetic')."""

    def __init__(
        self,
        source: Union[int, str] = 0,
        width: int = VIDEO_WIDTH,
        height: int = VIDEO_HEIGHT,
        fps: int = VIDEO_FPS,
        loop: bool = True,
    ) -> None:
        self.source = source
        self.width = width
        self.height = height
        self.fps = fps
        self.loop = loop
        self._is_synthetic = source == "synthetic"
        self._frame_idx = 0
        self._cap: cv2.VideoCapture | None = None

        if not self._is_synthetic:
            self._cap = cv2.VideoCapture(source)
            if not self._cap.isOpened():
                raise RuntimeError(f"Impossible d'ouvrir la source vidéo : {source!r}")
            if isinstance(source, int):
                self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                self._cap.set(cv2.CAP_PROP_FPS, fps)

    def read(self) -> np.ndarray | None:
        """Retourne une image BGR redimensionnée à (width, height), ou None en fin de flux."""
        if self._is_synthetic:
            return self._generate_synthetic_frame()

        assert self._cap is not None
        ok, frame = self._cap.read()
        if not ok and self.loop and isinstance(self.source, str):
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self._cap.read()

        if not ok or frame is None:
            return None

        if frame.shape[1] != self.width or frame.shape[0] != self.height:
            frame = cv2.resize(frame, (self.width, self.height), interpolation=cv2.INTER_LINEAR)
        return frame

    def _generate_synthetic_frame(self) -> np.ndarray:
        """Génère une mire animée déterministe (utile sans webcam pour les tests)."""
        frame = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        # Fond dégradé subtil
        frame[:, :, 0] = 35
        frame[:, :, 1] = 25

        # Barre mobile pour rendre la fluidité et la perte de paquets visibles
        x = (self._frame_idx * 8) % max(1, self.width - 80)
        y = int(self.height * 0.5 + (self.height * 0.25) * np.sin(self._frame_idx * 0.1))
        cv2.rectangle(frame, (x, y - 30), (x + 80, y + 30), (0, 200, 255), -1)

        cv2.putText(
            frame,
            f"TEST H.264/RTP  FRAME #{self._frame_idx}",
            (20, 45),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2,
        )
        cv2.putText(
            frame,
            f"t={time.strftime('%H:%M:%S')}  {self.width}x{self.height}@{self.fps}",
            (20, self.height - 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (180, 255, 180),
            1,
        )
        self._frame_idx += 1
        return frame

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


class VideoDisplay:
    """Fenêtre d'affichage OpenCV avec incrustation de télémétrie temps réel."""

    def __init__(self, window_name: str = "Recepteur RTP/H.264") -> None:
        self.window_name = window_name
        self._shown = False

    def show(self, frame_bgr: np.ndarray, overlay_lines: list[str] | None = None) -> bool:
        """Affiche l'image et retourne False si l'utilisateur appuie sur 'q' ou ESC."""
        img = frame_bgr
        if overlay_lines:
            img = frame_bgr.copy()
            box_h = 16 + 22 * len(overlay_lines)
            cv2.rectangle(img, (8, 8), (380, 8 + box_h), (0, 0, 0), -1)
            for idx, line in enumerate(overlay_lines):
                cv2.putText(
                    img,
                    line,
                    (16, 30 + idx * 22),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (0, 255, 120),
                    1,
                    cv2.LINE_AA,
                )

        cv2.imshow(self.window_name, img)
        self._shown = True
        key = cv2.waitKey(1) & 0xFF
        return key not in (ord("q"), 27)

    def close(self) -> None:
        if self._shown:
            cv2.destroyWindow(self.window_name)
            self._shown = False
