"""Cadencement précis des images (évite la dérive cumulative de ``time.sleep``)."""

from __future__ import annotations

import select
import time
from collections.abc import Callable
from typing import Any

# Marge laissée à l'attente active : time.sleep() dépasse typiquement de 0,5 à 2 ms.
_SPIN_MARGIN_SEC = 0.002


class FramePacer:
    """Cadenceur à échéances absolues.

    L'ancienne boucle faisait ``sleep(intervalle - durée_du_tour)`` : chaque
    dépassement de sleep() s'ajoutait au suivant (dérive), d'où ~26 FPS au lieu de 30.
    Ici l'échéance de l'image N est ``t0 + N * intervalle`` : un retard est rattrapé
    au tour suivant et le débit moyen reste exact.
    """

    def __init__(self, fps: float, max_lag_frames: float = 3.0) -> None:
        if fps <= 0:
            raise ValueError("fps doit être > 0")
        self.interval = 1.0 / fps
        self._max_lag = max_lag_frames * self.interval
        self._next = time.monotonic() + self.interval

    def wait(self, wake_sock: Any = None, on_readable: Callable[[], None] | None = None) -> None:
        """Bloque jusqu'à l'échéance courante puis programme la suivante.

        Si ``wake_sock`` est fourni, l'attente est interrompue dès qu'il devient lisible et
        ``on_readable()`` est appelé aussitôt (ex. lire un RR RTCP à l'instant exact de son
        arrivée, pour une mesure de RTT sans file d'attente), puis l'attente reprend.
        """
        while True:
            remaining = self._next - time.monotonic() - _SPIN_MARGIN_SEC
            if remaining <= 0:
                break
            if wake_sock is None:
                time.sleep(remaining)
                break
            readable, _, _ = select.select([wake_sock], [], [], remaining)
            if readable and on_readable is not None:
                on_readable()
            elif readable:
                break
        while time.monotonic() < self._next:
            pass
        now = time.monotonic()
        if now - self._next > self._max_lag:
            # Retard trop important (ex. gel de l'encodeur) : on resynchronise
            # au lieu de rafaler des images pour rattraper.
            self._next = now
        self._next += self.interval
