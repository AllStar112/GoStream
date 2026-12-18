"""
GOStream Socket Client (TCP Control + TCP/UDP Streaming + UDP LAN Discovery + Benchmark)
----------------------------------------------------------------------------------------
Mengimplementasikan sisi Client berbasis socket murni:
1. UDP Broadcast Scanner untuk auto-discovery GoStream-server di jaringan LAN.
2. TCP Control Client (HELLO, LIST_MEDIA, GET_THUMB, PING, NOW_PLAYING, BENCHMARK_HASH).
3. StreamTransport (TCP Reliable Stream atau UDP Datagram Stream dengan NACK opsional).
4. RemoteMediaFile (file-like object seekable dengan LRU block cache & read-ahead prefetch)
   agar video/audio bisa langsung diputar dan di-seek tanpa download penuh.
5. TCP vs UDP LAN Benchmark engine (waktu, throughput, packet loss, SHA-256 integritas).
"""

from __future__ import annotations

import collections
import hashlib
import io
import math
import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Callable, Deque, Dict, List, Optional, Tuple

from src.protocol import (
    CHUNK_REQ_STRUCT,
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_TCP_PORT,
    DEFAULT_UDP_PORT,
    DISCOVERY_REQ_MAGIC,
    DISCOVERY_RESP_MAGIC,
    MSG_BENCHMARK_HASH,
    MSG_GET_THUMB,
    MSG_HELLO,
    MSG_LIST_MEDIA,
    MSG_NOW_PLAYING,
    MSG_OK,
    MSG_PING,
    MSG_READ_CHUNK,
    UDP_DATA_HEADER_SIZE,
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
class DiscoveredServer:
    server_name: str
    server_ip: str
    tcp_port: int
    udp_port: int
    media_count: int


@dataclass
class BenchmarkResult:
    protocol: str
    bytes_expected: int
    bytes_received: int
    elapsed_sec: float
    throughput_mbps: float
    packets_expected: int
    packets_received: int
    packets_lost: int
    out_of_order: int
    retransmits: int
    integrity_ok: bool
    server_sha256: str
    client_sha256: str


class NetworkTelemetry:
    """Thread-safe penghitung statistik jaringan real-time untuk ditampilkan di UI."""

    def __init__(self, protocol_mode: str = "TCP") -> None:
        self._lock = threading.Lock()
        self.protocol_mode = protocol_mode
        self.total_bytes = 0
        self.packets_received = 0
        self.packets_lost = 0
        self.out_of_order = 0
        self.retransmits = 0
        self.rtt_ms = 0.0
        self.cache_hits = 0
        self.cache_misses = 0
        self._window: Deque[Tuple[float, int]] = collections.deque()

    def record_chunk(
        self,
        num_bytes: int,
        rtt_ms: float,
        pkts_rx: int = 1,
        pkts_lost: int = 0,
        ooo: int = 0,
        retransmits: int = 0,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            self.total_bytes += num_bytes
            self.packets_received += pkts_rx
            self.packets_lost += pkts_lost
            self.out_of_order += ooo
            self.retransmits += retransmits
            self.rtt_ms = rtt_ms if self.rtt_ms == 0.0 else (0.7 * self.rtt_ms + 0.3 * rtt_ms)
            self._window.append((now, num_bytes))
            cutoff = now - 2.0
            while self._window and self._window[0][0] < cutoff:
                self._window.popleft()

    def record_cache(self, hit: bool) -> None:
        with self._lock:
            if hit:
                self.cache_hits += 1
            else:
                self.cache_misses += 1

    def snapshot(self) -> Dict:
        now = time.monotonic()
        with self._lock:
            cutoff = now - 2.0
            while self._window and self._window[0][0] < cutoff:
                self._window.popleft()
            win_bytes = sum(b for _, b in self._window)
            span = max(0.25, (now - self._window[0][0]) if len(self._window) >= 2 else 1.0)
            mbps = (win_bytes * 8.0) / (span * 1_000_000.0) if win_bytes > 0 else 0.0
            total_pkts = self.packets_received + self.packets_lost
            loss_pct = (self.packets_lost / total_pkts * 100.0) if total_pkts > 0 else 0.0
            total_lookups = self.cache_hits + self.cache_misses
            hit_pct = (self.cache_hits / total_lookups * 100.0) if total_lookups > 0 else 0.0
            return {
                "protocol": self.protocol_mode,
                "total_bytes": self.total_bytes,
                "throughput_mbps": mbps,
                "rtt_ms": self.rtt_ms,
                "packets_received": self.packets_received,
                "packets_lost": self.packets_lost,
                "loss_pct": loss_pct,
                "out_of_order": self.out_of_order,
                "retransmits": self.retransmits,
                "cache_hit_pct": hit_pct,
            }


def discover_lan_servers(
    discovery_port: int = DEFAULT_DISCOVERY_PORT,
    timeout: float = 1.5,
) -> List[DiscoveredServer]:
    """
    Mencari GoStream Server di jaringan LAN menggunakan UDP Broadcast (SOCK_DGRAM).
    """
    found: Dict[Tuple[str, int], DiscoveredServer] = {}
    sockets: List[socket.socket] = []

    def _make_bcast_sock(bind_ip: str) -> Optional[socket.socket]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((bind_ip, 0))
            s.setblocking(False)
            return s
        except OSError:
            return None

    targets_by_sock: List[Tuple[socket.socket, List[str]]] = []
    s_all = _make_bcast_sock("")
    if s_all:
        targets_by_sock.append((s_all, ["255.255.255.255", "127.0.0.1"]))
        sockets.append(s_all)

    for local_ip in get_local_ipv4_addresses():
        s_if = _make_bcast_sock(local_ip)
        if s_if:
            parts = local_ip.split(".")
            bcast_targets = ["255.255.255.255"]
            if len(parts) == 4:
                bcast_targets.append(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
            targets_by_sock.append((s_if, bcast_targets))
            sockets.append(s_if)

    for _ in range(2):
        for s, bcast_list in targets_by_sock:
            for ip in bcast_list:
                try:
                    s.sendto(DISCOVERY_REQ_MAGIC, (ip, discovery_port))
                except OSError:
                    pass
        time.sleep(0.08)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        any_rx = False
        for s in sockets:
            try:
                data, addr = s.recvfrom(2048)
                any_rx = True
                obj = decode_json(data)
                if obj.get("magic") == DISCOVERY_RESP_MAGIC.decode("ascii"):
                    srv_ip = str(obj.get("server_ip") or addr[0])
                    tcp_port = int(obj.get("tcp_port", DEFAULT_TCP_PORT))
                    key = (srv_ip, tcp_port)
                    found[key] = DiscoveredServer(
                        server_name=str(obj.get("server_name", "GoStream-Server")),
                        server_ip=srv_ip,
                        tcp_port=tcp_port,
                        udp_port=int(obj.get("udp_port", DEFAULT_UDP_PORT)),
                        media_count=int(obj.get("media_count", 0)),
                    )
            except (BlockingIOError, OSError, ValueError):
                pass
        if not any_rx:
            time.sleep(0.03)

    for s in sockets:
        try:
            s.close()
        except OSError:
            pass

    return list(found.values())


class StreamTransport:
    """Transport data media khusus satu sesi pemutaran (TCP atau UDP)."""

    def __init__(
        self,
        server_ip: str,
        tcp_port: int,
        udp_port: int,
        protocol_mode: str = "TCP",
        udp_reliable: bool = True,
        telemetry: Optional[NetworkTelemetry] = None,
    ) -> None:
        self.server_ip = server_ip
        self.tcp_port = tcp_port
        self.udp_port = udp_port
        self.protocol_mode = protocol_mode.upper()
        self.udp_reliable = udp_reliable
        self.telemetry = telemetry or NetworkTelemetry(self.protocol_mode)

        self._lock = threading.Lock()
        self._closed = False
        self._req_seq = 1
        self._tcp_sock: Optional[socket.socket] = None
        self._udp_sock: Optional[socket.socket] = None

        if self.protocol_mode == "TCP":
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(8.0)
            configure_tcp_socket(s)
            s.connect((self.server_ip, self.tcp_port))
            self._tcp_sock = s
        else:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            configure_udp_socket(s)
            s.bind(("", 0))
            s.settimeout(0.35)
            self._udp_sock = s

    def read_chunk(self, media_id: int, offset: int, length: int) -> bytes:
        if self._closed or length <= 0:
            return b""
        with self._lock:
            if self._closed:
                return b""
            req_id = self._req_seq
            self._req_seq = (self._req_seq + 1) & 0xFFFFFFFF
            if self.protocol_mode == "TCP":
                return self._read_chunk_tcp(req_id, media_id, offset, length)
            return self._read_chunk_udp(req_id, media_id, offset, length)

    def _read_chunk_tcp(self, req_id: int, media_id: int, offset: int, length: int) -> bytes:
        sock = self._tcp_sock
        if sock is None:
            raise ConnectionError("TCP stream socket tidak aktif.")
        t0 = time.perf_counter()
        payload = CHUNK_REQ_STRUCT.pack(media_id, offset, length)
        send_tcp_frame(sock, MSG_READ_CHUNK, req_id, payload)
        msg_type, _rid, data = recv_tcp_frame(sock)
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        if msg_type != MSG_OK:
            err = decode_json(data).get("error", "Gagal membaca chunk TCP")
            raise IOError(err)
        self.telemetry.record_chunk(len(data), rtt_ms, pkts_rx=max(1, math.ceil(len(data) / 1460)))
        return data

    def _read_chunk_udp(self, req_id: int, media_id: int, offset: int, length: int) -> bytes:
        sock = self._udp_sock
        if sock is None:
            raise ConnectionError("UDP stream socket tidak aktif.")
        server_addr = (self.server_ip, self.udp_port)
        t0 = time.perf_counter()

        req_pkt = UDP_REQ_STRUCT.pack(UDP_REQ_MAGIC, req_id, media_id, offset, length)
        sock.sendto(req_pkt, server_addr)

        parts: Dict[int, bytes] = {}
        total_pkts: Optional[int] = None
        last_seq = -1
        out_of_order = 0
        retransmits = 0
        rx_pkts = 0

        max_rounds = 4 if self.udp_reliable else 1
        for round_idx in range(max_rounds):
            if self._closed:
                return b""

            round_deadline = time.monotonic() + (0.28 if round_idx == 0 else 0.22)
            while time.monotonic() < round_deadline:
                if total_pkts is not None and len(parts) >= total_pkts:
                    break
                try:
                    pkt, _ = sock.recvfrom(UDP_DATA_HEADER_SIZE + UDP_MAX_PAYLOAD + 64)
                except socket.timeout:
                    break
                except OSError:
                    return b""

                if len(pkt) < UDP_DATA_HEADER_SIZE:
                    continue
                magic, rid, seq, tot, dlen, _send_ts = UDP_DATA_HEADER_STRUCT.unpack_from(pkt, 0)
                if magic != UDP_DATA_MAGIC or rid != req_id:
                    continue

                total_pkts = tot
                rx_pkts += 1
                if seq < last_seq and seq not in parts:
                    out_of_order += 1
                if seq > last_seq:
                    last_seq = seq
                parts[seq] = pkt[UDP_DATA_HEADER_SIZE : UDP_DATA_HEADER_SIZE + dlen]

            if total_pkts is not None and len(parts) >= total_pkts:
                break

            if not self.udp_reliable:
                break

            if total_pkts is None:
                sock.sendto(req_pkt, server_addr)
                retransmits += 1
            else:
                missing = [s for s in range(total_pkts) if s not in parts]
                if not missing:
                    break
                batch = missing[:200]
                nack_hdr = UDP_NACK_HEADER_STRUCT.pack(
                    UDP_NACK_MAGIC, req_id, media_id, offset, length, len(batch)
                )
                nack_body = struct.pack(f"!{len(batch)}H", *batch)
                sock.sendto(nack_hdr + nack_body, server_addr)
                retransmits += len(batch)

        rtt_ms = (time.perf_counter() - t0) * 1000.0
        if total_pkts is None:
            expected = max(1, math.ceil(length / UDP_MAX_PAYLOAD))
            self.telemetry.record_chunk(0, rtt_ms, pkts_rx=0, pkts_lost=expected, ooo=out_of_order, retransmits=retransmits)
            return b""

        lost = max(0, total_pkts - len(parts))
        out = bytearray()
        for seq in range(total_pkts):
            if seq in parts:
                out.extend(parts[seq])
            elif not self.udp_reliable:
                rem = max(0, min(UDP_MAX_PAYLOAD, length - seq * UDP_MAX_PAYLOAD))
                out.extend(b"\x00" * rem)

        result = bytes(out)
        self.telemetry.record_chunk(
            len(result),
            rtt_ms,
            pkts_rx=rx_pkts,
            pkts_lost=lost,
            ooo=out_of_order,
            retransmits=retransmits,
        )
        return result

    def close(self) -> None:
        self._closed = True
        for s in (self._tcp_sock, self._udp_sock):
            if s:
                try:
                    s.close()
                except OSError:
                    pass
        self._tcp_sock = None
        self._udp_sock = None


class RemoteMediaFile(io.RawIOBase):
    """Objek file-like seekable untuk PyAV dengan LRU Cache & Read-Ahead Prefetch."""

    def __init__(
        self,
        transport: StreamTransport,
        media_id: int,
        file_size: int,
        block_size: Optional[int] = None,
        max_cache_blocks: int = 128,
    ) -> None:
        super().__init__()
        self.transport = transport
        self.media_id = media_id
        self.file_size = file_size
        self.block_size = block_size or (131072 if transport.protocol_mode == "TCP" else 32768)
        self.max_cache_blocks = max_cache_blocks

        self._pos = 0
        self._cache_lock = threading.Lock()
        self._cache: "collections.OrderedDict[int, bytes]" = collections.OrderedDict()
        self._closed_flag = threading.Event()

        self._prefetch_target: Optional[int] = None
        self._prefetch_event = threading.Event()
        self._prefetch_thread = threading.Thread(target=self._prefetch_loop, daemon=True)
        self._prefetch_thread.start()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self._pos + offset
        elif whence == io.SEEK_END:
            new_pos = self.file_size + offset
        else:
            raise ValueError(f"Invalid whence: {whence}")
        self._pos = max(0, min(self.file_size, new_pos))
        return self._pos

    def _get_block(self, block_idx: int) -> bytes:
        with self._cache_lock:
            cached = self._cache.get(block_idx)
            if cached is not None:
                self._cache.move_to_end(block_idx)
                self.transport.telemetry.record_cache(hit=True)
                return cached

        self.transport.telemetry.record_cache(hit=False)
        offset = block_idx * self.block_size
        if offset >= self.file_size or self._closed_flag.is_set():
            return b""
        to_read = min(self.block_size, self.file_size - offset)
        data = self.transport.read_chunk(self.media_id, offset, to_read)

        if data:
            with self._cache_lock:
                self._cache[block_idx] = data
                self._cache.move_to_end(block_idx)
                while len(self._cache) > self.max_cache_blocks:
                    self._cache.popitem(last=False)
        return data

    def _prefetch_loop(self) -> None:
        while not self._closed_flag.is_set():
            self._prefetch_event.wait(timeout=0.5)
            self._prefetch_event.clear()
            if self._closed_flag.is_set():
                break
            start_blk = self._prefetch_target
            if start_blk is None:
                continue
            for delta in (1, 2):
                if self._closed_flag.is_set():
                    break
                blk = start_blk + delta
                if blk * self.block_size >= self.file_size:
                    break
                with self._cache_lock:
                    already = blk in self._cache
                if not already:
                    try:
                        self._get_block(blk)
                    except Exception:
                        break

    def read(self, size: int = -1) -> bytes:
        if self._closed_flag.is_set() or self._pos >= self.file_size:
            return b""
        if size is None or size < 0:
            size = min(self.block_size, self.file_size - self._pos)
        if size == 0:
            return b""

        remaining = min(size, self.file_size - self._pos)
        out = bytearray()

        while remaining > 0 and not self._closed_flag.is_set():
            blk_idx = self._pos // self.block_size
            blk_off = self._pos % self.block_size
            block = self._get_block(blk_idx)
            if not block:
                break
            take = min(remaining, len(block) - blk_off)
            if take <= 0:
                break
            out.extend(block[blk_off : blk_off + take])
            self._pos += take
            remaining -= take

            self._prefetch_target = blk_idx
            self._prefetch_event.set()

        return bytes(out)

    def readinto(self, b) -> int:
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n

    def close(self) -> None:
        if not self._closed_flag.is_set():
            self._closed_flag.set()
            self._prefetch_event.set()
            self.transport.close()
        super().close()


class GOStreamSocketClient:
    """Client TCP Control utama + factory sesi streaming & benchmark."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._req_id = 1

        self.server_ip: str = ""
        self.tcp_port: int = DEFAULT_TCP_PORT
        self.udp_port: int = DEFAULT_UDP_PORT
        self.server_name: str = ""
        self.client_name: str = socket.gethostname()

    @property
    def is_connected(self) -> bool:
        return self._sock is not None

    def connect(self, server_ip: str, tcp_port: int = DEFAULT_TCP_PORT, udp_port: int = DEFAULT_UDP_PORT) -> Dict:
        self.disconnect()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(6.0)
        configure_tcp_socket(sock)
        sock.connect((server_ip, tcp_port))

        self._sock = sock
        self.server_ip = server_ip
        self.tcp_port = tcp_port
        self.udp_port = udp_port

        resp = self._rpc_json(
            MSG_HELLO,
            {"client_name": self.client_name, "protocol_version": "1.0"},
        )
        self.server_name = str(resp.get("server_name", "GoStream-Server"))
        self.udp_port = int(resp.get("udp_port", udp_port))
        return resp

    def disconnect(self) -> None:
        with self._lock:
            if self._sock:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None

    def _next_id(self) -> int:
        rid = self._req_id
        self._req_id = (self._req_id + 1) & 0xFFFFFFFF
        return rid

    def _rpc_raw(self, msg_type: int, payload: bytes = b"") -> bytes:
        with self._lock:
            if self._sock is None:
                raise ConnectionError("Belum terhubung ke GoStream Server.")
            rid = self._next_id()
            send_tcp_frame(self._sock, msg_type, rid, payload)
            resp_type, _resp_id, resp_payload = recv_tcp_frame(self._sock)
            if resp_type != MSG_OK:
                err = decode_json(resp_payload).get("error", "Server error")
                raise RuntimeError(err)
            return resp_payload

    def _rpc_json(self, msg_type: int, data: Optional[Dict] = None) -> Dict:
        raw = self._rpc_raw(msg_type, encode_json(data) if data is not None else b"")
        return decode_json(raw)

    def list_media(self) -> List[Dict]:
        resp = self._rpc_json(MSG_LIST_MEDIA)
        return list(resp.get("items", []))

    def get_thumbnail(self, media_id: int) -> bytes:
        return self._rpc_raw(MSG_GET_THUMB, encode_json({"media_id": media_id}))

    def ping_ms(self) -> float:
        t0 = time.perf_counter()
        self._rpc_json(MSG_PING, {"ts": now_us()})
        return (time.perf_counter() - t0) * 1000.0

    def notify_now_playing(self, title: str, protocol: str) -> None:
        try:
            self._rpc_raw(MSG_NOW_PLAYING, encode_json({"title": title, "protocol": protocol}))
        except Exception:
            pass

    def get_benchmark_hash(self, media_id: int, size: int) -> Tuple[str, int]:
        resp = self._rpc_json(MSG_BENCHMARK_HASH, {"media_id": media_id, "size": size})
        return str(resp["sha256"]), int(resp["actual_size"])

    def open_media_stream(
        self,
        media_id: int,
        file_size: int,
        protocol_mode: str = "TCP",
        udp_reliable: bool = True,
    ) -> Tuple[RemoteMediaFile, NetworkTelemetry]:
        telemetry = NetworkTelemetry(protocol_mode=protocol_mode)
        transport = StreamTransport(
            server_ip=self.server_ip,
            tcp_port=self.tcp_port,
            udp_port=self.udp_port,
            protocol_mode=protocol_mode,
            udp_reliable=udp_reliable,
            telemetry=telemetry,
        )
        remote_file = RemoteMediaFile(transport=transport, media_id=media_id, file_size=file_size)
        return remote_file, telemetry

    def run_protocol_benchmark(
        self,
        media_id: int,
        sample_bytes: int = 4 * 1024 * 1024,
        progress_cb: Optional[Callable[[str, int], None]] = None,
    ) -> List[BenchmarkResult]:
        server_hash, actual_size = self.get_benchmark_hash(media_id, sample_bytes)
        if actual_size <= 0:
            raise ValueError("Ukuran file media 0 byte.")

        modes = [
            ("TCP (Reliable Stream)", "TCP", True, 131072),
            ("UDP (Pure Datagram / No-Retransmit)", "UDP", False, 32768),
            ("UDP + NACK (Selective Recovery)", "UDP", True, 32768),
        ]
        results: List[BenchmarkResult] = []

        for idx, (label, proto, reliable, chunk_sz) in enumerate(modes):
            telemetry = NetworkTelemetry(protocol_mode=proto)
            transport = StreamTransport(
                server_ip=self.server_ip,
                tcp_port=self.tcp_port,
                udp_port=self.udp_port,
                protocol_mode=proto,
                udp_reliable=reliable,
                telemetry=telemetry,
            )
            hasher = hashlib.sha256()
            offset = 0
            bytes_rx = 0
            t0 = time.perf_counter()
            try:
                while offset < actual_size:
                    req_len = min(chunk_sz, actual_size - offset)
                    chunk = transport.read_chunk(media_id, offset, req_len)
                    if chunk:
                        hasher.update(chunk)
                        bytes_rx += len(chunk)
                    offset += req_len
                    if progress_cb:
                        pct = int(((idx + (offset / actual_size)) / len(modes)) * 100)
                        progress_cb(f"Menguji {label}...", min(99, pct))
            finally:
                transport.close()

            elapsed = max(0.001, time.perf_counter() - t0)
            snap = telemetry.snapshot()
            client_hash = hasher.hexdigest()
            mbps = (bytes_rx * 8.0) / (elapsed * 1_000_000.0)
            pkts_rx = snap["packets_received"]
            pkts_lost = snap["packets_lost"]

            results.append(
                BenchmarkResult(
                    protocol=label,
                    bytes_expected=actual_size,
                    bytes_received=bytes_rx,
                    elapsed_sec=elapsed,
                    throughput_mbps=mbps,
                    packets_expected=pkts_rx + pkts_lost,
                    packets_received=pkts_rx,
                    packets_lost=pkts_lost,
                    out_of_order=snap["out_of_order"],
                    retransmits=snap["retransmits"],
                    integrity_ok=(client_hash == server_hash and bytes_rx == actual_size),
                    server_sha256=server_hash[:16],
                    client_sha256=client_hash[:16],
                )
            )

        if progress_cb:
            progress_cb("Benchmark selesai!", 100)
        return results
