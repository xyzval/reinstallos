# Reinstall OS - by xyzval

Script dan Telegram Bot untuk reinstall VPS dua arah—**Linux ↔ Windows**—secara otomatis, dengan SSH 22/22022 atau port tersimpan seperti 443 untuk UpCloud trial, serta RDP 3389 tetap tersedia setelah instalasi.

---

## ⚡ Install 1-Klik (Recommended)

Cukup jalankan **1 command** ini di VPS/server yang akan menjalankan bot:

```bash
bash <(curl -sL https://raw.githubusercontent.com/xyzval/reinstallos/main/install.sh)
```

**Itu saja!** Bot langsung aktif 24/7, auto-restart jika crash. 🚀

> **Catatan:** Jalankan sebagai root. Jika belum root, gunakan:
> ```bash
> sudo bash <(curl -sL https://raw.githubusercontent.com/xyzval/reinstallos/main/install.sh)
> ```

> 💡 **Link di atas tidak bisa / error `curl: (35)` / SSL?** Itu karena host
> `raw.githubusercontent.com` sering diblokir atau tidak bisa diakses dari
> jaringan Indonesia. **Reponya normal** — cukup gunakan salah satu cara
> cadangan di bawah 👇

### Apa yang dilakukan installer:
- ✅ Install semua dependencies otomatis (Python, pip, git, dll)
- ✅ Download bot dari GitHub ke `/opt/reinstallos`
- ✅ Buat virtual environment Python
- ✅ Minta Bot Token (dari @BotFather)
- ✅ Minta Telegram User ID owner (wajib)
- ✅ Setup service systemd (bot jalan 24/7 non-stop)
- ✅ Auto-restart jika bot crash (delay 5 detik)
- ✅ Auto-start saat VPS/server reboot
- ✅ Langsung aktif setelah install

---

## 📖 Cara Penggunaan Lengkap

### Step 1: Siapkan Bot Telegram

Sebelum install, kamu perlu membuat bot di Telegram:

1. Buka Telegram, cari **@BotFather**
2. Kirim `/newbot`
3. Masukkan nama bot (contoh: `ReinstallOS Bot`)
4. Masukkan username bot (contoh: `reinstallos_bot`)
5. **Simpan token** yang diberikan (format: `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`)

> 💡 **Tips:** Untuk mendapatkan Telegram User ID kamu, chat ke **@userinfobot** dan kirim `/start`

### Step 2: Siapkan VPS/Server untuk Menjalankan Bot

Kamu butuh 1 VPS/server kecil yang akan menjalankan bot 24/7.
Bisa pakai VPS murah (RAM 512MB cukup) atau server yang sudah ada.

**Syarat minimal:**
- OS: Ubuntu/Debian/CentOS/AlmaLinux/Rocky/Fedora
- RAM: 512 MB+
- Python 3.8+ (akan di-install otomatis)
- Koneksi internet (akses ke Telegram API)

### Step 3: Install Bot (1 Klik!)

Login ke VPS via SSH, lalu jalankan:

```bash
bash <(curl -sL https://raw.githubusercontent.com/xyzval/reinstallos/main/install.sh)
```

Installer akan bertanya:
```
1. Bot Token: [paste token dari BotFather]
2. Telegram Owner ID: [isi Telegram User ID owner, wajib]
```

Setelah itu bot langsung jalan! ✅

### Step 4: Gunakan Bot di Telegram

1. Buka Telegram → cari bot kamu
2. Kirim `/start`
3. Klik **➕ Tambah VPS Baru**
4. Kirim detail VPS target dengan format:
   ```
   ip:port@user:password
   ```
   Contoh:
   ```
   104.207.77.243:22@root:MyPassword123
   ```
5. Bot akan menyimpan VPS dan menampilkan menu aksi

### Step 5: Reinstall OS

1. Pilih VPS dari daftar
2. Klik **🔄 REINSTALL OS**
3. Pilih kategori: **WINDOWS** atau **LINUX**
4. Pilih versi OS yang diinginkan
5. Pilih bahasa (untuk Windows)
6. Klik **✅ YA, INSTALL!** untuk konfirmasi
7. Bot membuat background job dan langsung mengembalikan kontrol; Anda boleh memilih VPS lain dan memulai reinstall berikutnya
8. Pantau semua progress dari tombol **📋 Reinstall Jobs** atau perintah `/jobs`
9. Bot akan memberi notifikasi saat job selesai atau gagal

