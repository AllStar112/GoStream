"""
GOStream Client - Standalone Windows Desktop Application (Jellyfin-Inspired UI)
-------------------------------------------------------------------------------
Proyek terpisah khusus sisi Client untuk menemukan GoStream-server di LAN
(UDP Broadcast), menjelajahi katalog media, memutar video/audio streaming
langsung melalui raw TCP/UDP sockets, serta menjalankan benchmark TCP vs UDP.
"""

from __future__ import annotations

import csv
import os
import sys
from typing import Dict, List, Optional

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.media_player import GOStreamMediaPlayer, VideoCanvas
from src.protocol import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_TCP_PORT,
    DEFAULT_UDP_PORT,
    format_duration,
    format_size,
)
from src.socket_client import (
    BenchmarkResult,
    DiscoveredServer,
    GOStreamSocketClient,
    discover_lan_servers,
)
from src.styles import DARK_STYLESHEET


class DiscoveryWorker(QThread):
    finished_discovery = Signal(list)

    def __init__(self, port: int = DEFAULT_DISCOVERY_PORT) -> None:
        super().__init__()
        self.port = port

    def run(self) -> None:
        servers = discover_lan_servers(discovery_port=self.port, timeout=1.6)
        self.finished_discovery.emit(servers)


class CatalogWorker(QThread):
    catalog_ready = Signal(list)
    thumb_ready = Signal(int, bytes)
    error_signal = Signal(str)

    def __init__(self, client: GOStreamSocketClient) -> None:
        super().__init__()
        self.client = client

    def run(self) -> None:
        try:
            items = self.client.list_media()
            self.catalog_ready.emit(items)
            for item in items:
                if item.get("has_thumb"):
                    try:
                        mid = int(item["media_id"])
                        raw = self.client.get_thumbnail(mid)
                        if raw:
                            self.thumb_ready.emit(mid, raw)
                    except Exception:
                        pass
        except Exception as exc:
            self.error_signal.emit(str(exc))


class BenchmarkWorker(QThread):
    progress = Signal(str, int)
    finished_benchmark = Signal(list)
    error_signal = Signal(str)

    def __init__(self, client: GOStreamSocketClient, media_id: int, sample_bytes: int) -> None:
        super().__init__()
        self.client = client
        self.media_id = media_id
        self.sample_bytes = sample_bytes

    def run(self) -> None:
        try:
            res = self.client.run_protocol_benchmark(
                media_id=self.media_id,
                sample_bytes=self.sample_bytes,
                progress_cb=lambda msg, pct: self.progress.emit(msg, pct),
            )
            self.finished_benchmark.emit(res)
        except Exception as exc:
            self.error_signal.emit(str(exc))


class MediaCard(QFrame):
    """Kartu media ala Jellyfin dengan poster thumbnail, badge, judul & info."""

    clicked = Signal(dict)

    def __init__(self, item: dict) -> None:
        super().__init__()
        self.item = item
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(256, 224)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        self.lbl_thumb = QLabel("Memuat Preview...")
        self.lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_thumb.setFixedSize(236, 132)
        self.lbl_thumb.setStyleSheet(
            "background-color: #101218; border-radius: 6px; color: #6F7688; font-size: 11px;"
        )
        layout.addWidget(self.lbl_thumb)

        meta_row = QHBoxLayout()
        mtype = item.get("media_type", "video").upper()
        badge = QLabel(mtype)
        badge.setObjectName("BadgeVideo" if mtype == "VIDEO" else "BadgeAudio")
        meta_row.addWidget(badge)

        dur = format_duration(float(item.get("duration", 0.0)))
        sz = format_size(int(item.get("size", 0)))
        res = f"{item.get('height')}p" if item.get("height", 0) > 0 else ""
        info_txt = f"{dur} • {res} • {sz}" if (mtype == "VIDEO" and res) else f"{dur} • {sz}"
        lbl_info = QLabel(info_txt)
        lbl_info.setObjectName("MutedText")
        meta_row.addWidget(lbl_info)
        meta_row.addStretch()
        layout.addLayout(meta_row)

        title = str(item.get("title", "Untitled"))
        lbl_title = QLabel(title if len(title) <= 30 else title[:27] + "...")
        lbl_title.setStyleSheet("font-weight: 700; font-size: 13px; color: #FFFFFF;")
        lbl_title.setToolTip(title)
        layout.addWidget(lbl_title)

    def set_thumbnail_bytes(self, raw: bytes) -> None:
        pix = QPixmap()
        if pix.loadFromData(raw):
            scaled = pix.scaled(
                self.lbl_thumb.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.lbl_thumb.setPixmap(scaled)
            self.lbl_thumb.setText("")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.item)
        super().mousePressEvent(event)


class GOStreamClientWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("GOStream Client — LAN Media Streaming")
        self.resize(1220, 780)

        self.client = GOStreamSocketClient()
        self.player = GOStreamMediaPlayer(self)

        self._media_items: List[dict] = []
        self._media_cards: Dict[int, MediaCard] = {}
        self._thumb_cache: Dict[int, bytes] = {}
        self._current_filter: str = "all"
        self._current_media: Optional[dict] = None
        self._slider_dragging: bool = False
        self._current_duration: float = 0.0
        self._current_position: float = 0.0
        self._is_fullscreen: bool = False
        self._last_benchmark_results: List[BenchmarkResult] = []

        self._disc_worker: Optional[DiscoveryWorker] = None
        self._cat_worker: Optional[CatalogWorker] = None
        self._bench_worker: Optional[BenchmarkWorker] = None

        self._build_ui()
        self._connect_player_signals()

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(300)
        self._telemetry_timer.timeout.connect(self._update_telemetry_bar)
        self._telemetry_timer.start()

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self._exit_fullscreen)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, activated=self._shortcut_space)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ================= LEFT SIDEBAR =================
        self.sidebar = QFrame()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(235)
        sb = QVBoxLayout(self.sidebar)
        sb.setContentsMargins(14, 18, 14, 16)
        sb.setSpacing(6)

        brand = QLabel("▶  GOStream")
        brand.setStyleSheet("font-size: 22px; font-weight: 800; color: #8E72FF; padding-left: 4px;")
        sb.addWidget(brand)

        sub = QLabel("LAN Socket Streaming Client")
        sub.setObjectName("MutedText")
        sub.setStyleSheet("color: #8E95A5; font-size: 11px; padding-left: 6px; margin-bottom: 10px;")
        sb.addWidget(sub)

        self.lbl_conn_badge = QLabel("● Belum Terhubung")
        self.lbl_conn_badge.setStyleSheet(
            "background-color: #2A1D24; color: #FF8793; border: 1px solid #5E2D38;"
            "border-radius: 6px; padding: 6px 10px; font-size: 11px; font-weight: 700;"
        )
        self.lbl_conn_badge.setWordWrap(True)
        sb.addWidget(self.lbl_conn_badge)
        sb.addSpacing(10)

        self.nav_buttons: Dict[str, QPushButton] = {}
        nav_defs = [
            ("connect", "🔌  Koneksi LAN"),
            ("all", "🏠  Semua Media"),
            ("video", "🎬  Video / Film"),
            ("audio", "🎵  Musik / Audio"),
            ("player", "▶  Pemutar Media"),
            ("benchmark", "📊  Benchmark TCP/UDP"),
        ]
        for key, label in nav_defs:
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.clicked.connect(lambda _chk=False, k=key: self._navigate(k))
            sb.addWidget(btn)
            self.nav_buttons[key] = btn

        sb.addStretch()

        proto_box = QFrame()
        proto_box.setObjectName("Panel")
        pb_layout = QVBoxLayout(proto_box)
        pb_layout.setContentsMargins(10, 10, 10, 10)
        pb_layout.setSpacing(6)

        lbl_proto = QLabel("Protokol Streaming")
        lbl_proto.setStyleSheet("font-size: 11px; font-weight: 700; color: #B5BCCB;")
        pb_layout.addWidget(lbl_proto)

        self.cmb_stream_proto = QComboBox()
        self.cmb_stream_proto.addItem("TCP (Reliable Stream)", ("TCP", True))
        self.cmb_stream_proto.addItem("UDP + NACK (Recovery)", ("UDP", True))
        self.cmb_stream_proto.addItem("UDP Pure (No-Retransmit)", ("UDP", False))
        pb_layout.addWidget(self.cmb_stream_proto)
        sb.addWidget(proto_box)

        self.btn_disconnect = QPushButton("Putuskan Koneksi")
        self.btn_disconnect.setObjectName("DangerBtn")
        self.btn_disconnect.setEnabled(False)
        self.btn_disconnect.clicked.connect(self._disconnect_server)
        sb.addWidget(self.btn_disconnect)

        main_layout.addWidget(self.sidebar)

        # ================= RIGHT CONTENT STACK =================
        self.stack = QStackedWidget()
        main_layout.addWidget(self.stack, 1)

        self.page_connect = self._build_connect_page()
        self.page_library = self._build_library_page()
        self.page_player = self._build_player_page()
        self.page_benchmark = self._build_benchmark_page()

        self.stack.addWidget(self.page_connect)
        self.stack.addWidget(self.page_library)
        self.stack.addWidget(self.page_player)
        self.stack.addWidget(self.page_benchmark)

        self._navigate("connect")

    def _build_connect_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("Hubungkan ke GoStream Server di Jaringan LAN")
        title.setObjectName("AppTitle")
        subtitle = QLabel(
            "Gunakan fitur Scan LAN (UDP Broadcast Port 50000) untuk menemukan GoStream-server secara otomatis, "
            "atau masukkan IP Address Server secara manual."
        )
        subtitle.setObjectName("MutedText")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        manual_card = QFrame()
        manual_card.setObjectName("Panel")
        mc = QVBoxLayout(manual_card)
        mc.setContentsMargins(18, 16, 18, 16)
        mc.setSpacing(12)

        lbl_m = QLabel("Koneksi Manual (IP Address & Port Server)")
        lbl_m.setObjectName("SectionTitle")
        mc.addWidget(lbl_m)

        form_row = QHBoxLayout()
        form_row.setSpacing(10)

        form_row.addWidget(QLabel("IP Server:"))
        self.inp_server_ip = QLineEdit("192.168.10.1")
        self.inp_server_ip.setPlaceholderText("Contoh: 192.168.10.1")
        self.inp_server_ip.setMinimumWidth(180)
        form_row.addWidget(self.inp_server_ip)

        form_row.addWidget(QLabel("TCP Port:"))
        self.spn_tcp_port = QSpinBox()
        self.spn_tcp_port.setRange(1024, 65535)
        self.spn_tcp_port.setValue(DEFAULT_TCP_PORT)
        form_row.addWidget(self.spn_tcp_port)

        form_row.addWidget(QLabel("UDP Port:"))
        self.spn_udp_port = QSpinBox()
        self.spn_udp_port.setRange(1024, 65535)
        self.spn_udp_port.setValue(DEFAULT_UDP_PORT)
        form_row.addWidget(self.spn_udp_port)

        self.btn_connect = QPushButton("Hubungkan")
        self.btn_connect.setObjectName("PrimaryBtn")
        self.btn_connect.setMinimumHeight(36)
        self.btn_connect.setMinimumWidth(140)
        self.btn_connect.clicked.connect(self._connect_manual)
        form_row.addWidget(self.btn_connect)
        form_row.addStretch()

        mc.addLayout(form_row)
        layout.addWidget(manual_card)

        disc_card = QFrame()
        disc_card.setObjectName("Panel")
        dc = QVBoxLayout(disc_card)
        dc.setContentsMargins(18, 16, 18, 16)
        dc.setSpacing(12)

        disc_top = QHBoxLayout()
        lbl_d = QLabel("Server Terdeteksi di LAN (UDP Broadcast Auto-Discovery)")
        lbl_d.setObjectName("SectionTitle")
        self.btn_scan_lan = QPushButton("🔍  Scan Jaringan LAN")
        self.btn_scan_lan.setObjectName("SuccessBtn")
        self.btn_scan_lan.clicked.connect(self._start_lan_discovery)
        disc_top.addWidget(lbl_d)
        disc_top.addStretch()
        disc_top.addWidget(self.btn_scan_lan)
        dc.addLayout(disc_top)

        self.tbl_servers = QTableWidget(0, 5)
        self.tbl_servers.setHorizontalHeaderLabels(
            ["Nama Server", "IP Address LAN", "TCP Port", "UDP Port", "Jumlah Media"]
        )
        self.tbl_servers.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_servers.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_servers.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl_servers.setAlternatingRowColors(True)
        self.tbl_servers.cellDoubleClicked.connect(self._connect_selected_discovered)
        dc.addWidget(self.tbl_servers)

        disc_foot = QHBoxLayout()
        self.lbl_disc_status = QLabel("Klik 'Scan Jaringan LAN' untuk mencari server aktif, lalu double-click server.")
        self.lbl_disc_status.setObjectName("MutedText")
        btn_conn_sel = QPushButton("Hubungkan Server Terpilih")
        btn_conn_sel.setObjectName("PrimaryBtn")
        btn_conn_sel.clicked.connect(self._connect_selected_discovered)
        disc_foot.addWidget(self.lbl_disc_status)
        disc_foot.addStretch()
        disc_foot.addWidget(btn_conn_sel)
        dc.addLayout(disc_foot)

        layout.addWidget(disc_card, 1)
        return page

    def _build_library_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(14)

        top = QHBoxLayout()
        self.lbl_lib_title = QLabel("Semua Media")
        self.lbl_lib_title.setObjectName("AppTitle")
        top.addWidget(self.lbl_lib_title)
        top.addStretch()

        self.inp_search = QLineEdit()
        self.inp_search.setPlaceholderText("Cari judul video atau musik...")
        self.inp_search.setFixedWidth(260)
        self.inp_search.textChanged.connect(self._render_media_grid)
        top.addWidget(self.inp_search)

        btn_ping = QPushButton("Ping Server")
        btn_ping.clicked.connect(self._do_ping)
        top.addWidget(btn_ping)

        btn_refresh = QPushButton("↻  Refresh")
        btn_refresh.setObjectName("PrimaryBtn")
        btn_refresh.clicked.connect(self._load_catalog)
        top.addWidget(btn_refresh)
        layout.addLayout(top)

        self.lbl_lib_info = QLabel("Hubungkan ke server terlebih dahulu untuk melihat koleksi media.")
        self.lbl_lib_info.setObjectName("MutedText")
        layout.addWidget(self.lbl_lib_info)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(16)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll_area.setWidget(self.grid_container)
        layout.addWidget(self.scroll_area, 1)

        return page

    def _build_player_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        self.player_top_bar = QWidget()
        ptb = QHBoxLayout(self.player_top_bar)
        ptb.setContentsMargins(0, 0, 0, 0)

        btn_back = QPushButton("←  Kembali ke Library")
        btn_back.clicked.connect(lambda: self._navigate("all"))
        ptb.addWidget(btn_back)

        self.lbl_now_playing = QLabel("Tidak ada media yang diputar")
        self.lbl_now_playing.setStyleSheet("font-size: 15px; font-weight: 700; color: #FFFFFF; padding-left: 8px;")
        ptb.addWidget(self.lbl_now_playing, 1)

        self.lbl_proto_badge = QLabel("TCP")
        self.lbl_proto_badge.setStyleSheet(
            "background-color: #2A214A; color: #B49BFF; border: 1px solid #6D50E8;"
            "border-radius: 6px; padding: 4px 10px; font-weight: 700; font-size: 11px;"
        )
        ptb.addWidget(self.lbl_proto_badge)
        layout.addWidget(self.player_top_bar)

        self.video_canvas = VideoCanvas()
        self.video_canvas.double_clicked.connect(self._toggle_fullscreen)
        layout.addWidget(self.video_canvas, 1)

        self.controls_panel = QFrame()
        self.controls_panel.setObjectName("Panel")
        cp = QVBoxLayout(self.controls_panel)
        cp.setContentsMargins(14, 10, 14, 10)
        cp.setSpacing(8)

        seek_row = QHBoxLayout()
        self.lbl_time_cur = QLabel("00:00")
        self.lbl_time_cur.setFixedWidth(56)
        self.sld_seek = QSlider(Qt.Orientation.Horizontal)
        self.sld_seek.setRange(0, 1000)
        self.sld_seek.sliderPressed.connect(self._on_seek_press)
        self.sld_seek.sliderReleased.connect(self._on_seek_release)
        self.lbl_time_tot = QLabel("00:00")
        self.lbl_time_tot.setFixedWidth(56)
        self.lbl_time_tot.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        seek_row.addWidget(self.lbl_time_cur)
        seek_row.addWidget(self.sld_seek, 1)
        seek_row.addWidget(self.lbl_time_tot)
        cp.addLayout(seek_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        btn_rew = QPushButton("⏪ -10s")
        btn_rew.clicked.connect(lambda: self.player.seek(max(0.0, self._current_position - 10.0)))
        self.btn_play_pause = QPushButton("▶  Play")
        self.btn_play_pause.setObjectName("PrimaryBtn")
        self.btn_play_pause.setMinimumWidth(100)
        self.btn_play_pause.clicked.connect(self.player.toggle_pause)
        btn_fwd = QPushButton("+10s ⏩")
        btn_fwd.clicked.connect(lambda: self.player.seek(min(self._current_duration, self._current_position + 10.0)))
        btn_stop = QPushButton("■  Stop")
        btn_stop.setObjectName("DangerBtn")
        btn_stop.clicked.connect(self._stop_playback)

        btn_row.addWidget(btn_rew)
        btn_row.addWidget(self.btn_play_pause)
        btn_row.addWidget(btn_fwd)
        btn_row.addWidget(btn_stop)
        btn_row.addStretch()

        self.chk_mute = QCheckBox("Mute")
        self.chk_mute.toggled.connect(self.player.set_muted)
        btn_row.addWidget(self.chk_mute)

        btn_row.addWidget(QLabel("Vol:"))
        self.sld_vol = QSlider(Qt.Orientation.Horizontal)
        self.sld_vol.setRange(0, 100)
        self.sld_vol.setValue(85)
        self.sld_vol.setFixedWidth(110)
        self.sld_vol.valueChanged.connect(lambda v: self.player.set_volume(v / 100.0))
        btn_row.addWidget(self.sld_vol)

        self.btn_fullscreen = QPushButton("⛶  Fullscreen")
        self.btn_fullscreen.clicked.connect(self._toggle_fullscreen)
        btn_row.addWidget(self.btn_fullscreen)
        cp.addLayout(btn_row)

        self.lbl_telemetry = QLabel("Telemetry Socket: Menunggu sesi streaming...")
        self.lbl_telemetry.setStyleSheet(
            "color: #7CE8F0; font-family: Consolas, monospace; font-size: 11px; "
            "background-color: #0E1017; border-radius: 6px; padding: 6px 10px;"
        )
        cp.addWidget(self.lbl_telemetry)

        layout.addWidget(self.controls_panel)
        return page

    def _build_benchmark_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Benchmark Perbandingan Protokol TCP vs UDP di LAN")
        title.setObjectName("AppTitle")
        desc = QLabel(
            "Uji langsung performa pengiriman blok data media nyata melalui jaringan LAN menggunakan "
            "TCP (SOCK_STREAM), UDP Pure (SOCK_DGRAM), dan UDP + NACK Recovery. "
            "Hasil mencakup waktu transfer, throughput (Mbps), packet loss, dan validasi integritas SHA-256."
        )
        desc.setObjectName("MutedText")
        desc.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(desc)

        ctrl = QFrame()
        ctrl.setObjectName("Panel")
        cl = QHBoxLayout(ctrl)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(10)

        cl.addWidget(QLabel("File Uji:"))
        self.cmb_bench_media = QComboBox()
        self.cmb_bench_media.setMinimumWidth(260)
        cl.addWidget(self.cmb_bench_media, 1)

        cl.addWidget(QLabel("Ukuran Sampel:"))
        self.cmb_bench_size = QComboBox()
        for mb in (1, 2, 5, 10, 20):
            self.cmb_bench_size.addItem(f"{mb} MB", mb * 1024 * 1024)
        self.cmb_bench_size.setCurrentIndex(2)
        cl.addWidget(self.cmb_bench_size)

        self.btn_run_bench = QPushButton("▶  Mulai Benchmark")
        self.btn_run_bench.setObjectName("PrimaryBtn")
        self.btn_run_bench.clicked.connect(self._run_benchmark)
        cl.addWidget(self.btn_run_bench)

        self.btn_export_csv = QPushButton("Export CSV")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.clicked.connect(self._export_benchmark_csv)
        cl.addWidget(self.btn_export_csv)
        layout.addWidget(ctrl)

        self.prg_bench = QProgressBar()
        self.prg_bench.setValue(0)
        self.lbl_bench_status = QLabel("Siap menjalankan pengujian.")
        self.lbl_bench_status.setObjectName("MutedText")
        layout.addWidget(self.prg_bench)
        layout.addWidget(self.lbl_bench_status)

        self.tbl_bench = QTableWidget(0, 9)
        self.tbl_bench.setHorizontalHeaderLabels(
            [
                "Mode Protokol",
                "Data Diterima",
                "Waktu (s)",
                "Throughput (Mbps)",
                "Pkt Diterima",
                "Pkt Hilang",
                "Out-of-Order",
                "Retransmit",
                "Integritas SHA-256",
            ]
        )
        self.tbl_bench.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_bench.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_bench.setAlternatingRowColors(True)
        layout.addWidget(self.tbl_bench, 1)

        ws_hint = QLabel(
            f"Tips Wireshark: Gunakan filter  `tcp.port == {DEFAULT_TCP_PORT} || udp.port == {DEFAULT_UDP_PORT} || udp.port == {DEFAULT_DISCOVERY_PORT}`  "
            "saat menjalankan benchmark untuk mengamati pertukaran segmen TCP vs datagram UDP secara nyata."
        )
        ws_hint.setStyleSheet(
            "color: #7CE8F0; background: #131622; border: 1px solid #262C42; "
            "border-radius: 6px; padding: 10px; font-family: Consolas, monospace; font-size: 11px;"
        )
        ws_hint.setWordWrap(True)
        layout.addWidget(ws_hint)

        return page

    def _navigate(self, key: str) -> None:
        for k, btn in self.nav_buttons.items():
            btn.setProperty("active", k == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        if key == "connect":
            self.stack.setCurrentIndex(0)
        elif key in ("all", "video", "audio"):
            self._current_filter = key
            titles = {"all": "Semua Media", "video": "Koleksi Video / Film", "audio": "Koleksi Musik / Audio"}
            self.lbl_lib_title.setText(titles[key])
            self.stack.setCurrentIndex(1)
            self._render_media_grid()
        elif key == "player":
            self.stack.setCurrentIndex(2)
        elif key == "benchmark":
            self.stack.setCurrentIndex(3)

    def _start_lan_discovery(self) -> None:
        if self._disc_worker and self._disc_worker.isRunning():
            return
        self.btn_scan_lan.setEnabled(False)
        self.btn_scan_lan.setText("Memindai LAN...")
        self.lbl_disc_status.setText("Mengirim paket UDP Broadcast ke jaringan LAN (Port 50000)...")

        self._disc_worker = DiscoveryWorker(DEFAULT_DISCOVERY_PORT)
        self._disc_worker.finished_discovery.connect(self._on_discovery_finished)
        self._disc_worker.start()

    def _on_discovery_finished(self, servers: List[DiscoveredServer]) -> None:
        self.btn_scan_lan.setEnabled(True)
        self.btn_scan_lan.setText("🔍  Scan Jaringan LAN")
        self.tbl_servers.setRowCount(len(servers))
        for row, srv in enumerate(servers):
            vals = [srv.server_name, srv.server_ip, str(srv.tcp_port), str(srv.udp_port), str(srv.media_count)]
            for col, val in enumerate(vals):
                self.tbl_servers.setItem(row, col, QTableWidgetItem(val))

        if servers:
            self.lbl_disc_status.setText(
                f"Ditemukan {len(servers)} GoStream Server di jaringan LAN. Double-click untuk terhubung."
            )
            self.tbl_servers.selectRow(0)
        else:
            self.lbl_disc_status.setText(
                "Tidak ada server ditemukan via UDP Broadcast. Pastikan GoStream-server sudah aktif, "
                "berada di subnet LAN yang sama, dan Windows Firewall sudah dibuka."
            )

    def _connect_selected_discovered(self) -> None:
        row = self.tbl_servers.currentRow()
        if row < 0:
            QMessageBox.information(self, "Pilih Server", "Pilih salah satu server pada tabel terlebih dahulu.")
            return
        ip = self.tbl_servers.item(row, 1).text()
        tcp_port = int(self.tbl_servers.item(row, 2).text())
        udp_port = int(self.tbl_servers.item(row, 3).text())
        self.inp_server_ip.setText(ip)
        self.spn_tcp_port.setValue(tcp_port)
        self.spn_udp_port.setValue(udp_port)
        self._connect_to(ip, tcp_port, udp_port)

    def _connect_manual(self) -> None:
        ip = self.inp_server_ip.text().strip()
        if not ip:
            QMessageBox.warning(self, "IP Kosong", "Masukkan IP Address Server LAN terlebih dahulu.")
            return
        self._connect_to(ip, self.spn_tcp_port.value(), self.spn_udp_port.value())

    def _connect_to(self, ip: str, tcp_port: int, udp_port: int) -> None:
        try:
            self.player.stop()
            resp = self.client.connect(ip, tcp_port, udp_port)
            srv_name = resp.get("server_name", "GoStream-Server")
            self.lbl_conn_badge.setText(f"● Terhubung: {srv_name}\n{ip}:{tcp_port}")
            self.lbl_conn_badge.setStyleSheet(
                "background-color: #133326; color: #52E5A8; border: 1px solid #247856;"
                "border-radius: 6px; padding: 6px 10px; font-size: 11px; font-weight: 700;"
            )
            self.btn_disconnect.setEnabled(True)
            self._thumb_cache.clear()
            self._load_catalog()
            self._navigate("all")
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Gagal Terhubung ke Server",
                f"Tidak dapat membuka koneksi TCP ke {ip}:{tcp_port}\nDetail: {exc}\n\n"
                "Pastikan:\n"
                "1. Aplikasi GoStream-server sudah berjalan (klik Start Server).\n"
                "2. Kabel LAN / IP Address kedua laptop berada pada subnet yang sama.\n"
                "3. Port TCP 50001 & UDP 50000-50002 tidak diblokir Windows Firewall.",
            )

    def _disconnect_server(self) -> None:
        self.player.stop()
        self.client.disconnect()
        self._media_items = []
        self._thumb_cache.clear()
        self._render_media_grid()
        self.cmb_bench_media.clear()
        self.btn_disconnect.setEnabled(False)
        self.lbl_conn_badge.setText("● Belum Terhubung")
        self.lbl_conn_badge.setStyleSheet(
            "background-color: #2A1D24; color: #FF8793; border: 1px solid #5E2D38;"
            "border-radius: 6px; padding: 6px 10px; font-size: 11px; font-weight: 700;"
        )
        self._navigate("connect")

    def _do_ping(self) -> None:
        if not self.client.is_connected:
            QMessageBox.information(self, "Belum Terhubung", "Hubungkan ke Server terlebih dahulu.")
            return
        try:
            rtts = [self.client.ping_ms() for _ in range(5)]
            avg_ms = sum(rtts) / len(rtts)
            QMessageBox.information(
                self,
                "Hasil Ping TCP Socket",
                f"Server: {self.client.server_name} ({self.client.server_ip}:{self.client.tcp_port})\n"
                f"5x TCP Round-Trip Time: {', '.join(f'{x:.2f} ms' for x in rtts)}\n"
                f"Rata-rata Latency: {avg_ms:.2f} ms",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Ping Gagal", str(exc))

    def _load_catalog(self) -> None:
        if not self.client.is_connected:
            return
        self.lbl_lib_info.setText("Mengambil daftar media dan thumbnail melalui TCP socket...")
        self._cat_worker = CatalogWorker(self.client)
        self._cat_worker.catalog_ready.connect(self._on_catalog_ready)
        self._cat_worker.thumb_ready.connect(self._on_thumb_ready)
        self._cat_worker.error_signal.connect(lambda e: self.lbl_lib_info.setText(f"Gagal memuat katalog: {e}"))
        self._cat_worker.start()

    def _on_catalog_ready(self, items: List[dict]) -> None:
        self._media_items = items
        self.cmb_bench_media.clear()
        for item in items:
            label = f"[{item['media_id']}] {item['title']} ({format_size(int(item['size']))})"
            self.cmb_bench_media.addItem(label, int(item["media_id"]))
        self._render_media_grid()

    def _on_thumb_ready(self, media_id: int, raw: bytes) -> None:
        self._thumb_cache[media_id] = raw
        card = self._media_cards.get(media_id)
        if card is not None:
            card.set_thumbnail_bytes(raw)

    def _render_media_grid(self) -> None:
        while self.grid_layout.count():
            child = self.grid_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self._media_cards.clear()

        if not self.client.is_connected:
            self.lbl_lib_info.setText("Belum terhubung ke server. Buka menu Koneksi LAN.")
            return

        query = self.inp_search.text().strip().lower()
        filtered = []
        for item in self._media_items:
            if self._current_filter != "all" and item.get("media_type") != self._current_filter:
                continue
            if query and query not in str(item.get("title", "")).lower():
                continue
            filtered.append(item)

        self.lbl_lib_info.setText(
            f"Menampilkan {len(filtered)} dari {len(self._media_items)} media di server "
            f"'{self.client.server_name}' ({self.client.server_ip}). Klik kartu untuk langsung streaming."
        )

        cols = max(2, (self.width() - 290) // 274)
        for idx, item in enumerate(filtered):
            card = MediaCard(item)
            mid = int(item["media_id"])
            if mid in self._thumb_cache:
                card.set_thumbnail_bytes(self._thumb_cache[mid])
            card.clicked.connect(self._play_media_item)
            self._media_cards[mid] = card
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def _connect_player_signals(self) -> None:
        self.player.frame_ready.connect(self.video_canvas.set_frame)
        self.player.audio_mode_detected.connect(self.video_canvas.set_audio_mode)
        self.player.position_changed.connect(self._on_position_changed)
        self.player.state_changed.connect(self._on_player_state_changed)
        self.player.error_occurred.connect(self._on_player_error)

    def _play_media_item(self, item: dict) -> None:
        if not self.client.is_connected:
            return
        proto, udp_rel = self.cmb_stream_proto.currentData()
        proto_label = "TCP RELIABLE" if proto == "TCP" else ("UDP + NACK" if udp_rel else "UDP PURE")

        self._current_media = item
        self._current_duration = float(item.get("duration", 0.0))
        self._current_position = 0.0

        self.lbl_now_playing.setText(str(item.get("title", "Media")))
        self.lbl_proto_badge.setText(proto_label)
        self.lbl_time_cur.setText("00:00")
        self.lbl_time_tot.setText(format_duration(self._current_duration))
        self.sld_seek.setValue(0)
        self.video_canvas.set_status_message(f"Membuka stream {proto_label} dari {self.client.server_ip}...")

        self._navigate("player")
        self.player.load_and_play(self.client, item, protocol_mode=proto, udp_reliable=udp_rel)

    def _stop_playback(self) -> None:
        self.player.stop()
        if self.client.is_connected:
            self.client.notify_now_playing("Idle (Browsing)", "-")
        self.video_canvas.set_status_message("Pemutaran dihentikan. Pilih media dari Library untuk menonton.")
        self.lbl_time_cur.setText("00:00")
        self.sld_seek.setValue(0)

    def _on_position_changed(self, cur_sec: float, dur_sec: float) -> None:
        self._current_position = cur_sec
        if dur_sec > 0:
            self._current_duration = dur_sec
            self.lbl_time_tot.setText(format_duration(dur_sec))
        self.lbl_time_cur.setText(format_duration(cur_sec))
        if not self._slider_dragging and self._current_duration > 0:
            val = int(max(0, min(1000, (cur_sec / self._current_duration) * 1000)))
            self.sld_seek.setValue(val)

    def _on_player_state_changed(self, state: str) -> None:
        if state == "playing":
            self.btn_play_pause.setText("⏸  Pause")
        elif state == "paused":
            self.btn_play_pause.setText("▶  Resume")
        elif state == "loading":
            self.btn_play_pause.setText("⏳ Buffering...")
        else:
            self.btn_play_pause.setText("▶  Play")

    def _on_player_error(self, msg: str) -> None:
        self.video_canvas.set_status_message(msg)
        QMessageBox.warning(self, "Error Streaming", msg)

    def _on_seek_press(self) -> None:
        self._slider_dragging = True

    def _on_seek_release(self) -> None:
        self._slider_dragging = False
        if self._current_duration > 0:
            target = (self.sld_seek.value() / 1000.0) * self._current_duration
            self.player.seek(target)

    def _toggle_fullscreen(self) -> None:
        if self.stack.currentIndex() != 2:
            return
        self._is_fullscreen = not self._is_fullscreen
        self.sidebar.setVisible(not self._is_fullscreen)
        self.player_top_bar.setVisible(not self._is_fullscreen)
        if self._is_fullscreen:
            self.showFullScreen()
            self.btn_fullscreen.setText("⛶  Keluar Fullscreen")
        else:
            self.showNormal()
            self.btn_fullscreen.setText("⛶  Fullscreen")

    def _exit_fullscreen(self) -> None:
        if self._is_fullscreen:
            self._toggle_fullscreen()

    def _shortcut_space(self) -> None:
        if self.stack.currentIndex() == 2:
            self.player.toggle_pause()

    def _update_telemetry_bar(self) -> None:
        tel = self.player.telemetry
        if tel is None:
            return
        s = tel.snapshot()
        self.lbl_telemetry.setText(
            f"Protokol: {s['protocol']}  |  "
            f"Throughput: {s['throughput_mbps']:.2f} Mbps  |  "
            f"Chunk RTT: {s['rtt_ms']:.1f} ms  |  "
            f"Total RX: {format_size(s['total_bytes'])}  |  "
            f"Cache Hit: {s['cache_hit_pct']:.0f}%  |  "
            f"Pkt Loss: {s['packets_lost']} ({s['loss_pct']:.2f}%)  |  "
            f"OOO: {s['out_of_order']}  |  Retransmit: {s['retransmits']}"
        )

    def _run_benchmark(self) -> None:
        if not self.client.is_connected:
            QMessageBox.warning(self, "Belum Terhubung", "Hubungkan ke GoStream Server terlebih dahulu.")
            return
        if self.cmb_bench_media.count() == 0:
            QMessageBox.warning(self, "Tidak Ada Media", "Server belum memiliki file media untuk diuji.")
            return

        media_id = int(self.cmb_bench_media.currentData())
        sample_bytes = int(self.cmb_bench_size.currentData())

        self.btn_run_bench.setEnabled(False)
        self.btn_export_csv.setEnabled(False)
        self.prg_bench.setValue(0)
        self.tbl_bench.setRowCount(0)

        self._bench_worker = BenchmarkWorker(self.client, media_id, sample_bytes)
        self._bench_worker.progress.connect(self._on_bench_progress)
        self._bench_worker.finished_benchmark.connect(self._on_bench_finished)
        self._bench_worker.error_signal.connect(self._on_bench_error)
        self._bench_worker.start()

    def _on_bench_progress(self, msg: str, pct: int) -> None:
        self.lbl_bench_status.setText(msg)
        self.prg_bench.setValue(pct)

    def _on_bench_finished(self, results: List[BenchmarkResult]) -> None:
        self.btn_run_bench.setEnabled(True)
        self.btn_export_csv.setEnabled(len(results) > 0)
        self._last_benchmark_results = results

        self.tbl_bench.setRowCount(len(results))
        for row, r in enumerate(results):
            integrity = f"VALID ✓ ({r.client_sha256})" if r.integrity_ok else f"BEDA ✗ ({r.client_sha256})"
            vals = [
                r.protocol,
                f"{format_size(r.bytes_received)} / {format_size(r.bytes_expected)}",
                f"{r.elapsed_sec:.3f}",
                f"{r.throughput_mbps:.2f}",
                str(r.packets_received),
                str(r.packets_lost),
                str(r.out_of_order),
                str(r.retransmits),
                integrity,
            ]
            for col, val in enumerate(vals):
                self.tbl_bench.setItem(row, col, QTableWidgetItem(val))

    def _on_bench_error(self, err: str) -> None:
        self.btn_run_bench.setEnabled(True)
        self.lbl_bench_status.setText(f"Benchmark gagal: {err}")
        QMessageBox.critical(self, "Benchmark Error", err)

    def _export_benchmark_csv(self) -> None:
        if not self._last_benchmark_results:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Simpan Hasil Benchmark CSV", "hasil_benchmark_gostream.csv", "CSV Files (*.csv)"
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "Protocol",
                    "Bytes_Expected",
                    "Bytes_Received",
                    "Elapsed_Sec",
                    "Throughput_Mbps",
                    "Packets_Received",
                    "Packets_Lost",
                    "Out_Of_Order",
                    "Retransmits",
                    "Integrity_OK",
                    "Server_SHA256",
                    "Client_SHA256",
                ]
            )
            for r in self._last_benchmark_results:
                writer.writerow(
                    [
                        r.protocol,
                        r.bytes_expected,
                        r.bytes_received,
                        f"{r.elapsed_sec:.4f}",
                        f"{r.throughput_mbps:.3f}",
                        r.packets_received,
                        r.packets_lost,
                        r.out_of_order,
                        r.retransmits,
                        r.integrity_ok,
                        r.server_sha256,
                        r.client_sha256,
                    ]
                )
        QMessageBox.information(self, "Export Berhasil", f"Hasil benchmark disimpan ke:\n{path}")

    def closeEvent(self, event) -> None:
        self.player.stop()
        self.client.disconnect()
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(DARK_STYLESHEET)
    app.setFont(QFont("Segoe UI", 10))

    win = GOStreamClientWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
