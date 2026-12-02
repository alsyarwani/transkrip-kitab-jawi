"""Agen TATA LETAK: model vision menunjuk letak bagian halaman, Python yang memotong.

Model hanya mengembalikan JSON koordinat (token kecil). Koordinat dinormalisasi 0-1000
supaya tidak bergantung resolusi scan. Hasil divalidasi; kalau tidak masuk akal -> None
(pipeline kembali ke mode satu-gambar-utuh).
"""
import io, json, re
from PIL import Image, ImageOps

PROMPT = """Ini scan satu halaman kitab kuning. Tentukan letak bagian-bagiannya dengan koordinat
ternormalisasi 0-1000 (x dari kiri, y dari atas; [x1,y1,x2,y2]).

Isi:
- "kotak": bingkai berisi matan Arab tercetak besar.
- "baris": daftar pita horizontal, SATU per baris matan, urut dari atas. Tiap pita mencakup
  baris matan tercetak DAN tulisan tangan kecil tepat di bawahnya (sampai sebelum baris matan berikutnya).
  Lebar pita = lebar kotak.
- "margin_kanan" dan "margin_kiri": area tulisan tangan di luar kotak (null jika kosong).
- "nomor": letak nomor halaman tercetak (null jika tidak ada).

Jawab HANYA JSON:
{"kotak":[..],"baris":[[..],[..]],"margin_kanan":[..],"margin_kiri":[..],"nomor":[..]}"""


def _box(b):
    if not (isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b)):
        return None
    x1, y1, x2, y2 = b
    if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
        return None
    return [x1, y1, x2, y2]


def parse(teks):
    m = re.search(r"\{.*\}", teks or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    kotak = _box(d.get("kotak"))
    baris = [b for b in (_box(x) for x in d.get("baris") or []) if b]
    if not kotak or not (2 <= len(baris) <= 25):
        return None
    baris.sort(key=lambda b: b[1])
    tinggi = [b[3] - b[1] for b in baris]
    if max(tinggi) > 4 * (sum(tinggi) / len(tinggi)):  # satu pita menelan banyak baris
        return None
    return {"kotak": kotak, "baris": baris,
            "margin_kanan": _box(d.get("margin_kanan")),
            "margin_kiri": _box(d.get("margin_kiri")),
            "nomor": _box(d.get("nomor"))}


def potong(path, box, pad=(15, 10), min_lebar=1400, maks=None):
    """Potong dengan sedikit kelonggaran (pad dalam satuan 0-1000), perbesar bila kecil."""
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    W, H = im.size
    x1, y1, x2, y2 = box
    px, py = pad
    c = im.crop((max(0, (x1 - px) * W // 1000), max(0, (y1 - py) * H // 1000),
                 min(W, (x2 + px) * W // 1000), min(H, (y2 + py) * H // 1000)))
    if c.width < min_lebar:
        f = min(3.0, min_lebar / c.width)
        c = c.resize((int(c.width * f), int(c.height * f)), Image.LANCZOS)
    if maks and max(c.size) > maks:
        c.thumbnail((maks, maks), Image.LANCZOS)
    if c.height > 3200:  # margin panjang: batasi agar token gambar tidak meledak
        f = 3200 / c.height
        c = c.resize((int(c.width * f), 3200), Image.LANCZOS)
    buf = io.BytesIO()
    c.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def gambar_utuh(path, maks=2000):
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((maks, maks))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()
