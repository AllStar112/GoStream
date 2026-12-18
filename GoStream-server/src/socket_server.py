"""
GoStream Core Socket Server (TCP Control/Stream + UDP Stream + UDP LAN Discovery)
---------------------------------------------------------------------------------
Mengimplementasikan komunikasi client-server murni menggunakan Python `socket`:
1. UDP Broadcast Discovery Listener (SOCK_DGRAM, default port 50000)
2. Multi-threaded TCP Server (SOCK_STREAM, default port 50001)
3. UDP Datagram Media Streamer (SOCK_DGRAM, default port 50002)
"""

from __future__ import annotations

import math
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from src.media_scanner import MediaLibrary
from src.protocol import (
    CHUNK_REQ_STRUCT,
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_TCP_PORT,
    DEFAULT_UDP_PORT,
    DISCOVERY_REQ_MAGIC,
    DISCOVERY_RESP_MAGIC,
    MSG_BENCHMARK_HASH,
    MSG_ERROR,
    MSG_GET_THUMB,
    MSG_HELLO,
    MSG_LIST_MEDIA,
    MSG_NOW_PLAYING,
    MSG_OK,
    MSG_PING,
    MSG_READ_CHUNK,
    UDP_DATA_HEADER_STRUCT,
    UDP_DATA_MAGIC,
    UDP_MAX_PAYLOAD,
    UDP_NACK_HEADER_STRUCT,
    UDP_NACK_MAGIC,
    UDP_REQ_MAGIC,
    UDP_REQ_STRUCT,
    configure_tcp_socket,
    configure_udp_socket,
    decode_json,
    encode_json,
    get_local_ipv4_addresses,
    now_us,
    recv_tcp_frame,
    send_tcp_frame,
)


@dataclass
class ClientSession:
    session_key: str
    ip: str
    port: int
    client_name: str = "Unknown Client"
    protocol_mode: str = "TCP"
    now_playing: str = "Idle (Browsing)"
    bytes_sent: int = 0
    connected_at: float = field(default_factory=time.time)


