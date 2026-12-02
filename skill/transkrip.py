#!/usr/bin/env python3
"""Pipeline multi-agen transkripsi kitab kuning (matan + makna gandul Jawi + hasyiah).

Oper-operan antar model gratis Alibaba Model Studio (DashScope, OpenAI-compatible).

MODE POTONG (bawaan, butuh Pillow):
  [0] TATA LETAK  qwen4-max      -> JSON koordinat kotak, pita tiap baris, margin (token kecil)
  [1] MATAN       qwen4-max+kimi -> baca kotak matan saja
  [2] GANDUL      3 pembaca      -> tiap pita baris dibaca terpisah, diberi teks matannya
  [3] MARGIN      3 pembaca      -> margin kanan & kiri, diperbesar
  [4] HAKIM       qwen4-max      -> putusan final (+ gambar utuh)
  [5] LATIN       deepseek       -> bagian 3 & 5
  [6] PEMERIKSA   deepseek       -> konsistensi Jawi vs Latin
MODE UTUH (cadangan bila tata letak gagal): tiap pembaca membaca satu halaman penuh.

Pemakaian:
  python transkrip.py gambar.jpg [...]   atau   python transkrip.py folder/ [--paralel 2]
"""
import argparse, base64, concurrent.futures as cf, json, mimetypes, os, re, sys, threading, time
import urllib.request, urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompts as P
try:
    import tataletak as TL
except ImportError:  # Pillow tidak ada -> hanya mode utuh
    TL = None

# Endpoint OpenAI-compatible workspace Model Studio Anda, mis.
#   https://ws-xxxx.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1
# (lihat kolom "openAiCompatible" di CSV kunci API). Wajib diisi lewat env atau dashscope.env.
BASE = os.environ.get("DASHSCOPE_BASE")

PEMBACA_KANDIDAT = ["kimi-k3.1-pro", "qwen4-max", "deepseek-v4.1-flash-1017"]
CADANGAN_PEMBACA = "qwen3.8-omni-flash"  # kuota kecil: dipakai hanya jika pembaca utama < 2
HAKIM_KANDIDAT   = ["qwen4-max", "kimi-k3.1-pro"]
TATALETAK_MODEL  = ["qwen4-max", "kimi-k3.1-pro"]
LATIN_MODEL      = "deepseek-v4.1-flash-1017"
PEMERIKSA_MODEL  = "deepseek-v4.1-flash-1017"  # decision-model tidak melayani /chat/completions
CACHE = Path.home() / ".cache" / "transkrip-kitab-vision.json"
BATAS = threading.Semaphore(int(os.environ.get("TRANSKRIP_MAKS_PANGGILAN", "8")))


