#!/bin/sh
# Kerjakan semua folder scan semalaman. Aman dijalankan ulang: halaman yang sudah punya .md dilewati.
# Pemakaian: malam.sh [folder_induk=~/kitab/scan] [paralel=2]
INDUK=${1:-$HOME/kitab/scan}
PAR=${2:-2}
DIR=$(dirname "$0")
LOG=$INDUK/proses.log
echo "=== mulai $(date) ===" >> "$LOG"
AWAL=$(wc -l < "$LOG")
for d in $(ls -d "$INDUK"/*/ | sort -V); do
  echo "--- folder $d $(date +%H:%M) ---" >> "$LOG"
  "$DIR/jalan.sh" "$d" --paralel "$PAR" --induk "$INDUK" >> "$LOG" 2>&1
  # gabungkan hasil folder ini (urut nama file = urut scan)
  n=$(basename "$d")
  : > "$INDUK/hasil_$n.md"
  for f in $(ls "$d"*.md 2>/dev/null | sort); do
    echo "<!-- sumber: $(basename "$f" .md).jpg -->" >> "$INDUK/hasil_$n.md"
    cat "$f" >> "$INDUK/hasil_$n.md"
    printf '\n\n---\n\n' >> "$INDUK/hasil_$n.md"
  done
  python3 "$DIR/kalimat.py" --gabung "$INDUK" >> "$LOG" 2>&1   # versi kalimat, tanpa OCR/token
  if tail -n +"$AWAL" "$LOG" | grep -q "^BERHENTI: kuota"; then
    echo "=== berhenti karena kuota $(date) ===" >> "$LOG"
    exit 3
  fi
done
total=$(find "$INDUK" -name '*.jpg' | wc -l); jadi=$(find "$INDUK" -mindepth 2 -name '*.md' | wc -l)
echo "=== selesai $(date): $jadi / $total halaman ===" >> "$LOG"
H=$(command -v hermes || echo "$HOME/.local/bin/hermes")
"$H" send --to telegram -q "✅ Transkrip kitab SELESAI: $jadi/$total halaman. Hasil gabungan: $INDUK/hasil_1.md … hasil_7.md"