### Step 6: Login ke VPS Setelah Reinstall

**Windows:**
```
SSH utama:    gunakan port terverifikasi yang ditampilkan bot (22/22022/443)
Contoh:       ssh -p 443 Administrator@IP_VPS
RDP:          IP_VPS:3389
User:         Administrator
Pass:         digicore
```

**Linux:**
```
SSH utama:    gunakan port terverifikasi yang ditampilkan bot (22/22022/443)
Contoh:       ssh -p 443 root@IP_VPS
User:         root
Pass:         Digicore@1
```

---

## 🎯 Fitur Lengkap

| Fitur | Keterangan |
|---|---|
| Multi-VPS per User | Setiap user hanya melihat dan mengelola VPS miliknya sendiri |
| Owner & User | Owner menambah, menonaktifkan, dan mencabut akses user |
| Masa Berlaku User | Pilihan 1/7/30 hari, manual 1–3650 hari, atau permanen; akses otomatis ditolak saat kedaluwarsa |
| Reinstall OS Dua Arah | Linux → Windows/Linux dan Windows → Windows/Debian/Ubuntu dari menu yang sama |
| Deteksi OS Otomatis | Mencoba port SSH yang tersimpan terlebih dahulu, lalu 22, 22022, dan fallback 443; memakai Bash pada Linux dan PowerShell/CMD pada Windows |
| Bootstrap UpCloud Otomatis | `/bootstrapkey` membuat key Ed25519 terisolasi per user dan cloud-init siap tempel; Wizard mengubah akses key-only menjadi login password tanpa SSH manual |
| Windows Remote Access | OpenSSH mempertahankan 22, 22022, dan port khusus yang tersimpan (misalnya 443), dengan RDP tetap aktif di 3389 |
| Password Final Windows | Kredensial image hanya dipakai saat bootstrap, lalu password `Administrator` dirotasi ke `digicore` dan diuji ulang melalui salah satu endpoint SSH yang benar-benar dapat diautentikasi |
| Branding Windows ITIL | Finalizer menghapus branding Teddysun yang terlihat pada OEM info, wallpaper, lock-screen policy, dan shortcut; lalu menetapkan owner/manufacturer `ITIL` dengan backup rollback |
| Chrome untuk LTSC 2024 | Khusus Windows 11 Enterprise LTSC 2024, bot mengunduh MSI Enterprise x64 resmi Google secara paralel dengan finalisasi, memvalidasi tanda tangan Google, memasang secara silent, dan mewajibkan verifikasi versi |
| Ekspansi Disk Otomatis | Partisi C Windows dan filesystem root Linux otomatis diperbesar ke kapasitas maksimum yang aman sebelum instalasi dinyatakan selesai |
| Windows Selalu Aktif | Finalizer menonaktifkan timeout sleep dan hibernate untuk daya AC/DC, lalu memverifikasi semua nilai efektif `0` sebelum job dinyatakan selesai |
| Background Reinstall Jobs | VPS berbeda berjalan bersamaan; saat slot penuh job masuk antrean otomatis dan tetap persisten setelah restart |
| Detail Jobs & Akses | Status/tahap/waktu/verifikasi ditampilkan rapi; akses final hanya dibuka setelah konfirmasi dan hanya untuk pemilik job terbaru |
| SSH Command | Kirim command Bash (Linux) atau PowerShell (Windows) langsung dari Telegram |
| VPS Info | Lihat RAM, CPU, Disk, Uptime pada Linux maupun Windows |
| Reboot | Restart VPS Linux maupun Windows dari Telegram |
| Status Check | Tombol Status dan `/ping` mengecek ICMP, SSH 22, SSH 22022, port SSH tersimpan seperti 443, dan RDP 3389 |
| Open All Port | Buka firewall OS dengan konfirmasi 2 tahap, backup, dan verifikasi |
| Edit Port | Tambah port SSH, pertahankan port lama, validasi, tes koneksi, dan rollback otomatis |
| Edit Password | Ganti password `root` di Linux atau `Administrator` di Windows melalui SSH |
| Auto-fix Linux | Linux otomatis memasang `curl` + CA certificates, mengaktifkan root, dan mempertahankan SSH 22, 22022, serta port khusus tersimpan |
| Loading UI | Tampilan klasik SSH/download/run/install/final-check dalam satu pesan, didukung Jobs persisten |
| Tombol Tahan Restart | Tombol menu/VPS/aksi dapat memulihkan sesi lama tanpa mewajibkan `/start` |
| Verifikasi Hasil | Linux/Windows wajib cocok OS-nya dan berhasil login pada minimal satu endpoint SSH; Windows juga memverifikasi RDP aktif dari dalam guest |
| Keamanan | Password auto-dihapus dari chat |

