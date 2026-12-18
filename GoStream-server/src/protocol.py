"""
GOStream Custom Binary Socket Protocol (TCP & UDP)
--------------------------------------------------
Protokol komunikasi jaringan murni berbasis Socket API (SOCK_STREAM & SOCK_DGRAM)
tanpa REST API / HTTP framework, dirancang untuk jaringan Local Area Network (LAN).

Arsitektur Port Default:
- UDP 50000 : Server Auto-Discovery (UDP Broadcast LAN)
- TCP 50001 : Control Channel, Catalog, Thumbnails & Reliable Media Streaming
- UDP 50002 : Datagram Media Streaming (Sequence Number, Latency & Packet Loss Stats)
"""

from __future__ import annotations

import json
import socket
import struct
import time
from typing import Any, Dict, List, Tuple

# Default network ports
DEFAULT_DISCOVERY_PORT = 50000
DEFAULT_TCP_PORT = 50001
DEFAULT_UDP_PORT = 50002

# Protocol Magic Bytes (4 bytes)
TCP_MAGIC = b"GSTR"
UDP_REQ_MAGIC = b"GSRQ"
UDP_DATA_MAGIC = b"GSDT"
UDP_NACK_MAGIC = b"GSNK"
DISCOVERY_REQ_MAGIC = b"GOSTREAM_DISCOVER_V1"
DISCOVERY_RESP_MAGIC = b"GOSTREAM_SERVER_V1"

# TCP Framing Header: Magic(4s) | MsgType(B) | ReqID(I) | PayloadLen(I) = 13 bytes
TCP_HEADER_STRUCT = struct.Struct("!4sBII")
TCP_HEADER_SIZE = TCP_HEADER_STRUCT.size

# TCP Binary Chunk Request Payload: MediaID(I) | Offset(Q) | Length(I) = 16 bytes
CHUNK_REQ_STRUCT = struct.Struct("!IQI")

# UDP Chunk Request Packet: Magic(4s) | ReqID(I) | MediaID(I) | Offset(Q) | Length(I) = 24 bytes
UDP_REQ_STRUCT = struct.Struct("!4sIIQI")

# UDP Data Packet Header:
# Magic(4s) | ReqID(I) | Seq(H) | TotalPkts(H) | DataLen(H) | SendTsUs(Q) = 22 bytes
UDP_DATA_HEADER_STRUCT = struct.Struct("!4sIHHHQ")
UDP_DATA_HEADER_SIZE = UDP_DATA_HEADER_STRUCT.size

# UDP NACK Request: Magic(4s) | ReqID(I) | MediaID(I) | Offset(Q) | Length(I) | Count(H) + Count*H
UDP_NACK_HEADER_STRUCT = struct.Struct("!4sIIQIH")

# Safe UDP payload size below Ethernet MTU (1500 - 20 IP - 8 UDP - 22 Header = 1450)
UDP_MAX_PAYLOAD = 1350

# TCP Message Types
MSG_HELLO = 0x01
MSG_LIST_MEDIA = 0x02
MSG_GET_THUMB = 0x03
MSG_READ_CHUNK = 0x04
MSG_PING = 0x05
MSG_BENCHMARK_HASH = 0x06
MSG_NOW_PLAYING = 0x07

MSG_OK = 0x10
MSG_ERROR = 0x11

# Socket Buffer Sizes (4 MB for smooth LAN throughput)
SOCKET_BUF_SIZE = 4 * 1024 * 1024


class ProtocolError(Exception):
    """Raised when incoming socket data violates GOStream framing rules."""


def configure_tcp_socket(sock: socket.socket) -> None:
    """Apply low-latency and large-buffer tuning to a TCP socket."""
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, SOCKET_BUF_SIZE)
        except OSError:
            pass


def configure_udp_socket(sock: socket.socket) -> None:
    """Apply large receive/send buffers to reduce OS-level UDP drops on Windows."""
    for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, SOCKET_BUF_SIZE)
        except OSError:
            pass


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """
    Membaca tepat `n` byte dari TCP byte-stream.
    Menangani fragmentasi paket TCP secara aman tanpa kehilangan data.
    """
    if n == 0:
        return b""
    buf = bytearray(n)
    view = memoryview(buf)
    received = 0
    while received < n:
        chunk_len = sock.recv_into(view[received:], n - received)
        if chunk_len == 0:
            raise ConnectionError("Koneksi TCP ditutup oleh peer.")
        received += chunk_len
    return bytes(buf)


def send_tcp_frame(sock: socket.socket, msg_type: int, req_id: int, payload: bytes = b"") -> None:
    """Mengirim satu frame protokol GSTR lengkap melalui TCP socket."""
    header = TCP_HEADER_STRUCT.pack(TCP_MAGIC, msg_type, req_id, len(payload))
    if payload:
        sock.sendall(header + payload)
    else:
        sock.sendall(header)


def recv_tcp_frame(sock: socket.socket) -> Tuple[int, int, bytes]:
    """Menerima satu frame protokol GSTR lengkap dari TCP socket."""
    raw_header = recv_exact(sock, TCP_HEADER_SIZE)
    magic, msg_type, req_id, payload_len = TCP_HEADER_STRUCT.unpack(raw_header)
    if magic != TCP_MAGIC:
        raise ProtocolError(f"Header magic tidak valid: {magic!r}")
    if payload_len > 32 * 1024 * 1024:  # Sanity limit 32 MB per frame
        raise ProtocolError(f"Ukuran payload terlalu besar: {payload_len}")
    payload = recv_exact(sock, payload_len) if payload_len > 0 else b""
    return msg_type, req_id, payload


def encode_json(data: Dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def decode_json(payload: bytes) -> Dict[str, Any]:
    if not payload:
        return {}
    return json.loads(payload.decode("utf-8"))


def now_us() -> int:
    """Timestamp monotonic dalam mikrodetik untuk pengukuran latensi."""
    return time.perf_counter_ns() // 1000


def get_local_ipv4_addresses() -> List[str]:
    """
    Mendeteksi semua alamat IPv4 lokal yang tersedia pada komputer (Ethernet, Wi-Fi, dll.)
    agar mudah dipilih saat menjalankan server di jaringan LAN.
    """
    ips: List[str] = []

    for target in (("192.168.1.1", 80), ("10.255.255.255", 1), ("8.8.8.8", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(target)
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
        except OSError:
            pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    if not ips:
        ips.append("127.0.0.1")
    return ips


def format_size(num_bytes: int) -> str:
    """Format ukuran file menjadi string yang mudah dibaca (KB, MB, GB)."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.1f} TB"


def format_duration(seconds: float) -> str:
    """Format durasi detik menjadi MM:SS atau HH:MM:SS."""
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"
