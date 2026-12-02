#!/usr/bin/env python3
"""Versi "kalimat": makna gandul dirangkai jadi kalimat mengalir, dari hasil yang SUDAH ADA.
Tanpa OCR, tanpa model, tanpa token. Isi tidak diubah, hanya penyajiannya:
  - bagian 2 (Jawi) & 3 (Latin): pemisah " | " dihapus, kata dirangkai jadi satu kalimat per baris
  - Latin: huruf awal kapital, diakhiri titik
  - matan, catatan samping, catatan transkripsi: tetap
Pemakaian: kalimat.py <folder atau file .md> [...]   -> <nama>.kalimat.md
           kalimat.py --gabung <folder_induk>          -> hasil_<n>_kalimat.md per subfolder
"""
import re, sys
from pathlib import Path

JUDUL = re.compile(r"^(##\s*(\d)\..*)$", re.M)


def rangkai(baris, latin=False):
    m = re.match(r"^(\s*\[\d+\]\s*)(.*)$", baris)
    if not m:
        return baris
    awal, isi = m.groups()
    isi = re.sub(r"\s*\|\s*", " ", isi).strip()
    isi = re.sub(r"\s{2,}", " ", isi)
    if latin and isi:
        isi = isi[0].upper() + isi[1:]
        if not re.search(r"[.!?…:;]$|\]$|\)$", isi):
            isi += "."
    return awal + isi


def ubah(md):
    bagian = JUDUL.split(md)
    # split -> [pra, judul, no, isi, judul, no, isi, ...]
    out = [bagian[0]]
    for i in range(1, len(bagian), 3):
        judul, no, isi = bagian[i], bagian[i + 1], bagian[i + 2]
        if no in ("2", "3"):
            isi = "\n".join(rangkai(b, latin=(no == "3")) for b in isi.split("\n"))
        out += [judul, isi]
    return "".join(out).replace("<!-- mode:", "<!-- versi kalimat dari hasil yang sama | mode:", 1)


def proses(p):
    if p.name.endswith(".kalimat.md") or p.name.startswith("hasil_"):
        return
    q = p.with_name(p.stem + ".kalimat.md")
    q.write_text(ubah(p.read_text(encoding="utf-8")), encoding="utf-8")


def main(args):
    if args and args[0] == "--gabung":
        induk = Path(args[1])
        for d in sorted((x for x in induk.iterdir() if x.is_dir()), key=lambda x: (len(x.name), x.name)):
            for p in sorted(d.glob("*.md")):
                proses(p)
            hasil = []
            for p in sorted(d.glob("*.kalimat.md")):
                hasil.append(f"<!-- sumber: {p.name.replace('.kalimat.md', '.jpg')} -->\n"
                             + p.read_text(encoding="utf-8") + "\n\n---\n\n")
            if hasil:
                (induk / f"hasil_{d.name}_kalimat.md").write_text("".join(hasil), encoding="utf-8")
        return
    for a in args:
        p = Path(a)
        for f in (sorted(p.glob("*.md")) if p.is_dir() else [p]):
            proses(f)


if __name__ == "__main__":
    main(sys.argv[1:])
