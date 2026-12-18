"""
Media Library Scanner & Thumbnail Generator (PyAV + Qt)
-------------------------------------------------------
Memindai folder lokal pada GoStream Server untuk menemukan file video dan audio,
mengekstrak metadata (durasi, resolusi, codec, ukuran), serta membuat thumbnail
JPEG ringan untuk dikirim ke GOStream Client melalui TCP socket.
"""

from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".ts", ".flv"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"}
SUPPORTED_EXTS = VIDEO_EXTS | AUDIO_EXTS


@dataclass
class MediaItem:
    media_id: int
    title: str
    filename: str
    filepath: str
    media_type: str  # "video" or "audio"
    size: int
    duration: float = 0.0
    width: int = 0
    height: int = 0
    video_codec: str = ""
    audio_codec: str = ""
    ext: str = ""
    thumbnail_bytes: bytes = field(default=b"", repr=False)

    def to_metadata_dict(self) -> Dict:
        return {
            "media_id": self.media_id,
            "title": self.title,
            "filename": self.filename,
            "media_type": self.media_type,
            "size": self.size,
            "duration": round(self.duration, 2),
            "width": self.width,
            "height": self.height,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "ext": self.ext,
            "has_thumb": len(self.thumbnail_bytes) > 0,
        }


def _rgb_array_to_jpeg(rgb_array, target_w: int = 320, target_h: int = 180) -> bytes:
    """Konversi frame numpy RGB24 menjadi JPEG terkompresi menggunakan Qt."""
    try:
        from PySide6.QtCore import QBuffer, QIODevice, Qt
        from PySide6.QtGui import QImage

        h, w, ch = rgb_array.shape
        bytes_per_line = ch * w
        qimg = QImage(rgb_array.data, w, h, bytes_per_line, QImage.Format.Format_RGB888).copy()
        scaled = qimg.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - target_w) // 2)
        y = max(0, (scaled.height() - target_h) // 2)
        cropped = scaled.copy(x, y, min(target_w, scaled.width()), min(target_h, scaled.height()))

        qbuf = QBuffer()
        qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
        cropped.save(qbuf, "JPEG", 80)
        return bytes(qbuf.data())
    except Exception:
        return b""


def _make_audio_placeholder_jpeg(title: str, ext: str) -> bytes:
    """Membuat kartu thumbnail modern untuk file audio (MP3/FLAC/WAV)."""
    try:
        from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
        from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter

        w, h = 320, 180
        img = QImage(w, h, QImage.Format.Format_RGB888)
        painter = QPainter(img)
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor("#1D2448"))
        grad.setColorAt(1.0, QColor("#0F3B4C"))
        painter.fillRect(0, 0, w, h, grad)

        painter.setPen(QColor("#7CE8F0"))
        painter.setFont(QFont("Segoe UI", 36, QFont.Weight.Bold))
        painter.drawText(QRect(0, 22, w, 80), Qt.AlignmentFlag.AlignCenter, "♪")

        painter.setPen(QColor("#EAECEF"))
        painter.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        painter.drawText(QRect(16, 112, w - 32, 26), Qt.AlignmentFlag.AlignCenter, ext.upper().lstrip("."))

        painter.setPen(QColor("#9CB3C9"))
        painter.setFont(QFont("Segoe UI", 10))
        short_title = title if len(title) <= 32 else title[:29] + "..."
        painter.drawText(QRect(16, 140, w - 32, 26), Qt.AlignmentFlag.AlignCenter, short_title)
        painter.end()

        qbuf = QBuffer()
        qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(qbuf, "JPEG", 85)
        return bytes(qbuf.data())
    except Exception:
        return b""


