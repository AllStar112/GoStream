"""
GOStream Media Player Engine (PyAV Decoder + Qt6 QAudioSink + VideoCanvas)
--------------------------------------------------------------------------
Memutar video dan audio secara langsung dari `RemoteMediaFile` (stream socket
TCP atau UDP) dengan dukungan Play/Pause, Seek instan, kontrol Volume,
sinkronisasi Audio-Video, dan mode Fullscreen.
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Deque, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from src.socket_client import GOStreamSocketClient, NetworkTelemetry, RemoteMediaFile

AUDIO_SAMPLE_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_BYTES_PER_SEC = AUDIO_SAMPLE_RATE * AUDIO_CHANNELS * 2


class VideoCanvas(QWidget):
    """Canvas pemutar video berkinerja tinggi dengan aspect-ratio & mode Audio."""

    double_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 270)
        self.setStyleSheet("background-color: #07080B;")
        self._frame: Optional[QImage] = None
        self._audio_only = False
        self._media_title = ""
        self._status_text = "Pilih video atau musik dari Library untuk mulai streaming."

    def set_frame(self, img: QImage) -> None:
        self._audio_only = False
        self._frame = img
        self.update()

    def set_audio_mode(self, title: str) -> None:
        self._audio_only = True
        self._frame = None
        self._media_title = title
        self.update()

    def set_status_message(self, msg: str) -> None:
        self._audio_only = False
        self._frame = None
        self._status_text = msg
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect()

        if self._frame is not None and not self._frame.isNull():
            painter.fillRect(rect, QColor("#050608"))
            scaled = self._frame.scaled(
                rect.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (rect.width() - scaled.width()) // 2
            y = (rect.height() - scaled.height()) // 2
            painter.drawImage(x, y, scaled)
        elif self._audio_only:
            grad = QLinearGradient(0, 0, rect.width(), rect.height())
            grad.setColorAt(0.0, QColor("#171A30"))
            grad.setColorAt(1.0, QColor("#0E2936"))
            painter.fillRect(rect, grad)

            painter.setPen(QColor("#7CE8F0"))
            painter.setFont(QFont("Segoe UI", 56, QFont.Weight.Bold))
            painter.drawText(rect.adjusted(0, -45, 0, 0), Qt.AlignmentFlag.AlignCenter, "♪")

            painter.setPen(QColor("#FFFFFF"))
            painter.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
            painter.drawText(rect.adjusted(24, 95, -24, 0), Qt.AlignmentFlag.AlignCenter, self._media_title)

            painter.setPen(QColor("#8FA3B8"))
            painter.setFont(QFont("Segoe UI", 11))
            painter.drawText(
                rect.adjusted(24, 145, -24, 0),
                Qt.AlignmentFlag.AlignCenter,
                "Audio Streaming Aktif melalui LAN Socket",
            )
        else:
            painter.fillRect(rect, QColor("#0B0C11"))
            painter.setPen(QColor("#8E95A5"))
            painter.setFont(QFont("Segoe UI", 13))
            painter.drawText(rect.adjusted(24, 0, -24, 0), Qt.AlignmentFlag.AlignCenter, self._status_text)

        painter.end()


class GOStreamMediaPlayer(QObject):
    """Controller pemutar media streaming (PyAV + QAudioSink)."""

    frame_ready = Signal(QImage)
    position_changed = Signal(float, float)
    state_changed = Signal(str)
    audio_mode_detected = Signal(str)
    error_occurred = Signal(str)
    _reset_audio_signal = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._seek_event = threading.Event()
        self._seek_target: float = 0.0

        self._worker: Optional[threading.Thread] = None
        self._remote_file: Optional[RemoteMediaFile] = None
        self.telemetry: Optional[NetworkTelemetry] = None

        self._duration: float = 0.0
        self._volume: float = 0.85
        self._muted: bool = False

        self._audio_lock = threading.Lock()
        self._audio_queue: Deque[bytes] = collections.deque()
        self._audio_queued_bytes: int = 0
        self._audio_sink = None
        self._audio_io = None
        self._audio_available = False
        self._base_pts: Optional[float] = None
        self._wall_start: float = 0.0
        self._paused_wall_accum: float = 0.0
        self._pause_started_at: float = 0.0

        self._reset_audio_signal.connect(self._reset_audio_sink_main_thread)

        self._audio_timer = QTimer(self)
        self._audio_timer.setInterval(10)
        self._audio_timer.timeout.connect(self._pump_audio_to_sink)

    def _init_audio_sink(self) -> None:
        self._cleanup_audio_sink()
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

            fmt = QAudioFormat()
            fmt.setSampleRate(AUDIO_SAMPLE_RATE)
            fmt.setChannelCount(AUDIO_CHANNELS)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)

            dev = QMediaDevices.defaultAudioOutput()
            if dev.isNull():
                self._audio_available = False
                return

            sink = QAudioSink(dev, fmt, self)
            sink.setBufferSize(AUDIO_BYTES_PER_SEC // 2)
            sink.setVolume(0.0 if self._muted else self._volume)
            io_dev = sink.start()
            self._audio_sink = sink
            self._audio_io = io_dev
            self._audio_available = True
            self._audio_timer.start()
        except Exception:
            self._audio_available = False

    def _cleanup_audio_sink(self) -> None:
        self._audio_timer.stop()
        with self._audio_lock:
            self._audio_queue.clear()
            self._audio_queued_bytes = 0
        if self._audio_sink is not None:
            try:
                self._audio_sink.stop()
                self._audio_sink.deleteLater()
            except Exception:
                pass
        self._audio_sink = None
        self._audio_io = None
        self._audio_available = False

    def _reset_audio_sink_main_thread(self) -> None:
        with self._audio_lock:
            self._audio_queue.clear()
            self._audio_queued_bytes = 0
        if self._audio_sink is not None:
            try:
                self._audio_sink.stop()
                self._audio_io = self._audio_sink.start()
                self._audio_sink.setVolume(0.0 if self._muted else self._volume)
                if self._pause_event.is_set():
                    self._audio_sink.suspend()
            except Exception:
                pass

    def _pump_audio_to_sink(self) -> None:
        if self._audio_sink is None or self._audio_io is None or self._pause_event.is_set():
            return
        try:
            free = self._audio_sink.bytesFree()
            if free <= 0:
                return
            with self._audio_lock:
                while free > 0 and self._audio_queue:
                    chunk = self._audio_queue[0]
                    if len(chunk) <= free:
                        written = self._audio_io.write(chunk)
                        if written <= 0:
                            break
                        if written < len(chunk):
                            self._audio_queue[0] = chunk[written:]
                        else:
                            self._audio_queue.popleft()
                        self._audio_queued_bytes = max(0, self._audio_queued_bytes - written)
                        free -= written
                    else:
                        written = self._audio_io.write(chunk[:free])
                        if written <= 0:
                            break
                        self._audio_queue[0] = chunk[written:]
                        self._audio_queued_bytes = max(0, self._audio_queued_bytes - written)
                        free -= written
        except Exception:
            pass

    def _get_playback_clock(self, has_audio: bool) -> float:
        base = self._base_pts if self._base_pts is not None else 0.0
        if has_audio and self._audio_available and self._audio_sink is not None:
            try:
                return base + (self._audio_sink.processedUSecs() / 1_000_000.0)
            except Exception:
                pass
        elapsed = time.monotonic() - self._wall_start - self._paused_wall_accum
        return base + max(0.0, elapsed)

    def load_and_play(
        self,
        client: GOStreamSocketClient,
        media_item: dict,
        protocol_mode: str = "TCP",
        udp_reliable: bool = True,
    ) -> None:
        self.stop()

        self._stop_event.clear()
        self._pause_event.clear()
        self._seek_event.clear()
        self._base_pts = None
        self._paused_wall_accum = 0.0
        self._duration = float(media_item.get("duration", 0.0))

        self.state_changed.emit("loading")
        self._init_audio_sink()

        try:
            remote_file, telemetry = client.open_media_stream(
                media_id=int(media_item["media_id"]),
                file_size=int(media_item["size"]),
                protocol_mode=protocol_mode,
                udp_reliable=udp_reliable,
            )
            self._remote_file = remote_file
            self.telemetry = telemetry
            client.notify_now_playing(str(media_item.get("title", "Media")), protocol_mode)
        except Exception as exc:
            self._cleanup_audio_sink()
            self.state_changed.emit("idle")
            self.error_occurred.emit(f"Gagal membuka stream socket: {exc}")
            return

        self._worker = threading.Thread(
            target=self._decode_loop,
            args=(remote_file, media_item),
            name="GOStream-Decoder",
            daemon=True,
        )
        self._worker.start()

    def _decode_loop(self, remote_file: RemoteMediaFile, media_item: dict) -> None:
        import av

        container = None
        try:
            container = av.open(remote_file)
            v_streams = [s for s in container.streams if s.type == "video"]
            a_streams = [s for s in container.streams if s.type == "audio"]

            video_stream = v_streams[0] if v_streams else None
            audio_stream = a_streams[0] if a_streams else None

            if video_stream is not None:
                try:
                    video_stream.thread_type = "AUTO"
                except Exception:
                    pass
            elif audio_stream is not None:
                self.audio_mode_detected.emit(str(media_item.get("title", "Audio")))

            if container.duration and self._duration <= 0:
                self._duration = float(container.duration) / float(av.time_base)

            resampler = None
            if audio_stream is not None:
                resampler = av.AudioResampler(
                    format="s16",
                    layout="stereo",
                    rate=AUDIO_SAMPLE_RATE,
                )

            demux_targets = [s for s in (video_stream, audio_stream) if s is not None]
            if not demux_targets:
                self.error_occurred.emit("File media tidak memiliki stream video/audio yang valid.")
                return

            self._wall_start = time.monotonic()
            self.state_changed.emit("playing")
            last_pos_emit = 0.0

            while not self._stop_event.is_set():
                if self._seek_event.is_set():
                    self._seek_event.clear()
                    target = max(0.0, min(self._duration, self._seek_target))
                    try:
                        container.seek(int(target * av.time_base), any_frame=False, backward=True)
                    except Exception:
                        pass
                    self._base_pts = target
                    self._wall_start = time.monotonic()
                    self._paused_wall_accum = 0.0
                    self._reset_audio_signal.emit()
                    self.position_changed.emit(target, self._duration)

                seek_triggered = False
                for packet in container.demux(demux_targets):
                    if self._stop_event.is_set():
                        break

                    if self._seek_event.is_set():
                        seek_triggered = True
                        break

                    while self._pause_event.is_set() and not self._stop_event.is_set():
                        if self._seek_event.is_set():
                            seek_triggered = True
                            break
                        time.sleep(0.02)
                    if seek_triggered or self._stop_event.is_set():
                        break

                    if packet.dts is None and packet.pts is None:
                        continue

                    try:
                        frames = packet.decode()
                    except Exception:
                        continue

                    for frame in frames:
                        if self._stop_event.is_set() or self._seek_event.is_set():
                            seek_triggered = self._seek_event.is_set()
                            break

                        frame_time = float(frame.time) if frame.time is not None else None

                        if packet.stream == audio_stream and resampler is not None:
                            if self._base_pts is None and frame_time is not None:
                                self._base_pts = frame_time
                                self._wall_start = time.monotonic()

                            while (
                                self._audio_queued_bytes > int(AUDIO_BYTES_PER_SEC * 0.75)
                                and not self._stop_event.is_set()
                                and not self._seek_event.is_set()
                            ):
                                if self._pause_event.is_set():
                                    time.sleep(0.02)
                                else:
                                    time.sleep(0.01)

                            resampled = resampler.resample(frame)
                            if not isinstance(resampled, list):
                                resampled = [resampled]
                            for af in resampled:
                                pcm = af.to_ndarray().tobytes()
                                with self._audio_lock:
                                    self._audio_queue.append(pcm)
                                    self._audio_queued_bytes += len(pcm)

                            if video_stream is None:
                                now_t = time.monotonic()
                                if now_t - last_pos_emit >= 0.2:
                                    last_pos_emit = now_t
                                    self.position_changed.emit(
                                        self._get_playback_clock(True), self._duration
                                    )

                        elif packet.stream == video_stream:
                            if self._base_pts is None and frame_time is not None:
                                self._base_pts = frame_time
                                self._wall_start = time.monotonic()

                            has_audio = audio_stream is not None
                            if frame_time is not None:
                                clock = self._get_playback_clock(has_audio)
                                diff = frame_time - clock

                                if diff < -0.18:
                                    continue

                                while diff > 0.006 and not self._stop_event.is_set() and not self._seek_event.is_set():
                                    if self._pause_event.is_set():
                                        time.sleep(0.02)
                                        continue
                                    time.sleep(min(0.015, diff))
                                    diff = frame_time - self._get_playback_clock(has_audio)
                                    if diff > 1.5:
                                        break

                            if self._stop_event.is_set() or self._seek_event.is_set():
                                seek_triggered = self._seek_event.is_set()
                                break

                            rgb = frame.to_ndarray(format="rgb24")
                            h, w, ch = rgb.shape
                            qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
                            self.frame_ready.emit(qimg)

                            now_t = time.monotonic()
                            if now_t - last_pos_emit >= 0.2:
                                last_pos_emit = now_t
                                pos = frame_time if frame_time is not None else self._get_playback_clock(has_audio)
                                self.position_changed.emit(pos, self._duration)

                if not seek_triggered:
                    while self._audio_queued_bytes > 0 and not self._stop_event.is_set() and not self._seek_event.is_set():
                        time.sleep(0.03)
                    if not self._seek_event.is_set():
                        break

        except Exception as exc:
            if not self._stop_event.is_set():
                self.error_occurred.emit(f"Error pemutaran media: {exc}")
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
            try:
                remote_file.close()
            except Exception:
                pass
            if not self._stop_event.is_set():
                self.state_changed.emit("stopped")

    def toggle_pause(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            return
        if self._pause_event.is_set():
            self._pause_event.clear()
            if self._pause_started_at > 0:
                self._paused_wall_accum += time.monotonic() - self._pause_started_at
                self._pause_started_at = 0.0
            if self._audio_sink is not None:
                try:
                    self._audio_sink.resume()
                except Exception:
                    pass
            self.state_changed.emit("playing")
        else:
            self._pause_event.set()
            self._pause_started_at = time.monotonic()
            if self._audio_sink is not None:
                try:
                    self._audio_sink.suspend()
                except Exception:
                    pass
            self.state_changed.emit("paused")

    def seek(self, target_seconds: float) -> None:
        if self._worker is None or not self._worker.is_alive():
            return
        self._seek_target = max(0.0, target_seconds)
        self._seek_event.set()

    def set_volume(self, value_0_to_1: float) -> None:
        self._volume = max(0.0, min(1.0, value_0_to_1))
        if self._audio_sink is not None:
            try:
                self._audio_sink.setVolume(0.0 if self._muted else self._volume)
            except Exception:
                pass

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if self._audio_sink is not None:
            try:
                self._audio_sink.setVolume(0.0 if self._muted else self._volume)
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        self._pause_event.clear()
        self._seek_event.clear()
        if self._remote_file is not None:
            try:
                self._remote_file.close()
            except Exception:
                pass
            self._remote_file = None
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.5)
        self._worker = None
        self._cleanup_audio_sink()
        self.telemetry = None
        self.state_changed.emit("idle")
