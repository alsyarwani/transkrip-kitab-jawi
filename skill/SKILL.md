---
name: transkrip-kitab
description: Transkripsi halaman kitab kuning (matan Arab berharakat, makna gandul Jawi antarbaris, hasyiah margin) dari gambar/foto/scan ke Markdown Jawi + Latin. Pakai saat user mengirim gambar halaman kitab atau folder scan dan minta transkrip/salin/ketik ulang.
---

# Transkrip kitab (pipeline multi-agen via Alibaba Model Studio)

Jangan transkripsi sendiri dengan model utama. Jalankan pipeline ini; ia mengoper kerja antar
model DashScope, masing-masing sesuai keahliannya:

0. **Tata letak**: model vision menunjuk koordinat kotak matan, pita tiap baris (matan + gandul), margin.
   Python yang memotong gambar.
1. **Matan**: satu pembaca kuat membaca kotak matan saja.
2. **Gandul**: dua pembaca membaca tiap pita baris terpisah, diberi teks matan baris itu.
3. **Margin**: qwen4-max (paling bisa membaca hasyiah tulisan tangan).
4. **Hakim**: qwen4-max / kimi (bergilir menurut sisa kuota) memutuskan bacaan final sambil melihat gambar.
5. **Latin**: deepseek (tanpa thinking) mentransliterasi bagian Jawi.

## Menjalankan

```
~/.hermes/skills/kitab/transkrip-kitab/jalan.sh /path/hal6.jpg
~/.hermes/skills/kitab/transkrip-kitab/jalan.sh /path/folder --paralel 2
```
Opsi: `--out DIR`, `--timpa`, `--uji-ulang` (tes ulang model vision), `--mode utuh`,
`--tanpa-papan`, `--notif-tiap N` (Telegram tiap N halaman, 0 = mati).

Banyak subfolder semalaman (jalankan di `screen`/`tmux`):
```
~/.hermes/skills/kitab/transkrip-kitab/malam.sh ~/kitab/<induk> 2
```
Log: `<induk>/proses.log`. Gabungan: `<induk>/hasil_<n>.md` dan versi kalimat `hasil_<n>_kalimat.md`.

Gambar dari chat: simpan dulu ke file, lalu jalankan skrip pada file itu. Satu halaman ±1 menit.

## Hasil

`<nama>.md` di sebelah gambar (bagian 1–6), `<nama>.kalimat.md` (gandul dirangkai jadi kalimat,
tanpa token tambahan), dan `<nama>.bacaan.json` (bacaan mentah tiap agen untuk audit).
Kirim isi .md ke user apa adanya. Jangan "memperbaiki" isinya dari hafalan.

Kunci API di `~/.hermes/rahasia/dashscope.env` (jangan ditampilkan). Progres tiap agen terlihat di
Kanban Hermes, papan `transkrip-kitab`.
