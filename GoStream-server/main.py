"""
GoStream Media Server - Standalone Windows Desktop Application (PySide6)
------------------------------------------------------------------------
Proyek terpisah khusus sisi Server untuk mengelola koleksi video/audio lokal
dan melayani streaming ke GOStream-client melalui jaringan LAN menggunakan
raw TCP & UDP sockets.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Dict, List, Optional

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.media_scanner import MediaItem, MediaLibrary
from src.protocol import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_TCP_PORT,
    DEFAULT_UDP_PORT,
    format_duration,
    format_size,
    get_local_ipv4_addresses,
)
from src.socket_server import ClientSession, GoStreamSocketServer
from src.styles import DARK_STYLESHEET


class ServerBridge(QObject):
    log_signal = Signal(str)
    clients_signal = Signal(list)
    stats_signal = Signal(dict)


class ScanWorker(QThread):
    progress = Signal(int, int, str)
    finished_scan = Signal(list)

    def __init__(self, library: MediaLibrary, folder: str) -> None:
        super().__init__()
        self.library = library
        self.folder = folder

    def run(self) -> None:
        items = self.library.scan_folder(self.folder, progress_cb=self._on_progress)
        self.finished_scan.emit(items)

    def _on_progress(self, cur: int, total: int, fname: str) -> None:
        self.progress.emit(cur, total, fname)


class StatCard(QFrame):
    def __init__(self, title: str, initial_value: str = "0") -> None:
        super().__init__()
        self.setObjectName("Panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)

        lbl_title = QLabel(title)
        lbl_title.setObjectName("MutedText")
        self.lbl_value = QLabel(initial_value)
        self.lbl_value.setStyleSheet("font-size: 20px; font-weight: 700; color: #FFFFFF;")

        layout.addWidget(lbl_title)
        layout.addWidget(self.lbl_value)

    def set_value(self, value: str) -> None:
        self.lbl_value.setText(value)


class GoStreamServerWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("GoStream Server — LAN Socket Media Streaming")
        self.resize(1100, 740)

        self.library = MediaLibrary()
        self.bridge = ServerBridge()
        self.bridge.log_signal.connect(self._append_log)
        self.bridge.clients_signal.connect(self._update_clients_table)
        self.bridge.stats_signal.connect(self._update_stats_cards)

        self.server: Optional[GoStreamSocketServer] = None
        self.scan_worker: Optional[ScanWorker] = None

        self._default_media_dir = os.path.join(PROJECT_ROOT, "media_library")
        os.makedirs(self._default_media_dir, exist_ok=True)

        self._build_ui()
        self._refresh_network_interfaces()
        self._start_scan(self._default_media_dir)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # --- Top Header ---
        header = QFrame()
        header.setObjectName("Panel")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(16, 12, 16, 12)

        title_box = QVBoxLayout()
        lbl_app = QLabel("GoStream Media Server")
        lbl_app.setObjectName("AppTitle")
        lbl_sub = QLabel("Server Streaming LAN Berbasis Socket Programming (TCP & UDP)")
        lbl_sub.setObjectName("MutedText")
        title_box.addWidget(lbl_app)
        title_box.addWidget(lbl_sub)

        self.lbl_status = QLabel("● OFFLINE")
        self.lbl_status.setStyleSheet(
            "background-color: #2B1A20; color: #FF7885; border: 1px solid #6E2B35;"
            "border-radius: 14px; padding: 5px 14px; font-weight: 700;"
        )

        self.btn_toggle_server = QPushButton("▶  Start Server")
        self.btn_toggle_server.setObjectName("SuccessBtn")
        self.btn_toggle_server.setMinimumHeight(38)
        self.btn_toggle_server.setMinimumWidth(155)
        self.btn_toggle_server.clicked.connect(self._toggle_server)

        h_layout.addLayout(title_box)
        h_layout.addStretch()
        h_layout.addWidget(self.lbl_status)
        h_layout.addSpacing(10)
        h_layout.addWidget(self.btn_toggle_server)
        root.addWidget(header)

        # --- Configuration Bar ---
        cfg_panel = QFrame()
        cfg_panel.setObjectName("Panel")
        cfg_outer = QVBoxLayout(cfg_panel)
        cfg_outer.setContentsMargins(14, 12, 14, 12)
        cfg_outer.setSpacing(10)

        row1 = QHBoxLayout()
        row1.setSpacing(10)

        row1.addWidget(QLabel("Nama Server:"))
        self.inp_server_name = QLineEdit("GoStream-Server")
        self.inp_server_name.setMaximumWidth(180)
        row1.addWidget(self.inp_server_name)

        row1.addWidget(QLabel("Bind IP LAN:"))
        self.cmb_bind_ip = QComboBox()
        self.cmb_bind_ip.setMinimumWidth(210)
        row1.addWidget(self.cmb_bind_ip)

        btn_refresh_ip = QPushButton("↻")
        btn_refresh_ip.setToolTip("Refresh daftar IP LAN")
        btn_refresh_ip.setFixedWidth(34)
        btn_refresh_ip.clicked.connect(self._refresh_network_interfaces)
        row1.addWidget(btn_refresh_ip)

        row1.addWidget(QLabel("TCP Port:"))
        self.spn_tcp_port = QSpinBox()
        self.spn_tcp_port.setRange(1024, 65535)
        self.spn_tcp_port.setValue(DEFAULT_TCP_PORT)
        row1.addWidget(self.spn_tcp_port)

        row1.addWidget(QLabel("UDP Stream:"))
        self.spn_udp_port = QSpinBox()
        self.spn_udp_port.setRange(1024, 65535)
        self.spn_udp_port.setValue(DEFAULT_UDP_PORT)
        row1.addWidget(self.spn_udp_port)

        row1.addWidget(QLabel("UDP Discovery:"))
        self.spn_disc_port = QSpinBox()
        self.spn_disc_port.setRange(1024, 65535)
        self.spn_disc_port.setValue(DEFAULT_DISCOVERY_PORT)
        row1.addWidget(self.spn_disc_port)
        row1.addStretch()

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        row2.addWidget(QLabel("Folder Media:"))
        self.inp_folder = QLineEdit(self._default_media_dir)
        self.inp_folder.setReadOnly(True)
        row2.addWidget(self.inp_folder, 1)

        btn_browse = QPushButton("Pilih Folder...")
        btn_browse.clicked.connect(self._browse_folder)
        row2.addWidget(btn_browse)

        self.btn_rescan = QPushButton("Scan Library")
        self.btn_rescan.setObjectName("PrimaryBtn")
        self.btn_rescan.clicked.connect(lambda: self._start_scan(self.inp_folder.text()))
        row2.addWidget(self.btn_rescan)

        btn_sample = QPushButton("+ Buat Video Sampel")
        btn_sample.setToolTip("Buat file MP4 demo otomatis untuk pengujian cepat")
        btn_sample.clicked.connect(self._generate_sample_video)
        row2.addWidget(btn_sample)

        cfg_outer.addLayout(row1)
        cfg_outer.addLayout(row2)
        root.addWidget(cfg_panel)

        # --- Live Metric Cards ---
        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        self.card_clients = StatCard("Client Terhubung", "0")
        self.card_media = StatCard("Total Media", "0")
        self.card_tcp_data = StatCard("Data Terkirim (TCP)", "0 B")
        self.card_udp_data = StatCard("Data Terkirim (UDP)", "0 B (0 pkt)")
        cards_row.addWidget(self.card_clients)
        cards_row.addWidget(self.card_media)
        cards_row.addWidget(self.card_tcp_data)
        cards_row.addWidget(self.card_udp_data)
        root.addLayout(cards_row)

        # --- Tabs ---
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            """
            QTabWidget::pane { border: 1px solid #252836; border-radius: 8px; background: #14161E; }
            QTabBar::tab { background: #1A1D28; color: #9DA4B5; padding: 8px 18px;
                           border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 4px; font-weight: 600; }
            QTabBar::tab:selected { background: #7C5CFF; color: #FFFFFF; }
            """
        )

        # Tab 1: Connected Clients
        tab_clients = QWidget()
        tc_layout = QVBoxLayout(tab_clients)
        self.tbl_clients = QTableWidget(0, 6)
        self.tbl_clients.setHorizontalHeaderLabels(
            ["Nama Client", "IP Address", "Port", "Protokol", "Sedang Memutar", "Data Terkirim"]
        )
        self.tbl_clients.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_clients.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_clients.setAlternatingRowColors(True)
        tc_layout.addWidget(self.tbl_clients)
        self.tabs.addTab(tab_clients, "Client Aktif")

        # Tab 2: Media Library
        tab_media = QWidget()
        tm_layout = QVBoxLayout(tab_media)
        self.tbl_media = QTableWidget(0, 6)
        self.tbl_media.setHorizontalHeaderLabels(
            ["ID", "Judul Media", "Tipe", "Resolusi / Codec", "Durasi", "Ukuran"]
        )
        self.tbl_media.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_media.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_media.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_media.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_media.setAlternatingRowColors(True)
        tm_layout.addWidget(self.tbl_media)
        self.tabs.addTab(tab_media, "Katalog Media")

        # Tab 3: Socket Logs
        tab_log = QWidget()
        tl_layout = QVBoxLayout(tab_log)
        ws_bar = QHBoxLayout()
        self.lbl_wireshark = QLabel(
            f"Wireshark Filter: tcp.port == {DEFAULT_TCP_PORT} || udp.port == {DEFAULT_UDP_PORT} || udp.port == {DEFAULT_DISCOVERY_PORT}"
        )
        self.lbl_wireshark.setStyleSheet("color: #7CE8F0; font-family: Consolas, monospace; font-size: 12px;")
        btn_copy_ws = QPushButton("Salin Filter Wireshark")
        btn_copy_ws.clicked.connect(self._copy_wireshark_filter)
        btn_clear_log = QPushButton("Bersihkan Log")
        btn_clear_log.clicked.connect(lambda: self.txt_log.clear())
        ws_bar.addWidget(self.lbl_wireshark, 1)
        ws_bar.addWidget(btn_copy_ws)
        ws_bar.addWidget(btn_clear_log)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumBlockCount(1000)

        tl_layout.addLayout(ws_bar)
        tl_layout.addWidget(self.txt_log)
        self.tabs.addTab(tab_log, "Log Aktivitas Socket")

        root.addWidget(self.tabs, 1)

    def _refresh_network_interfaces(self) -> None:
        current = self.cmb_bind_ip.currentData()
        self.cmb_bind_ip.clear()
        ips = get_local_ipv4_addresses()
        self.cmb_bind_ip.addItem(f"0.0.0.0  (Semua Interface LAN — {', '.join(ips)})", "0.0.0.0")
        for ip in ips:
            self.cmb_bind_ip.addItem(f"{ip}  (Interface LAN Spesifik)", ip)
        if current:
            idx = self.cmb_bind_ip.findData(current)
            if idx >= 0:
                self.cmb_bind_ip.setCurrentIndex(idx)

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Pilih Folder Koleksi Media", self.inp_folder.text())
        if folder:
            self.inp_folder.setText(folder)
            self._start_scan(folder)

    def _start_scan(self, folder: str) -> None:
        if self.scan_worker and self.scan_worker.isRunning():
            return
        self.btn_rescan.setEnabled(False)
        self.btn_rescan.setText("Memindai...")
        self._append_log(f"[{time.strftime('%H:%M:%S')}] Memindai folder media: {folder}")

        self.scan_worker = ScanWorker(self.library, folder)
        self.scan_worker.finished_scan.connect(self._on_scan_finished)
        self.scan_worker.start()

    def _on_scan_finished(self, items: List[MediaItem]) -> None:
        self.btn_rescan.setEnabled(True)
        self.btn_rescan.setText("Scan Library")
        self.card_media.set_value(str(len(items)))

        self.tbl_media.setRowCount(len(items))
        for row, item in enumerate(items):
            spec = (
                f"{item.width}x{item.height} ({item.video_codec or '?'})"
                if item.media_type == "video"
                else f"Audio ({item.audio_codec or item.ext})"
            )
            vals = [
                str(item.media_id),
                item.title,
                item.media_type.upper(),
                spec,
                format_duration(item.duration),
                format_size(item.size),
            ]
            for col, val in enumerate(vals):
                self.tbl_media.setItem(row, col, QTableWidgetItem(val))

        self._append_log(f"[{time.strftime('%H:%M:%S')}] Scan selesai: {len(items)} file media siap di-stream.")

    def _generate_sample_video(self) -> None:
        folder = self.inp_folder.text()
        os.makedirs(folder, exist_ok=True)
        out_path = os.path.join(folder, "GOStream_Demo_Sample.mp4")
        try:
            from src.generate_sample_video import create_sample_mp4

            self._append_log(f"[{time.strftime('%H:%M:%S')}] Membuat video sampel MP4 (10 detik, video + audio)...")
            QApplication.processEvents()
            create_sample_mp4(out_path, duration_sec=10)
            self._append_log(f"[{time.strftime('%H:%M:%S')}] Video sampel berhasil dibuat: {out_path}")
            self._start_scan(folder)
            QMessageBox.information(
                self,
                "Video Sampel Siap",
                f"File video demo berhasil dibuat di:\n{out_path}\n\nAnda sekarang bisa langsung menguji streaming dari GOStream-client!",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Gagal Membuat Video Sampel", f"Error: {exc}")

    def _toggle_server(self) -> None:
        if self.server and self.server.is_running:
            self.server.stop()
            self.server = None
            self._set_server_ui_state(False)
        else:
            tcp_port = self.spn_tcp_port.value()
            udp_port = self.spn_udp_port.value()
            disc_port = self.spn_disc_port.value()
            bind_ip = self.cmb_bind_ip.currentData() or "0.0.0.0"
            server_name = self.inp_server_name.text().strip() or "GoStream-Server"

            self.server = GoStreamSocketServer(
                library=self.library,
                server_name=server_name,
                bind_ip=bind_ip,
                tcp_port=tcp_port,
                udp_port=udp_port,
                discovery_port=disc_port,
                on_log=self.bridge.log_signal.emit,
                on_clients_changed=self.bridge.clients_signal.emit,
                on_stats_changed=self.bridge.stats_signal.emit,
            )
            try:
                self.server.start()
                self.lbl_wireshark.setText(
                    f"Wireshark Filter: tcp.port == {tcp_port} || udp.port == {udp_port} || udp.port == {disc_port}"
                )
                self._set_server_ui_state(True)
            except OSError as exc:
                self.server = None
                QMessageBox.critical(
                    self,
                    "Gagal Menjalankan Server",
                    f"Tidak dapat membuka socket pada {bind_ip} (TCP:{tcp_port}, UDP:{udp_port}):\n{exc}\n\n"
                    "Pastikan port tidak dipakai aplikasi lain atau ubah nomor port.",
                )

    def _set_server_ui_state(self, running: bool) -> None:
        for w in (self.inp_server_name, self.cmb_bind_ip, self.spn_tcp_port, self.spn_udp_port, self.spn_disc_port):
            w.setEnabled(not running)
        if running:
            self.lbl_status.setText("● ONLINE (LAN READY)")
            self.lbl_status.setStyleSheet(
                "background-color: #133326; color: #52E5A8; border: 1px solid #247856;"
                "border-radius: 14px; padding: 5px 14px; font-weight: 700;"
            )
            self.btn_toggle_server.setText("■  Stop Server")
            self.btn_toggle_server.setObjectName("DangerBtn")
        else:
            self.lbl_status.setText("● OFFLINE")
            self.lbl_status.setStyleSheet(
                "background-color: #2B1A20; color: #FF7885; border: 1px solid #6E2B35;"
                "border-radius: 14px; padding: 5px 14px; font-weight: 700;"
            )
            self.btn_toggle_server.setText("▶  Start Server")
            self.btn_toggle_server.setObjectName("SuccessBtn")
        self.btn_toggle_server.style().unpolish(self.btn_toggle_server)
        self.btn_toggle_server.style().polish(self.btn_toggle_server)

    def _append_log(self, text: str) -> None:
        self.txt_log.appendPlainText(text)

    def _update_clients_table(self, sessions: List[ClientSession]) -> None:
        self.card_clients.set_value(str(len(sessions)))
        self.tbl_clients.setRowCount(len(sessions))
        for row, sess in enumerate(sessions):
            vals = [
                sess.client_name,
                sess.ip,
                str(sess.port),
                sess.protocol_mode,
                sess.now_playing,
                format_size(sess.bytes_sent),
            ]
            for col, val in enumerate(vals):
                self.tbl_clients.setItem(row, col, QTableWidgetItem(val))

    def _update_stats_cards(self, stats: Dict) -> None:
        self.card_clients.set_value(str(stats.get("active_clients", 0)))
        self.card_tcp_data.set_value(format_size(stats.get("tcp_bytes_sent", 0)))
        udp_b = format_size(stats.get("udp_bytes_sent", 0))
        udp_p = stats.get("udp_packets_sent", 0)
        self.card_udp_data.set_value(f"{udp_b} ({udp_p:,} pkt)")

    def _copy_wireshark_filter(self) -> None:
        filt = self.lbl_wireshark.text().replace("Wireshark Filter: ", "")
        QApplication.clipboard().setText(filt)
        self._append_log(f"[{time.strftime('%H:%M:%S')}] Filter Wireshark disalin ke clipboard: {filt}")

    def closeEvent(self, event) -> None:
        if self.server and self.server.is_running:
            self.server.stop()
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(DARK_STYLESHEET)
    app.setFont(QFont("Segoe UI", 10))

    win = GoStreamServerWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
