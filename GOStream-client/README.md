# GOStream-client (Aplikasi Client Streaming LAN)

**GOStream-client** adalah aplikasi **Client** mandiri bergaya **Jellyfin** (proyek terpisah dari `GoStream-server`) untuk terhubung ke `GoStream-server` melalui jaringan Local Area Network (LAN) menggunakan **Socket Programming murni (TCP & UDP)** tanpa REST API atau web framework.

## Fitur Utama
- **UDP LAN Auto-Discovery (Port 50000):** Memindai jaringan LAN otomatis via UDP Broadcast untuk menemukan `GoStream-server`, atau koneksi manual menggunakan IP Address Server.
- **Katalog Media bergaya Jellyfin:** Grid kartu poster thumbnail, filter Video / Musik, dan pencarian judul.
- **Progressive Streaming & Seek Instan:** Memutar video/audio langsung melalui raw **TCP** (`SOCK_STREAM`) atau **UDP** (`SOCK_DGRAM` Pure / UDP+NACK) tanpa download file penuh.
- **Live Socket Telemetry:** Memantau throughput (Mbps), latency RTT (ms), cache hit rate, packet loss %, out-of-order, dan retransmit saat menonton.
- **Tab Benchmark TCP vs UDP:** Menguji perbandingan TCP vs UDP Pure vs UDP+NACK lengkap dengan validasi integritas **SHA-256** dan tombol **Export CSV** untuk laporan BAB IV.

## Cara Menjalankan di PC Client (Windows)
1. Install Python 3.10–3.13 (centang **Add Python to PATH**).
2. Double-click **`install_dependencies.bat`**.
3. Pastikan IP Static LAN pada adapter Ethernet PC Client berada pada subnet yang sama dengan PC Server (misalnya Client `192.168.10.2`, Server `192.168.10.1`, Subnet Mask `255.255.255.0`).
4. Double-click **`run_client.bat`**.
5. Klik **`🔍 Scan Jaringan LAN`** atau masukkan IP Server (`192.168.10.1`) lalu klik **`Hubungkan`**.

## Opsional: Compile Menjadi EXE Standalone
Jalankan **`build_client_exe.bat`** untuk menghasilkan `dist\GOStreamClient.exe`.

## Filter Wireshark (Dokumentasi Laporan)
```text
tcp.port == 50001 || udp.port == 50000 || udp.port == 50002
```

## Struktur Proyek
```text
GOStream-client/
├── main.py                   # Entry point GUI Desktop GOStream Client
├── src/
│   ├── protocol.py           # Protokol biner kustom GSTR (TCP) & GSDT (UDP)
│   ├── socket_client.py      # Socket Client, UDP Scanner, RemoteMediaFile, Benchmark
│   ├── media_player.py       # Engine pemutar Video & Audio (PyAV + QAudioSink)
│   └── styles.py             # Tema gelap ala Jellyfin (Qt Stylesheet)
├── requirements.txt
├── install_dependencies.bat
├── run_client.bat
├── build_client_exe.bat
└── README.md
```
