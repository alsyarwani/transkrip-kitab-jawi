# Transkrip Kitab Jawi — pipeline multi-agen untuk kitab kuning bermakna gandul

Mengubah scan halaman kitab kuning menjadi teks: **matan Arab berharakat**, **makna gandul Jawi
(Arab Melayu) tulisan tangan** di bawah tiap baris, dan **hasyiah di margin**, lengkap dengan
transliterasi Latin. Hasilnya Markdown dengan format tetap, per halaman dan gabungan per folder.

Dibuat dari pengalaman nyata mentranskripsi 94 halaman scan dalam satu malam memakai kuota gratis
promo Alibaba Cloud Model Studio. Repo ini mencatat **alur yang akhirnya berhasil** dan
**jebakan yang ditemui di jalan**, supaya Anda tidak perlu merancang dari nol.

> Hasilnya **draf untuk dikoreksi**, bukan transkripsi final. Matan cetak hampir selalu benar;
> gandul dan hasyiah tulisan tangan masih banyak bertanda `[?]`.

## Alur (yang berhasil)

```mermaid
flowchart LR
    A[Scan halaman] --> B["0. Tata letak<br/>(model menunjuk koordinat)"]
    B -->|Python memotong| C["1. Matan<br/>kotak saja"]
    B -->|Python memotong| D["2. Gandul<br/>tiap pita baris, 2 pembaca"]
    B -->|Python memotong| E["3. Margin<br/>diperbesar"]
    C -->|teks matan jadi panduan| D
    C & D & E --> F["4. Hakim<br/>+ gambar utuh"]
    F --> G["5. Latin<br/>(teks saja)"]
    G --> H[".md + .kalimat.md + .bacaan.json"]
    B -.gagal / sampul.-> I["Mode utuh<br/>1 pembaca"] --> F
```

| Tahap | Model | Kenapa model itu |
|---|---|---|
| 0. Tata letak | qwen4-max / kimi-k3.1-pro | Grounding akurat; keluarannya hanya JSON koordinat 0–1000 (±4 detik, token kecil) |
| 1. Matan | satu pembaca kuat | Matan cetak mudah; cukup sekali baca, hakim mengecek ulang |
| 2. Gandul | 2 pembaca (non-hakim) | Bagian tersulit; bacaan independen membuat perbedaan terlihat |
| 3. Margin | qwen4-max | Pada uji, satu-satunya yang membaca hasyiah dengan benar; model lain mengulang-ulang teks |
| 4. Hakim | qwen4-max (thinking) / kimi (tanpa thinking) | Bergilir menurut sisa kuota; melihat gambar utuh saat memutuskan |
| 5. Latin | deepseek-v4.1-flash (tanpa thinking) | Tugas teks murni, cepat dan murah |

Versi **kalimat** (`*.kalimat.md`) merangkai gandul yang dipisah ` | ` menjadi kalimat mengalir.
Dibuat dengan Python dari hasil yang sama, tanpa OCR ulang dan tanpa token.

## Angka nyata

| Versi | Token / halaman | Waktu / halaman | Catatan |
|---|---|---|---|
| v1: 3 model membaca halaman utuh + hakim | ±74.000 | ±7 menit | Matan banyak salah, gandul lemah |
| v2: potong per bagian, 3 pembaca di semua bagian | ±74.000 | ±2 menit | Akurasi naik jelas |
| **v3: potong + peran ramping (repo ini)** | **±29.000** | **±50 detik** | Akurasi setara v2 |

Kuota gratis 1 juta token per model kira-kira cukup untuk ±70 halaman, dengan qwen4-max sebagai
pembatas (±14 ribu token/halaman). Kalau berbayar: qwen4-max ±$1,50/M input dan $4,50/M output
(harga internasional yang dilaporkan, Desember 2026; cek konsol), sehingga **±$0,03 per halaman** untuk bagian qwen.

## Pelajaran (jebakan yang menghabiskan waktu)

1. **Satu gambar utuh + prompt panjang = model bingung dan boros.** Potong per bagian, beri tiap
   agen tugas sempit. Ini perbaikan akurasi terbesar.
2. **Jangan memotong dengan koordinat tetap.** Scan berbeda-beda. Biarkan model vision
   *menunjuk* koordinat (JSON 0–1000), Python yang memotong. Validasi JSON-nya; kalau tidak masuk
   akal, jatuh ke mode utuh.
3. **Model "thinking" menelan jatah token.** Dengan `max_tokens` kecil, jawabannya kosong, dan
   uji vision sederhana tampak "gagal". Kirim `enable_thinking: false` untuk pembaca dan tugas
   mekanis. kimi bahkan bisa berpikir >10 menit sebagai hakim; matikan thinking untuknya.