---

## 👥 Sistem Owner dan User

- `OWNER_ID` disimpan di `.env` dan memiliki akses owner permanen.
- Tombol **👥 Kelola User** hanya muncul kepada owner.
- Owner dapat menambah user menggunakan Telegram User ID dan nama opsional.
- Saat menambah user, owner memilih masa berlaku 1 hari, 7 hari, 30 hari, manual 1–3650 hari, atau permanen.
- Setelah kedaluwarsa, seluruh command, pesan, dan tombol user otomatis ditolak.
- Owner dapat melihat detail, memperpanjang dengan preset/manual, atau menjadikan akses permanen.
- User aktif dapat menambah VPS sendiri; daftar VPS dipisahkan berdasarkan Telegram User ID.
- User tidak dapat melihat atau mengendalikan VPS milik user lain maupun milik owner.
- Owner dapat menonaktifkan atau mencabut akses tanpa menghapus data VPS user.
- Semua command, pesan, dan callback melewati pemeriksaan izin di sisi server.
- Daftar dan detail reinstall job juga dipisahkan berdasarkan Telegram User ID; user tidak dapat membuka job milik user lain.

Alur owner:

```text
/start → 👥 Kelola User → ➕ Tambah User
```

Format penambahan user:

```text
123456789 Nama User
```

User yang belum mendapat akses akan melihat Telegram ID miliknya untuk dikirim kepada owner.

---

## 🤖 Perintah Bot

| Perintah | Fungsi | Contoh |
|---|---|---|
| `/start` | Buka menu VPS | `/start` |
| `/jobs` | Daftar dan progress reinstall job milik sendiri | `/jobs` |
| `/info` | Info sistem VPS aktif | `/info` |
| `/ssh CMD` | Jalankan command SSH | `/ssh uptime` |
| `/reboot` | Reboot VPS aktif | `/reboot` |
| `/status` | Cek VPS online/offline | `/status` |
| `/update` | Tarik versi terbaru dari GitHub + restart | `/update` atau `/update force` |
| `/version` | Cek commit bot yang sedang jalan | `/version` |
| `/help` | Tampilkan bantuan | `/help` |

### Contoh Penggunaan SSH:
```
/ssh uptime          → Cek berapa lama VPS nyala
/ssh df -h           → Cek penggunaan disk
/ssh free -m         → Cek RAM
/ssh whoami          → Cek user aktif
/ssh cat /etc/os-release  → Cek versi OS
```

---

## 📦 Metode Install Lainnya

### Metode 2: Setup Manual (tanpa installer)

