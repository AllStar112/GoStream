"""
Generator Video Sampel MP4 (Video H.264 + Audio AAC) menggunakan PyAV & NumPy.
"""

from __future__ import annotations

import math
import os
import sys
from fractions import Fraction


def create_sample_mp4(output_path: str, duration_sec: int = 10, fps: int = 30) -> str:
    import av
    import numpy as np

    width, height = 640, 360
    sample_rate = 48000

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    container = av.open(output_path, mode="w")

    v_stream = container.add_stream("libx264", rate=fps)
    v_stream.width = width
    v_stream.height = height
    v_stream.pix_fmt = "yuv420p"

    a_stream = container.add_stream("aac", rate=sample_rate)
    a_stream.layout = "stereo"

    y_grid, x_grid = np.mgrid[0:height, 0:width].astype(np.float32)
    total_frames = duration_sec * fps
    for i in range(total_frames):
        t = i / fps
        img = np.zeros((height, width, 3), dtype=np.uint8)
        img[:, :, 0] = np.clip(30 + 35 * np.sin(x_grid / 90.0 + t * 2.0), 0, 255).astype(np.uint8)
        img[:, :, 1] = np.clip(24 + 35 * np.cos(y_grid / 70.0 + t * 1.5), 0, 255).astype(np.uint8)
        img[:, :, 2] = np.clip(75 + 55 * np.sin((x_grid + y_grid) / 140.0 - t * 2.2), 0, 255).astype(np.uint8)

        bx = int((width - 90) * (0.5 + 0.45 * math.sin(t * 2.2)))
        by = int((height - 90) * (0.5 + 0.42 * math.cos(t * 1.7)))
        img[by : by + 80, bx : bx + 80] = [138, 108, 255]
        img[by + 12 : by + 68, bx + 12 : bx + 68] = [92, 225, 230]

        prog_w = int((i / max(1, total_frames - 1)) * (width - 40))
        img[height - 26 : height - 14, 20 : width - 20] = [38, 42, 60]
        img[height - 26 : height - 14, 20 : 20 + prog_w] = [124, 92, 255]

        frame = av.VideoFrame.from_ndarray(img, format="rgb24")
        for packet in v_stream.encode(frame):
            container.mux(packet)

    for packet in v_stream.encode():
        container.mux(packet)

    freqs = [261.63, 329.63, 392.00, 523.25]
    samples_per_frame = 1024
    total_samples = duration_sec * sample_rate
    idx = 0
    while idx < total_samples:
        n = min(samples_per_frame, total_samples - idx)
        t_arr = (np.arange(idx, idx + n, dtype=np.float32)) / sample_rate
        note_freq = freqs[int(t_arr[0] * 2) % len(freqs)]
        wave = 0.18 * np.sin(2.0 * np.pi * note_freq * t_arr) + 0.08 * np.sin(2.0 * np.pi * (note_freq * 1.5) * t_arr)
        stereo = np.vstack([wave, wave]).astype(np.float32)

        a_frame = av.AudioFrame.from_ndarray(stereo, format="fltp", layout="stereo")
        a_frame.sample_rate = sample_rate
        a_frame.pts = idx
        a_frame.time_base = Fraction(1, sample_rate)
        for packet in a_stream.encode(a_frame):
            container.mux(packet)
        idx += n

    for packet in a_stream.encode():
        container.mux(packet)

    container.close()
    return output_path


if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else os.path.join("media_library", "GOStream_Demo_Sample.mp4")
    out = create_sample_mp4(dest, duration_sec=10)
    print(f"Video sampel berhasil dibuat: {out}")