def _png_merah(n=64):
    import struct, zlib
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * n for _ in range(n))
    ck = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    png = (b"\x89PNG\r\n\x1a\n" + ck(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
           + ck(b"IDAT", zlib.compress(raw)) + ck(b"IEND", b""))
    return base64.b64encode(png).decode()


PIXEL = _png_merah()


# ---------- akun & rem kuota ----------
# Batas aman per model per akun (token). Default ~90% kuota gratis 1M; omni sisa ~255K.
# Bisa diubah di ~/kitab/kuota.json -> {"batas": {"qwen4-max": 900000, ...}}
# Stop-on-Exhaust sudah aktif di konsol -> tidak perlu rem sendiri; kuota dipakai sampai
# Alibaba menolak (penolakan itu ditangkap dan model/akun ditandai habis).
BATAS_DEFAULT = {"qwen4-max": 10**9, "kimi-k3.1-pro": 10**9,
                 "deepseek-v4.1-flash-1017": 10**9, "qwen3.8-omni-flash": 10**9}
BUKU = Path.home() / "kitab" / "kuota.json"
POLA_HABIS = re.compile(r"quota|Arrearage|FreeTier|AllocationQuota|insufficient|exceed", re.I)


class KuotaHabis(RuntimeError):
    pass


class Akun:
    """Akun dibaca dari ~/.hermes/rahasia/dashscope.env:
         DASHSCOPE_API_KEY=...   DASHSCOPE_BASE=...      (akun 1, keduanya wajib)
         DASHSCOPE_API_KEY_2=... DASHSCOPE_BASE_2=...    (akun teman, dst.)
       Buku kuota (~/kitab/kuota.json) mencatat token terpakai per akun per model, tahan restart."""

    def __init__(self):
        env = dict(os.environ)
        f = Path.home() / ".hermes" / "rahasia" / "dashscope.env"
        if f.exists():
            for ln in f.read_text().splitlines():
                if "=" in ln and not ln.lstrip().startswith("#"):
                    k, v = ln.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"'))
        self.akun = []
        for suf in [""] + [f"_{i}" for i in range(2, 10)]:
            k = env.get("DASHSCOPE_API_KEY" + suf)
            if k:
                self.akun.append({"nama": "akun" + (suf or "_1"), "key": k,
                                  "base": env.get("DASHSCOPE_BASE" + suf)})
        self.akun = [a for a in self.akun if a["base"]]
        if not self.akun:
            sys.exit("Isi DASHSCOPE_API_KEY dan DASHSCOPE_BASE (env atau ~/.hermes/rahasia/dashscope.env)")
        self.lock = threading.Lock()
        self.buku = json.loads(BUKU.read_text()) if BUKU.exists() else {}
        self.buku.setdefault("pakai", {})
        self.buku.setdefault("habis", [])
        self.batas = {**BATAS_DEFAULT, **self.buku.get("batas", {})}

    def _k(self, a, model):
        return f"{a['nama']}|{model}"

    def pilih(self, model):
        with self.lock:
            for a in self.akun:
                k = self._k(a, model)
                if k in self.buku["habis"]:
                    continue
                if self.buku["pakai"].get(k, 0) >= self.batas.get(model, 880000):
                    continue
                return a
        raise KuotaHabis(f"kuota {model} habis di semua akun")

    def catat(self, a, model, token):
        with self.lock:
            k = self._k(a, model)
            self.buku["pakai"][k] = self.buku["pakai"].get(k, 0) + token
            self._simpan()

    def tandai_habis(self, a, model):
        with self.lock:
            k = self._k(a, model)
            if k not in self.buku["habis"]:
                self.buku["habis"].append(k)
            self._simpan()

    def _simpan(self):
        BUKU.parent.mkdir(parents=True, exist_ok=True)
        tmp = BUKU.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.buku, indent=1))
        tmp.replace(BUKU)

    def sisa(self, model):
        with self.lock:
            return sum(max(0, self.batas.get(model, 880000) - self.buku["pakai"].get(self._k(a, model), 0))
                       for a in self.akun if self._k(a, model) not in self.buku["habis"])

    def ringkas(self):
        with self.lock:
            return "\n".join(f"{k}: {v:,} / {self.batas.get(k.split('|')[1], 880000):,}"
                             + (" (HABIS)" if k in self.buku["habis"] else "")
                             for k, v in sorted(self.buku["pakai"].items()))


AKUN = None


def kunci():  # kompatibilitas skrip uji lama
    global AKUN
    AKUN = AKUN or Akun()
    return AKUN.akun[0]["key"]


KEY = None


# ---------- hitung token ----------
class Meter:
    def __init__(self):
        self.lock = threading.Lock()
        self.d = {}

    def tambah(self, model, u):
        if not u:
            return
        with self.lock:
            x = self.d.setdefault(model, [0, 0, 0])
            x[0] += u.get("prompt_tokens", 0)
            x[1] += u.get("completion_tokens", 0)
            x[2] += 1

    def laporan(self):
        with self.lock:
            baris = [f"{m}: masuk {a:,} + keluar {b:,} = {a+b:,} token ({n} panggilan)"
                     for m, (a, b, n) in sorted(self.d.items())]
            tot = sum(a + b for a, b, _ in self.d.values())
        return "\n".join(baris + [f"TOTAL: {tot:,} token"])


METER = Meter()