4. **kimi menolak `temperature` selain bawaannya** (HTTP 400). Jangan kirim parameter itu ke kimi.
5. **Gambar uji vision terlalu kecil ditolak** ("image length and width"). Pakai minimal 64×64.
6. **Model omni wajib `stream: true`.** Pakai streaming untuk semua model agar seragam, dan minta
   `stream_options.include_usage` untuk menghitung token.
7. **Tidak semua model di daftar kuota bisa dipanggil sebagai chat** (contoh: `decision-model`
   mengembalikan "url error").
8. **Pemeriksa LLM untuk transliterasi itu berisik.** Ia menandai hampir semua transliterasi wajar
   sebagai "tidak sesuai". Diganti cek mekanis (nomor baris), nol token.
9. **Beri pembaca gandul teks matan barisnya.** Ini membantu urutan kata dan penempatan nomor catatan.
10. **Kuota gratis melekat pada workspace, bukan kunci.** Kunci kedua dari workspace yang sama
    (`ws-…` sama) berbagi kuota. Akun cadangan harus workspace lain.
11. **Aktifkan "Stop-on-Exhaust" di konsol.** Tanpanya, lewat kuota gratis langsung tertagih.
    Pipeline juga punya buku kuota sendiri (`~/kitab/kuota.json`) dan menangkap penolakan 402/403
    untuk menandai model habis dan membagi ulang peran.
12. **Model OCR Arab khusus (Qari-OCR, Arabic-DeepSeek-OCR) tidak menolong di titik lemahnya.**
    Model seperti itu kuat di Arab cetak, padahal matan cetak sudah benar. Yang sulit adalah Jawi
    tulisan tangan, dan untuk itu model umum besar justru paling kuat.

## Pemasangan

Kebutuhan: Python 3.10+, Pillow (untuk mode potong), dan akun Alibaba Cloud Model Studio dengan
model vision (qwen4-max, kimi-k3.1-pro, deepseek-v4.1-flash; omni-flash sebagai cadangan).
Ganti nama model di bagian atas `skill/transkrip.py` jika akun Anda punya model lain.

### Sebagai skill [Hermes Agent](https://github.com/NousResearch/hermes-agent)

```bash
mkdir -p ~/.hermes/skills/kitab ~/.hermes/rahasia
cp -r skill ~/.hermes/skills/kitab/transkrip-kitab
cp skill/dashscope.env.contoh ~/.hermes/rahasia/dashscope.env   # lalu isi
chmod 600 ~/.hermes/rahasia/dashscope.env
```

`jalan.sh` memakai python dari venv Hermes (sudah berisi Pillow). Setiap halaman muncul sebagai
kartu di Kanban Hermes (papan `transkrip-kitab`), dan tiap agen menulis komentarnya, sehingga
"diskusi" antaragen bisa dibaca di web UI. Notifikasi Telegram dikirim lewat `hermes send`
(home channel) tiap 5 halaman.

### Tanpa Hermes

```bash
pip install pillow
export DASHSCOPE_API_KEY=sk-ws-...
export DASHSCOPE_BASE=https://ws-xxxx.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1
python3 skill/transkrip.py scan/ --paralel 2 --tanpa-papan --notif-tiap 0
```

### Banyak folder sekaligus

```bash
screen -dmS transkrip skill/malam.sh ~/kitab/<folder_induk> 2
```

Halaman yang sudah punya `.md` dilewati, jadi aman dijalankan ulang setelah berhenti karena kuota.

## Format keluaran

```
# Halaman kitab: <nomor tercetak>
## 1. Matan Arab                                   [n] per baris, berharakat
## 2. Terjemah antarbaris — Arab Melayu (Jawi)     [n] kelompok | kelompok, dengan (١) di tempatnya
## 3. Terjemah antarbaris — Latin
## 4. Catatan samping — Arab Melayu (Jawi)         [kanan]/[kiri] (١) ...
## 5. Catatan samping — Latin
## 6. Catatan transkripsi                          tak terbaca, terpotong, perselisihan pembaca
```

Aturan yang ditanamkan ke semua agen: salin apa yang terlihat, jangan melengkapi dari hafalan,
`[?]` untuk yang tak terbaca atau ragu, `[terpotong]` untuk tepi gambar.

## Berkas

| Berkas | Isi |
|---|---|
| `skill/transkrip.py` | Orkestrasi agen, akun & buku kuota, Kanban, Telegram |
| `skill/tataletak.py` | Prompt tata letak, validasi JSON, pemotongan & pembesaran gambar |
| `skill/prompts.py` | Prompt tiap peran |
| `skill/kalimat.py` | Versi kalimat dari hasil yang ada (tanpa token) |
| `skill/jalan.sh`, `skill/malam.sh` | Peluncur satu folder / banyak folder semalaman |
| `skill/SKILL.md` | Deskripsi skill untuk Hermes |

## Lisensi

MIT. Silakan dipakai, diubah, dan dibagikan.
