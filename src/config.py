"""Paramètres globaux pour la transmission vidéo RTP/RTCP sur Ethernet."""

# --- Réseau & Ports (RFC 3550) ---
DEFAULT_DEST_IP = "127.0.0.1"
RTP_PORT = 5004          # Port pair pour le flux média RTP
RTCP_PORT = 5005         # Port impair (RTP + 1) pour les rapports RTCP

# MTU Ethernet = 1500 octets.
# 1500 - 20 (IPv4) - 8 (UDP) - 12 (RTP) = 1460 octets max théoriques.
# On fixe 1400 octets par sécurité (marge pour d'éventuelles options IP/VLAN).
MAX_RTP_PAYLOAD_SIZE = 1400

# --- Paramètres RTP / H.264 (RFC 3550 & RFC 6184) ---
RTP_VERSION = 2
RTP_PAYLOAD_TYPE_H264 = 96       # Payload Type dynamique standard pour H.264
RTP_CLOCK_RATE = 90_000          # Horloge vidéo standard à 90 kHz

# --- Paramètres RTCP ---
RTCP_INTERVAL_SEC = 1.0          # Intervalle d'envoi des rapports SR / RR

# --- Paramètres vidéo & compression par défaut ---
VIDEO_WIDTH = 640
VIDEO_HEIGHT = 480
VIDEO_FPS = 30
DEFAULT_BITRATE = 800_000        # 800 kbps
DEFAULT_GOP_SIZE = 30            # 1 image I (IDR) toutes les 30 images (1 s à 30 FPS)