def chat(model, messages, max_tokens=8000, timeout=240, coba=3, mikir=False, meter=None):
    """Panggilan streaming (model omni wajib stream). mikir=False mematikan mode thinking:
    jauh lebih hemat token, dan kimi tidak lagi mengembalikan jawaban kosong."""
    body = {"model": model, "messages": messages, "stream": True, "max_tokens": max_tokens,
            "stream_options": {"include_usage": True}}
    if not mikir:
        body["enable_thinking"] = False
    if "kimi" not in model:  # kimi hanya menerima temperature bawaannya
        body["temperature"] = 0.1
    if "omni" in model:
        body["modalities"] = ["text"]
    data = json.dumps(body).encode()
    err = ""
    for i in range(coba):
        akun = AKUN.pilih(model)  # KuotaHabis bila semua akun mencapai batas
        req = urllib.request.Request(akun["base"] + "/chat/completions", data=data, headers={
            "Authorization": "Bearer " + akun["key"], "Content-Type": "application/json"})
        try:
            out, usage = [], None
            with BATAS, urllib.request.urlopen(req, timeout=timeout) as r:
                for raw in r:
                    ln = raw.decode("utf-8", "ignore").strip()
                    if not ln.startswith("data:"):
                        continue
                    ln = ln[5:].strip()
                    if ln == "[DONE]":
                        break
                    try:
                        j = json.loads(ln)
                    except ValueError:
                        continue
                    usage = j.get("usage") or usage
                    ch = j.get("choices") or []
                    if ch and ch[0].get("delta", {}).get("content"):
                        out.append(ch[0]["delta"]["content"])
            (meter or METER).tambah(model, usage)
            if usage:
                AKUN.catat(akun, model, usage.get("total_tokens") or
                           usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0))
            else:  # tanpa laporan usage: catat perkiraan kasar supaya rem tetap bekerja
                AKUN.catat(akun, model, 3000 + len("".join(out)))
            txt = "".join(out).strip()
            if not txt:
                raise ValueError("jawaban kosong")
            return txt
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")[:300]
            if e.code in (402, 403) or (e.code == 429 and POLA_HABIS.search(msg)):
                AKUN.tandai_habis(akun, model)
                print(f"  [kuota] {model} habis di {akun['nama']}: pindah akun bila ada", flush=True)
                continue
            if e.code in (400, 401, 403, 404):
                raise RuntimeError(f"{model}: HTTP {e.code} {msg}")
            err = f"HTTP {e.code} {msg}"
        except KuotaHabis:
            raise
        except Exception as e:  # jaringan/timeout/kosong
            err = repr(e)
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"{model}: gagal setelah {coba}x: {err}")


def img_bytes_part(b, mime="image/jpeg"):
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(b).decode()}"}}


def img_part(path, maks=1600):
    if TL:
        return img_bytes_part(TL.gambar_utuh(path, maks))
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    return img_bytes_part(Path(path).read_bytes(), mime)


def tanya(model, gambar_part, teks, sistem=True, **kw):
    msgs = ([{"role": "system", "content": P.SISTEM}] if sistem else []) + [
        {"role": "user", "content": ([gambar_part] if gambar_part else []) + [{"type": "text", "text": teks}]}]
    return chat(model, msgs, **kw)


# ---------- uji kemampuan vision ----------
def bisa_vision(model, cache):
    if model in cache:
        return cache[model]
    try:
        ok = bool(tanya(model, img_bytes_part(base64.b64decode(PIXEL), "image/png"),
                        "Apa warna gambar ini? Jawab satu kata.", sistem=False,
                        max_tokens=200, timeout=90, coba=1, meter=Meter()))
    except Exception as e:
        print(f"  [uji vision] {model}: tidak bisa ({str(e)[:120]})", file=sys.stderr)
        ok = False
    cache[model] = ok
    return ok


def susun_tim(paksa_ulang=False):
    cache = {} if paksa_ulang or not CACHE.exists() else json.loads(CACHE.read_text())
    calon = sorted(set(PEMBACA_KANDIDAT + HAKIM_KANDIDAT + [CADANGAN_PEMBACA]))
    with cf.ThreadPoolExecutor(len(calon)) as ex:
        hasil = dict(zip(calon, ex.map(lambda m: bisa_vision(m, cache), calon)))
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, indent=1))
    pembaca = [m for m in PEMBACA_KANDIDAT if hasil[m]]
    if len(pembaca) < 2 and hasil.get(CADANGAN_PEMBACA):
        pembaca.append(CADANGAN_PEMBACA)
    if not pembaca:
        sys.exit("Tidak ada model vision yang bisa dipakai.")
    hakim = next((m for m in HAKIM_KANDIDAT if hasil.get(m)), HAKIM_KANDIDAT[0])
    return pembaca, hakim, hasil.get(hakim, False)