def _probe_media_file(filepath: str, media_id: int) -> MediaItem:
    filename = os.path.basename(filepath)
    stem, ext = os.path.splitext(filename)
    ext_lower = ext.lower()
    media_type = "video" if ext_lower in VIDEO_EXTS else "audio"
    size = os.path.getsize(filepath)
    title = stem.replace("_", " ").replace(".", " ").strip() or filename

    item = MediaItem(
        media_id=media_id,
        title=title,
        filename=filename,
        filepath=filepath,
        media_type=media_type,
        size=size,
        ext=ext_lower,
    )

    try:
        import av

        with av.open(filepath) as container:
            if container.duration:
                item.duration = float(container.duration) / float(av.time_base)

            v_streams = [s for s in container.streams if s.type == "video"]
            a_streams = [s for s in container.streams if s.type == "audio"]

            if v_streams:
                vs = v_streams[0]
                item.width = int(vs.width or 0)
                item.height = int(vs.height or 0)
                item.video_codec = vs.codec_context.name if vs.codec_context else ""
                if item.duration <= 0 and vs.duration and vs.time_base:
                    item.duration = float(vs.duration * vs.time_base)

                try:
                    seek_sec = min(10.0, max(0.5, item.duration * 0.1)) if item.duration > 1.0 else 0.0
                    if seek_sec > 0:
                        container.seek(int(seek_sec * av.time_base), any_frame=False, backward=True)
                    for frame in container.decode(video=0):
                        rgb = frame.to_ndarray(format="rgb24")
                        item.thumbnail_bytes = _rgb_array_to_jpeg(rgb)
                        break
                except Exception:
                    pass

            if a_streams:
                as_ = a_streams[0]
                item.audio_codec = as_.codec_context.name if as_.codec_context else ""
                if item.duration <= 0 and as_.duration and as_.time_base:
                    item.duration = float(as_.duration * as_.time_base)

            if media_type == "audio" and not item.thumbnail_bytes:
                item.thumbnail_bytes = _make_audio_placeholder_jpeg(title, ext_lower)
    except Exception:
        if media_type == "audio":
            item.thumbnail_bytes = _make_audio_placeholder_jpeg(title, ext_lower)

    return item


class MediaLibrary:
    """Thread-safe katalog media untuk GoStream Server."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: Dict[int, MediaItem] = {}
        self.folder_path: str = ""

    def scan_folder(self, folder_path: str, progress_cb=None) -> List[MediaItem]:
        discovered: List[str] = []
        if os.path.isdir(folder_path):
            for root, _dirs, files in os.walk(folder_path):
                for fname in sorted(files):
                    ext = os.path.splitext(fname)[1].lower()
                    if ext in SUPPORTED_EXTS:
                        discovered.append(os.path.join(root, fname))

        new_items: Dict[int, MediaItem] = {}
        total = len(discovered)
        for idx, path in enumerate(discovered, start=1):
            item = _probe_media_file(path, media_id=idx)
            new_items[idx] = item
            if progress_cb:
                progress_cb(idx, total, item.filename)

        with self._lock:
            self.folder_path = folder_path
            self._items = new_items
            return list(self._items.values())

    def list_items(self) -> List[MediaItem]:
        with self._lock:
            return list(self._items.values())

    def list_metadata(self) -> List[Dict]:
        with self._lock:
            return [item.to_metadata_dict() for item in self._items.values()]

    def get_item(self, media_id: int) -> Optional[MediaItem]:
        with self._lock:
            return self._items.get(media_id)

    def read_chunk(self, media_id: int, offset: int, length: int) -> bytes:
        item = self.get_item(media_id)
        if item is None:
            raise FileNotFoundError(f"Media ID {media_id} tidak ditemukan.")
        if offset < 0 or offset >= item.size:
            return b""
        safe_len = min(max(0, length), item.size - offset, 2 * 1024 * 1024)
        with open(item.filepath, "rb") as f:
            f.seek(offset)
            return f.read(safe_len)

    def compute_prefix_sha256(self, media_id: int, max_bytes: int) -> Tuple[str, int]:
        """Hitung SHA-256 dari N byte pertama file media untuk uji integritas TCP vs UDP."""
        item = self.get_item(media_id)
        if item is None:
            raise FileNotFoundError(f"Media ID {media_id} tidak ditemukan.")
        target = min(max_bytes, item.size)
        h = hashlib.sha256()
        remaining = target
        with open(item.filepath, "rb") as f:
            while remaining > 0:
                buf = f.read(min(262144, remaining))
                if not buf:
                    break
                h.update(buf)
                remaining -= len(buf)
        return h.hexdigest(), target - remaining