1. Buat bot di Telegram via [@BotFather](https://t.me/BotFather), dapatkan token
2. Clone repo ini:
   ```bash
   git clone https://github.com/xyzval/reinstallos.git
   cd reinstallos
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Buat file `.env`:
   ```bash
   cp .env.example .env
   nano .env
   ```
   Isi `BOT_TOKEN` dengan token dari BotFather. Batas opsional: `MAX_ACTIVE_REINSTALL_JOBS` (default 4), `MAX_ACTIVE_REINSTALL_JOBS_PER_USER` (default 3), dan `MAX_QUEUED_REINSTALL_JOBS` (default 20).

5. Jalankan bot:
   ```bash
   python3 bot.py
   ```

### Metode 3: Reinstall OS Langsung (tanpa bot)

Jalankan langsung di VPS yang mau di-reinstall:

```bash
wget -O reinstall.sh https://raw.githubusercontent.com/xyzval/reinstallos/main/reinstall.sh && chmod +x reinstall.sh && bash reinstall.sh
```

Jika `raw.githubusercontent.com` diblokir di jaringanmu, gunakan CDN mirror:
```bash
wget -O reinstall.sh https://cdn.jsdelivr.net/gh/xyzval/reinstallos@main/reinstall.sh && chmod +x reinstall.sh && bash reinstall.sh
```

Pilih nomor OS dari menu, selesai!

---

## 🖥️ OS yang Tersedia

### Windows

| OS | Login Default |
|---|---|
| Windows 10 | akun acak 6 karakter / digicore |
| Windows 11 | akun acak 6 karakter / digicore |
| Windows 11 Enterprise LTSC 2024 (24H2) | akun acak 6 karakter / digicore |
| Windows Server 2012 R2 | akun acak 6 karakter / digicore |
| Windows Server 2016 | akun acak 6 karakter / digicore |
| Windows Server 2019 | akun acak 6 karakter / digicore |
| Windows Server 2022 | akun acak 6 karakter / digicore |

Bot membuat satu username Windows enam karakter yang mudah dibaca untuk setiap
VPS (tanpa `I`, `O`, `0`, atau `1`), menyimpannya sebelum job diluncurkan, dan
memakainya kembali pada reinstall berikutnya. Finalizer membuat akun tersebut,
memberinya hak Administrator dan Remote Desktop Users, lalu memverifikasi login
SSH baru. Akun built-in SID-500 `Administrator` hanya dinonaktifkan setelah
verifikasi itu berhasil; jika pembuatan atau autentikasi akun baru gagal, akun
bootstrap tetap aktif agar VPS tidak terkunci. Job lama tanpa metadata username
acak tetap memakai jalur `Administrator` lama agar recovery kompatibel.

Semua pilihan Windows memakai pinned DD image BIOS/MBR dari Teddysun sesuai
bahasa yang dipilih, lalu bot menyuntikkan OpenSSH final sebelum reboot. Jalur
ini menghindari pencarian ISO otomatis yang lambat atau macet. Windows 11
Enterprise LTSC 2024 memakai build 26100.1742 dan tersedia dalam English,
Chinese, serta Japanese. URL dan header XZ ketiga image sudah divalidasi secara
non-destruktif; image LTSC baru belum dijalankan pada VPS disposable. Referensi
image dan checksum publik tersedia di
[Teddysun](https://teddysun.com/738.html); varian English BIOS/MBR memiliki
SHA-1 `ea3f5a508d22b1c2d3dd62660a5c523b0db682c1`.

Windows 10, Windows 11 lama, serta Server 2012 R2, 2016, 2019, dan 2022 sudah
terverifikasi end-to-end sampai kembali ke Debian 12. Image tidak aktif secara
otomatis; gunakan product key Windows yang sah bila diperlukan.

Pada finalisasi seluruh versi Windows, bot membuat backup branding awal di
`C:\ProgramData\ReinstallOS\branding-before-ITIL.json`, menetapkan OEM
manufacturer/registered owner menjadi `ITIL`, mengembalikan wallpaper ke bawaan
Windows, dan menghapus shortcut atau lock-screen policy yang bernama Teddysun.
Bot tidak mengubah bootloader, driver, file sistem, atau mekanisme aktivasi.
Job hanya dinyatakan selesai setelah branding ITIL ikut terverifikasi.
Finalizer juga menetapkan timeout standby dan hibernate AC/DC menjadi `0`
(`Never`) pada power scheme aktif. Nilai efektif dibaca kembali melalui
`powercfg`; jika salah satu nilai bukan `0`, job tidak dilaporkan berhasil.

Khusus pilihan `Windows 11 Enterprise LTSC 2024 (24H2)`, finalizer mengunduh
MSI Chrome Enterprise 64-bit dari URL resmi Google sejak awal pemeriksaan agar
transfer tumpang tindih dengan ekspansi disk, branding, dan finalisasi lain.
Sebelum instalasi machine-wide secara silent, tanda tangan Authenticode wajib
valid dengan signer `Google LLC`. Bot kemudian memverifikasi `chrome.exe` dan
versinya serta membuat shortcut publik `Google Chrome.lnk`. Kegagalan pada
langkah ini menahan job agar tidak salah dilaporkan berhasil. Pilihan Windows
lama tidak menjalankan instalasi Chrome ini.

Untuk uji mirror regional LTSC English, isi
`WINDOWS_11_LTSC_EN_MIRROR_URL` di `.env`. Sebelum job diluncurkan bot melakukan
HEAD check dan memastikan ukuran image tepat `3742061012` byte. Jika mirror
tidak siap atau ukurannya salah, bot otomatis kembali memakai URL Teddysun.
Bahasa Chinese dan Japanese tetap selalu memakai origin Teddysun.

**Login melalui port SSH yang terverifikasi (22, 22022, atau port tersimpan seperti 443), atau RDP 3389.**

> `digicore` adalah password sederhana sesuai konfigurasi yang diminta. Jika sebuah Windows Server menolak password huruf kecil, bot melonggarkan kebijakan kompleksitas lokal sebelum mencoba kembali. Batasi akses RDP/SSH menggunakan firewall provider bila VPS berada di internet publik.

### Linux

| OS | Login Default |
|---|---|
| Debian 11, 12 | root / Digicore@1 |
| Ubuntu 20.04, 22.04 | root / Digicore@1 |
| CentOS 9 Stream | root / Digicore@1 |
| AlmaLinux 9 | root / Digicore@1 |

**Login melalui port SSH yang terverifikasi: 22, 22022, atau port tersimpan seperti 443.**

### UpCloud trial: onboarding otomatis melalui SSH 443

VPS UpCloud yang benar-benar baru tetap memerlukan **cloud-init saat deployment**. Ini adalah langkah bootstrap dari sisi provider agar bot dapat menjangkaunya untuk pertama kali; tidak ada bot yang dapat membuka port pada mesin yang belum bisa diakses.

Alur tanpa login SSH manual:

1. User yang sudah diotorisasi mengirim `/bootstrapkey` ke bot.
2. Bot membuat satu key Ed25519 khusus untuk Telegram user tersebut dan mengirim cloud-init siap tempel. Salin seluruh blok mulai `#cloud-config` ke bagian **Initialization script / User data** saat membuat VPS UpCloud.
3. Tunggu VPS dan cloud-init selesai boot.
4. Buka `/start` → **Tambah VPS Baru** → **Wizard Cepat**.
5. Isi IP VPS, pilih port **443 (UpCloud)**, pilih user **root**, lalu tekan **Gunakan Bootstrap Key**.
6. Bot login dengan private key, menetapkan password Linux `Digicore@1`, mengaktifkan password SSH, mempertahankan key sebagai fallback, memverifikasi login password, lalu menyimpan VPS.

Alternatif format langsung untuk satu VPS:

```text
IP_VPS:443@root:KEY
```

Private key tidak pernah dikirim ke Telegram. Key disimpan di server bot dengan permission owner-only dan dipisahkan per Telegram user. Bulk import sengaja tidak menerima marker `KEY`, sehingga setiap bootstrap harus diverifikasi satu per satu.

Setelah onboarding, bot mencoba port tersimpan terlebih dahulu lalu 22/22022, mempertahankan port 443 setelah reinstall Windows/Linux, dan menerima verifikasi final hanya dari endpoint SSH yang benar-benar dapat diautentikasi. RDP tetap diaktifkan dan diverifikasi dari dalam Windows walaupun koneksi 3389 dari VPS bot diblokir provider.

Untuk VPS Windows yang sudah selesai direinstall, format akses tetap seperti berikut:

```text
213.163.203.80:443@Administrator:digicore
```

Port 443 tidak dapat digunakan bersamaan oleh OpenSSH dan web server HTTPS pada IP yang sama. Gunakan fallback ini hanya ketika diperlukan, atau tempatkan bot pada provider non-trial.

---

## ⚙️ Persyaratan

### VPS Target (yang mau di-reinstall)
| Syarat | Keterangan |
|---|---|
| Virtualisasi | KVM, XEN, Hyper-V (BUKAN OpenVZ/LXC) |
| RAM minimal | 512 MB (Server), 1 GB (Windows 10/11) |
| Disk minimal | 25 GB (Windows), 5 GB (Linux) |
| Akses SSH | Harus bisa SSH ke VPS |

### Server Bot (tempat bot jalan 24/7)
| Syarat | Keterangan |
|---|---|
| OS | Ubuntu/Debian/CentOS/RHEL/Rocky/Alma/Fedora |
| RAM | 512 MB+ (cukup ringan) |
| Python | 3.8+ (auto-install oleh installer) |
| Network | Akses ke Telegram API dan VPS target |

---

## 🔧 Manajemen Bot

Setelah install, gunakan perintah ini untuk mengelola bot:

```bash
# Cek status bot (running/stopped)
systemctl status reinstall-bot

# Restart bot
systemctl restart reinstall-bot

# Stop bot
systemctl stop reinstall-bot

# Start bot
systemctl start reinstall-bot

# Lihat log real-time
journalctl -u reinstall-bot -f

# Lihat 50 baris log terakhir
journalctl -u reinstall-bot -n 50

# Update bot ke versi terbaru
cd /opt/reinstallos && git pull && systemctl restart reinstall-bot

# Edit konfigurasi (ganti token/owner ID)
nano /opt/reinstallos/.env
systemctl restart reinstall-bot

# Uninstall bot
systemctl stop reinstall-bot
systemctl disable reinstall-bot
rm /etc/systemd/system/reinstall-bot.service
rm -rf /opt/reinstallos
systemctl daemon-reload
```

---

## 🔒 Keamanan

- Set `OWNER_ID` di `.env`; user lain hanya dapat ditambahkan oleh owner melalui bot
- Password VPS otomatis dihapus dari chat setelah dikirim
- Jangan share bot token ke siapapun
- File `.env`, `authorized_users.json`, `vps_data.json`, dan `reinstall_jobs.json` hanya bisa dibaca root (permission 600)
- `reinstall_jobs.json` hanya menyimpan metadata non-rahasia; password VPS tetap diambil dari bucket VPS milik user saat dibutuhkan
- Detail akses final memerlukan konfirmasi, hanya dapat dibuka pemilik job, dan hanya tersedia pada job terbaru VPS agar kredensial lama tidak menyesatkan
- Job untuk VPS yang sama ditolak selama job sebelumnya masih aktif; VPS berbeda dapat berjalan bersamaan dengan batas global/per-user
- Saat semua slot eksekusi penuh, job baru masuk antrean otomatis; antrean tetap dibatasi agar server bot terlindungi
- Linux hanya dinyatakan selesai setelah identitas OS, ekspansi aman filesystem root, ketersediaan `curl`, dan login `root` terverifikasi melalui port tersimpan, SSH 22, 22022, atau fallback 443
- Windows hanya dinyatakan selesai setelah identitas OS, password final `Administrator` terverifikasi pada minimal satu endpoint SSH, RDP 3389 aktif di guest, dan ekspansi aman partisi C terverifikasi
- OpenSSH Windows dibundel dari rilis resmi Microsoft Win32-OpenSSH yang dipin dan diverifikasi SHA-256; first boot tidak bergantung pada download OpenSSH
- Saat reinstall dimulai dari Windows, bootstrap Cygwin resmi versi 2.941 sudah dibundel di repository, dipin dengan SHA-256, dan diunggah lewat SFTP; job tidak bergantung pada akses langsung ke `cygwin.com` atau `certutil`
- Seluruh aset installer disiapkan dan diverifikasi sebelum status `launch_attempted` disimpan, sehingga kegagalan unduhan tidak lagi dilaporkan seolah peluncuran installer mungkin sudah terjadi
- `reinstall.sh`, `reinstall.bat`, `trans.sh`, dan download runtime terkait dipin ke satu commit upstream immutable; `SCRIPT_VERSION` wajib cocok sebelum peluncuran agar update branch `main` tidak memecahkan job aktif
- Selama OS sumber masih dapat diautentikasi, monitor membaca PID/Scheduled Task dan `exit.code`; installer yang berhenti dilaporkan segera dengan ringkasan aman, bukan menunggu timeout 90 menit
- Setelah verifikasi sukses, record VPS milik user itu saja diperbarui ke user/port/password target; Jobs tetap tidak menyimpan salinan password
- Installer target dijalankan detached. Setelah installer dimulai tidak ada tombol cancel yang mengklaim dapat membatalkan reinstall dengan aman
- Gunakan VPS terpisah untuk menjalankan bot (jangan di VPS yang sama yang mau di-reinstall)

---

## ❓ FAQ / Troubleshooting

### Link install `raw.githubusercontent.com` tidak bisa / error SSL (curl: 35)?

Penyebabnya jaringan (biasanya ISP Indonesia memblokir host `raw.githubusercontent.com`),
**bukan** karena repo rusak. Repo `xyzval/reinstallos` valid dan file `install.sh` ada.
Gunakan salah satu cara di bawah ini yang TIDAK lewat `raw.githubusercontent.com`:

**Cara A — Lewat CDN mirror (jsDelivr):**
```bash
bash <(curl -sL https://cdn.jsdelivr.net/gh/xyzval/reinstallos@main/install.sh)
```
Untuk yang belum root:
```bash
sudo bash <(curl -sL https://cdn.jsdelivr.net/gh/xyzval/reinstallos@main/install.sh)
```

**Cara B — Git clone + jalankan lokal (paling aman):**
```bash
git clone https://github.com/xyzval/reinstallos.git /opt/reinstallos
cd /opt/reinstallos && bash install.sh
```

**Cara C — Manual penuh (tanpa installer):**
```bash
git clone https://github.com/xyzval/reinstallos.git
cd reinstallos
pip install -r requirements.txt
cp .env.example .env
nano .env          # isi BOT_TOKEN
python3 bot.py
```

> Setelah itu, service systemd (`reinstall-bot`) tetap dibuat normal dan bot jalan 24/7.

### Bot tidak jalan setelah install?
```bash
journalctl -u reinstall-bot -n 30
```
Cek log untuk melihat error. Biasanya token salah.

### Bagaimana ganti Bot Token?
```bash
nano /opt/reinstallos/.env
# Edit BOT_TOKEN=token_baru_kamu
systemctl restart reinstall-bot
```

### Bot tiba-tiba mati?
Bot auto-restart dalam 5 detik jika crash. Cek status:
```bash
systemctl status reinstall-bot
```

### Install gagal di tengah jalan?
Jalankan ulang installer (ganti dengan CDN mirror jika `raw.githubusercontent.com` diblokir):
```bash
bash <(curl -sL https://raw.githubusercontent.com/xyzval/reinstallos/main/install.sh)
# atau:
bash <(curl -sL https://cdn.jsdelivr.net/gh/xyzval/reinstallos@main/install.sh)
```
Installer akan update yang sudah ada.

### VPS tidak online setelah reinstall?
- Tunggu 30 menit (Windows butuh lebih lama)
- Cek VNC console di panel VPS provider
- Pastikan VPS mendukung KVM (bukan OpenVZ)

### Bagaimana update bot?
Lewat Telegram: kirim `/update`. Cek versi yang jalan dengan `/version`.

Manual:
```bash
cd /opt/reinstallos && git pull && systemctl restart reinstall-bot
```

### `/update` bilang "Tidak ada perubahan baru" padahal fitur baru belum muncul?
Cek dulu versi yang benar-benar jalan:
```
/version
```
Kalau commit-nya sudah sama dengan GitHub, kodenya memang sudah terbaru — yang
belum berubah biasanya **tombol di pesan lama**. Inline keyboard Telegram menempel
pada pesan saat dikirim dan tidak ikut ter-update. Kirim `/start` untuk memuat menu baru.

Kalau masih janggal, paksa update:
```
/update force
```
Ini reset paksa ke `origin/main` lalu restart service, walau terlihat sudah terbaru.

Penyebab lain yang sekarang dilaporkan jelas oleh bot (dulu diam-diam dianggap
"sudah terbaru"): `git fetch` gagal karena internet/DNS VPS, folder bot bukan clone
git, `origin/main` tidak ada, atau file lokal termodifikasi.

---

## 📋 Deploy Manual (Systemd)

> **Catatan:** Jika sudah menggunakan install 1-klik di atas, bagian ini tidak perlu.

### Jalankan sebagai service (systemd):

```bash
sudo nano /etc/systemd/system/reinstall-bot.service
```

Isi:
```ini
[Unit]
Description=Reinstall OS Telegram Bot
After=network.target

[Service]
Type=simple
WorkingDirectory=/root/reinstallos
ExecStart=/usr/bin/python3 /root/reinstallos/bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Aktifkan:
```bash
sudo systemctl daemon-reload
sudo systemctl enable reinstall-bot
sudo systemctl start reinstall-bot
```

Cek status:
```bash
sudo systemctl status reinstall-bot
```

---

## 🙏 Credits

Script ini menggunakan:
- [leitbogioro/Tools](https://github.com/leitbogioro/Tools) - InstallNET.sh
- [bin456789/reinstall](https://github.com/bin456789/reinstall) - reinstall.sh

## License

MIT License
