# GoStream-server (Aplikasi Server Streaming LAN)

**GoStream-server** adalah aplikasi **Server** mandiri (proyek terpisah dari `GOStream-client`) untuk menyajikan koleksi video dan audio lokal melalui jaringan Local Area Network (LAN) menggunakan **Socket Programming murni (TCP & UDP)** tanpa REST API atau framework web.

## Arsitektur Port Socket
- **UDP 50000** (`SOCK_DGRAM`): Listener Broadcast LAN Auto-Discovery (`GOSTREAM_DISCOVER_V1`).
- **TCP 50001** (`SOCK_STREAM`): Multi-threaded Server untuk Handshake, Katalog Media, Thumbnail, Control, dan Reliable Streaming (`GSTR` binary framing).
- **UDP 50002** (`SOCK_DGRAM`): Datagram Media Streamer (`GSRQ`/`GSDT` MTU-safe `<= 1350 byte`) + dukungan NACK recovery (`GSNK`).

## Cara Menjalankan di PC Server (Windows)
1. Install Python 3.10–3.13 (centang **Add Python to PATH**).
2. Double-click **`install_dependencies.bat`**.
3. Klik kanan **`setup_firewall_windows.bat`** -> **Run as administrator** agar Windows Firewall mengizinkan port TCP 50001 dan UDP 50000/50002.
4. Atur IP Static LAN pada adapter Ethernet PC Server (misalnya IP `192.168.10.1`, Subnet Mask `255.255.255.0`).
5. Double-click **`run_server.bat`**.
6. Pilih folder media Anda (atau klik **`+ Buat Video Sampel`** untuk membuat file MP4 demo), pilih IP LAN / `0.0.0.0`, lalu klik **`▶ Start Server`**.

## Opsional: Compile Menjadi EXE Standalone
Jalankan **`build_server_exe.bat`** untuk menghasilkan `dist\GoStreamServer.exe`.

## Struktur Proyek
```text
GoStream-server/
├── main.py                       # Entry point GUI Desktop GoStream Server
├── src/
│   ├── protocol.py               # Protokol biner kustom GSTR (TCP) & GSDT (UDP)
│   ├── socket_server.py          # Multi-threaded TCP + UDP Stream + UDP Discovery
│   ├── media_scanner.py          # Pemindai media, metadata & thumbnail PyAV
│   ├── generate_sample_video.py  # Pembuat video sampel MP4 (H.264 + AAC)
│   └── styles.py                 # Tema gelap Qt Stylesheet
├── requirements.txt
├── install_dependencies.bat
├── setup_firewall_windows.bat
├── run_server.bat
├── build_server_exe.bat
└── README.md
```