class GoStreamSocketServer:
    """Server utama GoStream berbasis TCP & UDP Socket Programming."""

    def __init__(
        self,
        library: MediaLibrary,
        server_name: str = "GoStream-Server",
        bind_ip: str = "0.0.0.0",
        tcp_port: int = DEFAULT_TCP_PORT,
        udp_port: int = DEFAULT_UDP_PORT,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        on_log: Optional[Callable[[str], None]] = None,
        on_clients_changed: Optional[Callable[[List[ClientSession]], None]] = None,
        on_stats_changed: Optional[Callable[[Dict], None]] = None,
    ) -> None:
        self.library = library
        self.server_name = server_name
        self.bind_ip = bind_ip
        self.tcp_port = tcp_port
        self.udp_port = udp_port
        self.discovery_port = discovery_port

        self._on_log = on_log
        self._on_clients_changed = on_clients_changed
        self._on_stats_changed = on_stats_changed

        self._running = threading.Event()
        self._tcp_sock: Optional[socket.socket] = None
        self._udp_sock: Optional[socket.socket] = None
        self._disc_sock: Optional[socket.socket] = None

        self._threads: List[threading.Thread] = []
        self._client_sockets: List[socket.socket] = []
        self._clients_lock = threading.RLock()
        self._clients: Dict[str, ClientSession] = {}

        self._stats_lock = threading.Lock()
        self._tcp_bytes_sent = 0
        self._udp_bytes_sent = 0
        self._udp_packets_sent = 0
        self._tcp_requests = 0
        self._udp_requests = 0

    @property
    def is_running(self) -> bool:
        return self._running.is_set()

    def _log(self, msg: str) -> None:
        timestamp = time.strftime("%H:%M:%S")
        line = f"[{timestamp}] {msg}"
        if self._on_log:
            self._on_log(line)

    def _emit_clients(self) -> None:
        if self._on_clients_changed:
            with self._clients_lock:
                snapshot = [
                    ClientSession(
                        session_key=c.session_key,
                        ip=c.ip,
                        port=c.port,
                        client_name=c.client_name,
                        protocol_mode=c.protocol_mode,
                        now_playing=c.now_playing,
                        bytes_sent=c.bytes_sent,
                        connected_at=c.connected_at,
                    )
                    for c in self._clients.values()
                ]
            self._on_clients_changed(snapshot)

    def _emit_stats(self) -> None:
        if self._on_stats_changed:
            with self._stats_lock:
                data = {
                    "tcp_bytes_sent": self._tcp_bytes_sent,
                    "udp_bytes_sent": self._udp_bytes_sent,
                    "udp_packets_sent": self._udp_packets_sent,
                    "tcp_requests": self._tcp_requests,
                    "udp_requests": self._udp_requests,
                    "active_clients": len(self._clients),
                }
            self._on_stats_changed(data)

    def start(self) -> None:
        if self._running.is_set():
            return
        self._running.set()

        # 1. TCP Server Socket (SOCK_STREAM)
        tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        configure_tcp_socket(tcp_sock)
        tcp_sock.bind((self.bind_ip, self.tcp_port))
        tcp_sock.listen(32)
        tcp_sock.settimeout(1.0)
        self._tcp_sock = tcp_sock

        # 2. UDP Streaming Socket (SOCK_DGRAM)
        udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        configure_udp_socket(udp_sock)
        udp_sock.bind((self.bind_ip, self.udp_port))
        udp_sock.settimeout(1.0)
        self._udp_sock = udp_sock

        # 3. UDP Discovery Socket (SOCK_DGRAM Broadcast Listener)
        disc_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        disc_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            disc_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        disc_bind = "" if self.bind_ip == "0.0.0.0" else self.bind_ip
        try:
            disc_sock.bind((disc_bind, self.discovery_port))
        except OSError:
            disc_sock.bind(("", self.discovery_port))
        disc_sock.settimeout(1.0)
        self._disc_sock = disc_sock

        t_tcp = threading.Thread(target=self._tcp_accept_loop, name="TCP-Accept", daemon=True)
        t_udp = threading.Thread(target=self._udp_stream_loop, name="UDP-Stream", daemon=True)
        t_disc = threading.Thread(target=self._udp_discovery_loop, name="UDP-Discovery", daemon=True)
        self._threads = [t_tcp, t_udp, t_disc]
        for t in self._threads:
            t.start()

        ips_str = ", ".join(get_local_ipv4_addresses()) if self.bind_ip == "0.0.0.0" else self.bind_ip
        self._log(f"SERVER AKTIF -> Name='{self.server_name}' | LAN IP: {ips_str}")
        self._log(
            f"Socket Listening -> TCP:{self.tcp_port} (Control+Stream), "
            f"UDP:{self.udp_port} (Datagram Stream), UDP:{self.discovery_port} (LAN Discovery)"
        )
        self._emit_stats()

    def stop(self) -> None:
        if not self._running.is_set():
            return
        self._running.clear()

        for sock in (self._tcp_sock, self._udp_sock, self._disc_sock):
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass
        self._tcp_sock = None
        self._udp_sock = None
        self._disc_sock = None

        with self._clients_lock:
            for cs in list(self._client_sockets):
                try:
                    cs.close()
                except OSError:
                    pass
            self._client_sockets.clear()
            self._clients.clear()

        for t in self._threads:
            t.join(timeout=2.0)
        self._threads.clear()

        self._log("SERVER DIHENTIKAN. Semua socket telah ditutup.")
        self._emit_clients()
        self._emit_stats()

    def _udp_discovery_loop(self) -> None:
        while self._running.is_set():
            sock = self._disc_sock
            if sock is None:
                break
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break

            if data.startswith(DISCOVERY_REQ_MAGIC):
                advertised_ip = self.bind_ip
                if advertised_ip in ("0.0.0.0", ""):
                    advertised_ip = self._guess_interface_ip_for(addr[0])

                resp_obj = {
                    "magic": DISCOVERY_RESP_MAGIC.decode("ascii"),
                    "server_name": self.server_name,
                    "server_ip": advertised_ip,
                    "tcp_port": self.tcp_port,
                    "udp_port": self.udp_port,
                    "media_count": len(self.library.list_items()),
                }
                try:
                    sock.sendto(encode_json(resp_obj), addr)
                    self._log(f"[UDP Discovery] Broadcast diterima dari {addr[0]}:{addr[1]} -> Reply IP {advertised_ip}")
                except OSError as exc:
                    self._log(f"[UDP Discovery] Gagal membalas ke {addr}: {exc}")

    @staticmethod
    def _guess_interface_ip_for(client_ip: str) -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect((client_ip, 9))
                return probe.getsockname()[0]
        except OSError:
            ips = get_local_ipv4_addresses()
            return ips[0] if ips else "127.0.0.1"

    def _tcp_accept_loop(self) -> None:
        while self._running.is_set():
            sock = self._tcp_sock
            if sock is None:
                break
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            configure_tcp_socket(conn)
            conn.settimeout(60.0)
            t = threading.Thread(
                target=self._handle_tcp_client,
                args=(conn, addr),
                name=f"TCP-Client-{addr[0]}:{addr[1]}",
                daemon=True,
            )
            t.start()

    def _handle_tcp_client(self, conn: socket.socket, addr: Tuple[str, int]) -> None:
        key = f"{addr[0]}:{addr[1]}"
        session = ClientSession(session_key=key, ip=addr[0], port=addr[1])

        with self._clients_lock:
            self._clients[key] = session
            self._client_sockets.append(conn)

        self._log(f"[TCP] Client terhubung dari {key}")
        self._emit_clients()
        self._emit_stats()

        try:
            while self._running.is_set():
                try:
                    msg_type, req_id, payload = recv_tcp_frame(conn)
                except socket.timeout:
                    continue

                with self._stats_lock:
                    self._tcp_requests += 1

                if msg_type == MSG_HELLO:
                    info = decode_json(payload)
                    cname = str(info.get("client_name", "GOStream-Client"))[:48]
                    with self._clients_lock:
                        if key in self._clients:
                            self._clients[key].client_name = cname
                    resp = encode_json(
                        {
                            "server_name": self.server_name,
                            "tcp_port": self.tcp_port,
                            "udp_port": self.udp_port,
                            "media_count": len(self.library.list_items()),
                        }
                    )
                    send_tcp_frame(conn, MSG_OK, req_id, resp)
                    self._log(f"[TCP] Handshake HELLO dari '{cname}' ({key})")
                    self._emit_clients()

                elif msg_type == MSG_LIST_MEDIA:
                    items = self.library.list_metadata()
                    resp = encode_json({"items": items})
                    send_tcp_frame(conn, MSG_OK, req_id, resp)
                    self._add_tcp_bytes(key, len(resp))
                    self._log(f"[TCP] Mengirim katalog ({len(items)} media) ke {key}")

                elif msg_type == MSG_GET_THUMB:
                    req = decode_json(payload)
                    media_id = int(req.get("media_id", 0))
                    item = self.library.get_item(media_id)
                    if item is None:
                        send_tcp_frame(conn, MSG_ERROR, req_id, encode_json({"error": "Media tidak ditemukan"}))
                    else:
                        send_tcp_frame(conn, MSG_OK, req_id, item.thumbnail_bytes)
                        self._add_tcp_bytes(key, len(item.thumbnail_bytes))

                elif msg_type == MSG_READ_CHUNK:
                    media_id, offset, length = CHUNK_REQ_STRUCT.unpack(payload)
                    try:
                        data = self.library.read_chunk(media_id, offset, length)
                        send_tcp_frame(conn, MSG_OK, req_id, data)
                        self._add_tcp_bytes(key, len(data))
                    except Exception as exc:
                        send_tcp_frame(conn, MSG_ERROR, req_id, encode_json({"error": str(exc)}))

                elif msg_type == MSG_PING:
                    req = decode_json(payload)
                    resp = encode_json({"ts": req.get("ts", 0), "server_ts": now_us()})
                    send_tcp_frame(conn, MSG_OK, req_id, resp)

                elif msg_type == MSG_BENCHMARK_HASH:
                    req = decode_json(payload)
                    media_id = int(req.get("media_id", 0))
                    size = int(req.get("size", 1024 * 1024))
                    try:
                        digest, actual_size = self.library.compute_prefix_sha256(media_id, size)
                        resp = encode_json({"sha256": digest, "actual_size": actual_size})
                        send_tcp_frame(conn, MSG_OK, req_id, resp)
                    except Exception as exc:
                        send_tcp_frame(conn, MSG_ERROR, req_id, encode_json({"error": str(exc)}))

                elif msg_type == MSG_NOW_PLAYING:
                    req = decode_json(payload)
                    title = str(req.get("title", "Idle (Browsing)"))
                    proto = str(req.get("protocol", "TCP"))
                    with self._clients_lock:
                        if key in self._clients:
                            self._clients[key].now_playing = title
                            self._clients[key].protocol_mode = proto
                    send_tcp_frame(conn, MSG_OK, req_id, b"")
                    self._log(f"[STREAM] {session.client_name} ({addr[0]}) -> {title} via {proto}")
                    self._emit_clients()

                else:
                    send_tcp_frame(conn, MSG_ERROR, req_id, encode_json({"error": f"Unknown msg_type {msg_type}"}))

        except (ConnectionError, OSError):
            pass
        except Exception as exc:
            self._log(f"[TCP] Error client {key}: {exc}")
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._clients_lock:
                self._clients.pop(key, None)
                if conn in self._client_sockets:
                    self._client_sockets.remove(conn)
            self._log(f"[TCP] Client terputus: {key}")
            self._emit_clients()
            self._emit_stats()

    def _add_tcp_bytes(self, client_key: str, n: int) -> None:
        with self._stats_lock:
            self._tcp_bytes_sent += n
        with self._clients_lock:
            sess = self._clients.get(client_key)
            if sess:
                sess.bytes_sent += n
        self._emit_stats()

    def _udp_stream_loop(self) -> None:
        while self._running.is_set():
            sock = self._udp_sock
            if sock is None:
                break
            try:
                packet, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break

            if len(packet) >= UDP_REQ_STRUCT.size and packet[:4] == UDP_REQ_MAGIC:
                _, req_id, media_id, offset, length = UDP_REQ_STRUCT.unpack_from(packet, 0)
                self._serve_udp_chunk(sock, addr, req_id, media_id, offset, length, missing_seqs=None)

            elif len(packet) >= UDP_NACK_HEADER_STRUCT.size and packet[:4] == UDP_NACK_MAGIC:
                _, req_id, media_id, offset, length, count = UDP_NACK_HEADER_STRUCT.unpack_from(packet, 0)
                seq_offset = UDP_NACK_HEADER_STRUCT.size
                if len(packet) >= seq_offset + count * 2:
                    missing = list(struct.unpack_from(f"!{count}H", packet, seq_offset))
                    self._serve_udp_chunk(sock, addr, req_id, media_id, offset, length, missing_seqs=missing)

    def _serve_udp_chunk(
        self,
        sock: socket.socket,
        addr: Tuple[str, int],
        req_id: int,
        media_id: int,
        offset: int,
        length: int,
        missing_seqs: Optional[List[int]],
    ) -> None:
        try:
            data = self.library.read_chunk(media_id, offset, length)
        except Exception:
            data = b""

        total_pkts = max(1, math.ceil(len(data) / UDP_MAX_PAYLOAD)) if data else 1
        seq_indices = missing_seqs if missing_seqs is not None else range(total_pkts)

        sent_bytes = 0
        sent_pkts = 0
        ts = now_us()

        for seq in seq_indices:
            if seq < 0 or seq >= total_pkts:
                continue
            start = seq * UDP_MAX_PAYLOAD
            part = data[start : start + UDP_MAX_PAYLOAD]
            header = UDP_DATA_HEADER_STRUCT.pack(
                UDP_DATA_MAGIC,
                req_id,
                seq,
                total_pkts,
                len(part),
                ts,
            )
            try:
                sock.sendto(header + part, addr)
                sent_bytes += len(part)
                sent_pkts += 1
            except OSError:
                break

        with self._stats_lock:
            self._udp_requests += 1
            self._udp_bytes_sent += sent_bytes
            self._udp_packets_sent += sent_pkts

        with self._clients_lock:
            for sess in self._clients.values():
                if sess.ip == addr[0]:
                    sess.bytes_sent += sent_bytes
                    break
        self._emit_stats()