# ---------- papan Kanban Hermes ----------
def kirim_telegram(teks):
    """Lewat gateway Hermes (tanpa LLM). Gagal kirim tidak menghentikan pipeline."""
    import shutil, subprocess
    h = shutil.which("hermes") or str(Path.home() / ".local/bin/hermes")
    try:
        subprocess.run([h, "send", "--to", os.environ.get("TRANSKRIP_NOTIF", "telegram"), "-q", teks],
                       timeout=60, capture_output=True)
    except Exception as e:
        print(f"  [telegram] {e}", file=sys.stderr)


def progres_global(folder_induk):
    jpg = [p for p in folder_induk.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
    jadi = sum(1 for p in jpg if p.with_suffix(".md").exists())
    return jadi, len(jpg)


class Papan:
    """1 kartu per halaman, tiap agen menulis komentar. Kartu 'blocked' + tanpa assignee
    supaya dispatcher Hermes tidak mengerjakannya dengan provider lain."""
    BOARD = "transkrip-kitab"

    def __init__(self, aktif=True):
        import shutil, subprocess
        self.sp = subprocess
        self.h = shutil.which("hermes") or str(Path.home() / ".local/bin/hermes")
        self.aktif = aktif and Path(self.h).exists()
        if self.aktif and self.BOARD not in self._run("boards", "list", board=False):
            self._run("boards", "create", self.BOARD, board=False)

    def _run(self, *a, board=True):
        cmd = [self.h, "kanban"] + (["--board", self.BOARD] if board else []) + list(a)
        try:
            return self.sp.run(cmd, capture_output=True, text=True, timeout=60).stdout
        except Exception as e:
            print(f"  [papan] {e}", file=sys.stderr)
            return ""

    def kartu(self, judul, isi):
        if not self.aktif:
            return None
        out = self._run("create", judul, "--body", isi, "--initial-status", "blocked",
                        "--created-by", "transkrip-kitab", "--json")
        try:
            return json.loads(out)["id"]
        except Exception:
            m = re.search(r"\b(t_\w+)\b", out)
            return m.group(1) if m else None

    def komentar(self, tid, penulis, teks):
        if tid:
            self._run("comment", "--author", penulis, "--max-len", "60000", tid, teks)

    def selesai(self, tid, ringkas):
        if tid:
            self._run("complete", "--force", "--result", ringkas, tid)


PAPAN = None


def bagian(md, no):
    m = re.search(rf"^##\s*{no}\..*?$(.*?)(?=^##\s*\d\.|\Z)", md, re.S | re.M)
    return m.group(1).strip() if m else ""


def paralel(tugas):
    """tugas: dict kunci -> fungsi tanpa argumen. Hasil: dict kunci -> teks (atau None bila gagal)."""
    hasil = {}
    with cf.ThreadPoolExecutor(max(1, len(tugas))) as ex:
        fut = {ex.submit(f): k for k, f in tugas.items()}
        for f in cf.as_completed(fut):
            try:
                hasil[fut[f]] = f.result()
            except Exception as e:
                hasil[fut[f]] = None
                print(f"    gagal {fut[f]}: {str(e)[:150]}", flush=True)
    return hasil


# ---------- MODE POTONG ----------
def bagi_peran(pembaca, hakim):
    """Peran dibagi menurut sisa kuota supaya semua model habis merata.
    - gandul : semua pembaca vision KECUALI hakim (hakim melihat gambar saat memutuskan)
    - margin : qwen4-max (terbukti paling bisa membaca margin), cadangan: hakim
    - matan & tata letak : pembaca non-hakim dengan sisa kuota terbesar"""
    lain = [m for m in pembaca if m != hakim] or [hakim]
    lain.sort(key=lambda m: -AKUN.sisa(m))
    margin = "qwen4-max" if "qwen4-max" in pembaca and AKUN.sisa("qwen4-max") > 30000 else hakim
    kuat = [m for m in lain if m in ("kimi-k3.1-pro", "qwen4-max")] or lain
    return {"gandul": lain[:2], "margin": margin, "matan": kuat[0], "tataletak": kuat[0]}


def baca_potong(gambar, pembaca, hakim, log):
    """Kembalikan (teks bacaan untuk hakim, dict mentah) atau None bila tata letak gagal."""
    if not TL:
        return None
    peran = bagi_peran(pembaca, hakim)
    log(f"  peran: {json.dumps(peran)}")
    utuh = img_bytes_part(TL.gambar_utuh(gambar, 1200))  # cukup untuk menunjuk koordinat
    tl = None
    for m in dict.fromkeys([peran["tataletak"]] + TATALETAK_MODEL):
        try:
            tl = TL.parse(tanya(m, utuh, TL.PROMPT, sistem=False, max_tokens=1500))
        except Exception as e:
            log(f"  [0] tata letak {m} gagal: {str(e)[:100]}")
        if tl:
            log(f"  [0] tata letak {m}: {len(tl['baris'])} baris, margin "
                f"kanan={'ya' if tl['margin_kanan'] else 'tidak'} kiri={'ya' if tl['margin_kiri'] else 'tidak'}",
                f"tataletak:{m}", "[0] TATA LETAK\n" + json.dumps(tl))
            break
    if not tl:
        return None
    n = len(tl["baris"])

    # [1] matan: satu pembaca kuat (hakim memeriksa ulang dengan gambar)
    kotak = img_bytes_part(TL.potong(gambar, tl["kotak"], pad=(5, 5), maks=1400))
    pm = [peran["matan"]]
    matan = paralel({m: (lambda m=m: tanya(m, kotak, P.MATAN_POTONG.format(n=n))) for m in pm})
    for m, t in matan.items():
        if t:
            log(f"  [1] matan {m}", f"matan:{m}", f"[1] MATAN ({m})\n\n{t}")
    acuan = next((t for t in matan.values() if t), "")
    baris_matan = dict(re.findall(r"\[(\d+)\]\s*(.+)", acuan))

    # [2] gandul per pita + [3] margin, semuanya paralel
    tugas = {}
    for i, b in enumerate(tl["baris"], 1):
        pita = img_bytes_part(TL.potong(gambar, b, pad=(8, 4), maks=1600))
        teks = P.GANDUL.format(matan=baris_matan.get(str(i), "[tidak ada]"))
        for m in peran["gandul"]:
            tugas[("g", i, m)] = (lambda m=m, pita=pita, teks=teks: tanya(m, pita, teks, max_tokens=1500))
    for sisi, key in (("kanan", "margin_kanan"), ("kiri", "margin_kiri")):
        if tl[key]:
            mg = img_bytes_part(TL.potong(gambar, tl[key], pad=(10, 10), min_lebar=600))
            for m in [peran["margin"]]:
                tugas[("m", sisi, m)] = (lambda m=m, mg=mg, sisi=sisi:
                                         tanya(m, mg, P.MARGIN.format(sisi=sisi), max_tokens=4000))
    log(f"  [2-3] {len(tugas)} potongan: gandul={peran['gandul']} margin={peran['margin']}")
    hs = paralel(tugas)

    # susun berkas bacaan untuk hakim + papan
    blok = ["=== MATAN ==="] + [f"--- pembaca {m} ---\n{t}" for m, t in matan.items() if t]
    for i in range(1, n + 1):
        blok.append(f"=== GANDUL baris [{i}] === matan: {baris_matan.get(str(i), '?')}")
        blok += [f"  {m}: {hs.get(('g', i, m)) or '[gagal]'}" for m in peran["gandul"]]
    for sisi in ("kanan", "kiri"):
        isi = [(m, hs.get(("m", sisi, m))) for m in [peran["margin"]] if ("m", sisi, m) in hs]
        if isi:
            blok.append(f"=== MARGIN {sisi.upper()} ===")
            blok += [f"--- pembaca {m} ---\n{t or '[gagal]'}" for m, t in isi]
    teks = "\n".join(blok)
    log(f"  [2-3] bacaan potongan terkumpul", "pembaca-potongan", "[2-3] BACAAN GANDUL & MARGIN\n\n" + teks)
    mentah = {"tataletak": tl, "matan": matan,
              "potongan": {"|".join(map(str, k)): v for k, v in hs.items()}}
    return teks, mentah


# ---------- MODE UTUH (cadangan) ----------
def baca_utuh(gambar, pembaca, log):
    """Cadangan (sampul, halaman tanpa kotak): cukup satu pembaca, hemat kuota."""
    gp = img_part(gambar)
    m0 = max(pembaca, key=AKUN.sisa)
    hs = paralel({m0: (lambda: tanya(m0, gp, P.PEMBACA))})
    for m, t in hs.items():
        if t:
            log(f"  [1] pembaca utuh {m}: {len(t)} karakter", f"pembaca:{m}", f"[1] BACAAN {m}\n\n{t}")
    ok = {m: t for m, t in hs.items() if t}
    if not ok:
        raise RuntimeError("semua pembaca gagal")
    return ok


def putuskan(hakim, msgs, log):
    """Hakim: qwen4-max boleh berpikir (terukur & cepat); kimi tanpa berpikir (pada uji ia
    berpikir >10 menit). Gagal/macet -> oper ke hakim berikutnya."""
    urut = [hakim] + [m for m in HAKIM_KANDIDAT if m != hakim]
    for m in urut:
        try:
            AKUN.pilih(m)
            return chat(m, msgs, max_tokens=8000, timeout=420, coba=2, mikir=(m == "qwen4-max")), m
        except Exception as e:
            log(f"  [4] hakim {m} gagal ({str(e)[:80]}) -> oper")
    raise RuntimeError("semua hakim gagal")


def proses(gambar, pembaca, hakim, hakim_vision, outdir, log0, mode):
    t0 = time.time()
    meter = Meter()
    global METER
    tid = PAPAN.kartu(f"Transkrip {Path(gambar).name}",
                      f"Gambar: {gambar}\nPembaca: {', '.join(pembaca)}\nHakim: {hakim}\n"
                      f"Latin/Pemeriksa: {LATIN_MODEL}\nMode: {mode}")

    def log(s, penulis=None, isi=None):
        log0(s)
        PAPAN.komentar(tid, penulis or "pipeline", isi if isi is not None else s.strip())

    sistem = {"role": "system", "content": P.SISTEM}
    utuh = img_part(gambar, 1500)
    # hakim bergilir: qwen4-max / kimi, mana yang sisa kuotanya lebih banyak
    calon_hakim = [m for m in HAKIM_KANDIDAT if m in pembaca and AKUN.sisa(m) > 40000]
    if calon_hakim:
        hakim = max(calon_hakim, key=AKUN.sisa)
    hasil_potong = baca_potong(gambar, pembaca, hakim, log) if mode == "potong" else None
    if mode == "potong" and not hasil_potong:
        log("  [0] tata letak tidak bisa dipakai -> mode utuh")

    if hasil_potong:
        teks, mentah = hasil_potong
        isi = P.HAKIM_POTONG.format(nomor="baca dari gambar", bacaan=teks)
        konten = [utuh, {"type": "text", "text": isi}] if hakim_vision else isi
        final, hakim = putuskan(hakim, [sistem, {"role": "user", "content": konten}], log)
        dipakai = "potong"
    else:
        bacaan = baca_utuh(gambar, pembaca, log)
        mentah = bacaan
        if len(bacaan) == 1:
            final = next(iter(bacaan.values()))
        else:
            gab = "\n\n".join(f"===== BACAAN {i+1} =====\n{t}" for i, t in enumerate(bacaan.values()))
            isi = P.HAKIM.format(
                n=len(bacaan), bacaan=gab,
                dengan_gambar="Gambar halaman juga dilampirkan." if hakim_vision else "",
                alasan="" if hakim_vision else " (berdasarkan kesepakatan mayoritas dan kewajaran ejaan Jawi)")
            konten = [utuh, {"type": "text", "text": isi}] if hakim_vision else isi
            final, hakim = putuskan(hakim, [sistem, {"role": "user", "content": konten}], log)
        dipakai = "utuh"
    log(f"  [4] hakim {hakim}: selesai", f"hakim:{hakim}", f"[4] PUTUSAN HAKIM\n\n{final}")

    judul = re.search(r"^#\s*Halaman kitab:.*$", final, re.M)
    judul = judul.group(0) if judul else "# Halaman kitab: [?]"
    b1, b2, b4, b6 = (bagian(final, n) for n in (1, 2, 4, 6))

    # [5] LATIN
    try:
        lat = chat(LATIN_MODEL, [sistem, {"role": "user", "content": P.LATIN.format(bag2=b2, bag4=b4)}])
        b3, b5 = bagian(lat, 3), bagian(lat, 5)
        if not b3 and not b5:
            b3 = lat
        log(f"  [5] latin {LATIN_MODEL}: selesai", f"latin:{LATIN_MODEL}", f"[5] LATIN\n\n{lat}")
    except Exception as e:
        log(f"  [5] latin gagal: {e}")
        b3 = b5 = "[gagal transliterasi]"

    # [6] PEMERIKSA
    no = lambda s: sorted(set(re.findall(r"\[(\d+)\]", s)))
    masalah = []
    if no(b1) != no(b2):
        masalah.append("Jumlah/nomor baris bagian 1 dan 2 tidak sama.")
    if no(b2) != no(b3):
        masalah.append("Nomor baris bagian 2 dan 3 tidak sama.")
    # (pemeriksa LLM dihapus: pada uji ia menandai hampir semua transliterasi wajar -> boros & menyesatkan)
    if masalah:
        b6 = (b6 + "\n\n" if b6 else "") + "\n".join(masalah)

    hasil = (f"{judul}\n\n## 1. Matan Arab\n{b1}\n\n"
             f"## 2. Terjemah antarbaris — Arab Melayu (Jawi)\n{b2}\n\n"
             f"## 3. Terjemah antarbaris — Latin\n{b3}\n\n"
             f"## 4. Catatan samping — Arab Melayu (Jawi)\n{b4}\n\n"
             f"## 5. Catatan samping — Latin\n{b5}\n\n"
             f"## 6. Catatan transkripsi\n{b6}\n\n"
             f"<!-- mode: {dipakai} | pembaca: {', '.join(pembaca)} | hakim: {hakim} | "
             f"latin: {LATIN_MODEL} | {time.time()-t0:.0f} detik -->\n")
    out = (outdir or Path(gambar).parent) / (Path(gambar).stem + ".md")
    out.write_text(hasil, encoding="utf-8")
    out.with_suffix(".bacaan.json").write_text(json.dumps(mentah, ensure_ascii=False, indent=1), encoding="utf-8")
    PAPAN.komentar(tid, "hasil", "HASIL AKHIR\n\n" + hasil)
    PAPAN.selesai(tid, f"Selesai ({dipakai}, {time.time()-t0:.0f} detik): {out}")
    return out


def main():
    global KEY, PAPAN, AKUN
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="+")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--paralel", type=int, default=2, help="jumlah halaman sekaligus")
    ap.add_argument("--mode", choices=["potong", "utuh"], default="potong")
    ap.add_argument("--uji-ulang", action="store_true", help="uji ulang kemampuan vision model")
    ap.add_argument("--tanpa-papan", action="store_true", help="jangan tulis ke Kanban Hermes")
    ap.add_argument("--notif-tiap", type=int, default=5, help="kirim Telegram tiap N halaman (0=mati)")
    ap.add_argument("--induk", type=Path, help="folder induk untuk hitung progres total")
    ap.add_argument("--timpa", action="store_true", help="kerjakan ulang yang sudah ada .md")
    a = ap.parse_args()
    AKUN = Akun()
    KEY = AKUN.akun[0]["key"]
    print(f"Akun: {', '.join(a['nama'] for a in AKUN.akun)}", flush=True)
    PAPAN = Papan(not a.tanpa_papan)
    if a.out:
        a.out.mkdir(parents=True, exist_ok=True)
    if a.mode == "potong" and not TL:
        print("Pillow tidak tersedia -> mode utuh. (Pakai python venv Hermes.)")
        a.mode = "utuh"

    files = []
    for i in a.input:
        p = Path(i)
        files += sorted(x for x in p.iterdir() if x.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")) \
            if p.is_dir() else [p]
    if not a.timpa:
        files = [f for f in files if not ((a.out or f.parent) / (f.stem + ".md")).exists()]
    if not files:
        print("Tidak ada gambar baru.")
        return

    pembaca, hakim, hv = susun_tim(a.uji_ulang)
    print(f"Tim: pembaca={pembaca} hakim={hakim}{' (+gambar)' if hv else ''} "
          f"latin={LATIN_MODEL} mode={a.mode}", flush=True)
    log = lambda s: print(s, flush=True)

    gagal = 0
    stop = threading.Event()

    def kerja_aman(f):
        if stop.is_set():
            raise KuotaHabis("dilewati: kuota habis")
        # buang pembaca yang kuotanya sudah habis di semua akun
        aktif = []
        for m in pembaca:
            try:
                AKUN.pilih(m); aktif.append(m)
            except KuotaHabis:
                pass
        try:
            AKUN.pilih(hakim)
        except KuotaHabis:
            stop.set()
            raise KuotaHabis(f"hakim {hakim} kehabisan kuota")
        if not aktif:
            stop.set()
            raise KuotaHabis("semua pembaca kehabisan kuota")
        log(f"> {f.name}")
        return proses(f, aktif, hakim, hv, a.out, log, a.mode)

    induk = a.induk or Path(a.input[0]).resolve()
    if induk.is_file():
        induk = induk.parent
    selesai_run = []
    t_mulai = time.time()
    ember = [progres_global(induk)[0] // max(1, a.notif_tiap)]

    def lapor(akhir=False):
        jadi, total = progres_global(induk)
        laju = (time.time() - t_mulai) / max(1, len(selesai_run))
        sisa = (total - jadi) * laju / max(1, a.paralel) / 60
        teks = (f"📖 Transkrip kitab: {jadi}/{total} halaman selesai"
                f"{' (folder ' + Path(a.input[0]).name + ' tuntas)' if akhir else ''}\n"
                f"Terakhir: {', '.join(p.name for p in selesai_run[-a.notif_tiap:])}\n"
                f"Gagal run ini: {gagal}\n"
                f"Perkiraan sisa: ±{sisa:.0f} menit\n"
                f"Token run ini: {sum(a_+b for a_, b, _ in METER.d.values()):,}")
        kirim_telegram(teks)

    with cf.ThreadPoolExecutor(a.paralel) as ex:
        for f, fut in [(f, ex.submit(kerja_aman, f)) for f in files]:
            try:
                print(f"OK  {fut.result()}", flush=True)
                selesai_run.append(f)
                jadi, _ = progres_global(induk)
                if a.notif_tiap and jadi // a.notif_tiap > ember[0]:
                    ember[0] = jadi // a.notif_tiap
                    lapor()
            except Exception as e:
                gagal += 1
                if isinstance(e, KuotaHabis):
                    stop.set()
                print(f"GAGAL {f.name}: {e}", flush=True)
    if stop.is_set():
        kirim_telegram(f"⛔ Transkrip berhenti: kuota gratis habis. "
                       f"{progres_global(induk)[0]}/{progres_global(induk)[1]} halaman selesai. "
                       f"Tambahkan akun teman lalu jalankan ulang.")
        print("BERHENTI: kuota gratis hampir habis. Tambahkan akun teman (DASHSCOPE_API_KEY_2 + "
              "DASHSCOPE_BASE_2) lalu jalankan ulang perintah yang sama; halaman yang sudah jadi dilewati.")
    print(f"Selesai: {len(files)-gagal} berhasil, {gagal} gagal.")
    print("Pemakaian token run ini:\n" + METER.laporan(), flush=True)
    print("Buku kuota (kumulatif):\n" + AKUN.ringkas(), flush=True)


if __name__ == "__main__":
    main()
