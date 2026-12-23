#!/bin/bash
#SBATCH --partition=YOUR_PARTITION
#SBATCH --qos=YOUR_QOS
#SBATCH --account=YOUR_ACCOUNT
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --time=24-00:00:00
#SBATCH --job-name=prokka_batch
#SBATCH --array=1-3%3
#SBATCH --cpus-per-task=8
#SBATCH --mem=16G
#SBATCH --output=/path/to/bio_agent/logs/%x.%A_%a.out
#SBATCH --error=/path/to/bio_agent/logs/%x.%A_%a.err

set -eo pipefail

BASE=/path/to/bio_agent
SAMPLES_TSV=$BASE/results/samples_prokka.tsv
THREADS=${SLURM_CPUS_PER_TASK:-8}
MIN_LEN=200
PY_BIN=/path/to/miniconda3/bin/python

[[ -s "$SAMPLES_TSV" ]] || { echo "ERROR: 找不到样本清单 $SAMPLES_TSV"; exit 1; }

LINE=$(awk -F'\t' -v id="$SLURM_ARRAY_TASK_ID" '
  BEGIN { n = 0 }
  { sub(/\r$/, "") }
  $0 ~ /^[[:space:]]*$/ || $1 ~ /^#/ { next }
  n == 0 && tolower($1) == "sample" { next }
  { n++; if (n == id) { print $1 "\t" $2; exit } }
' "$SAMPLES_TSV")

[[ -n "$LINE" ]] || { echo "ERROR: 清单中不存在第 ${SLURM_ARRAY_TASK_ID} 个样本"; exit 1; }
IFS=$'\t' read -r SAMPLE IN_FA <<< "$LINE"
[[ "$IN_FA" = /* ]] || IN_FA="$BASE/$IN_FA"
[[ -s "$IN_FA" ]] || { echo "ERROR: 缺少输入 FASTA: $IN_FA"; exit 1; }

LOCUSTAG=$(printf '%s' "$SAMPLE" | sed 's/[^A-Za-z0-9]/_/g')
OUT_DIR=$BASE/results/06_prokka/$SAMPLE
OUT_SUM=$BASE/results/05_summary

echo "HOSTNAME: $(hostname) | START:$(date)"
echo "ARRAY_TASK_ID: ${SLURM_ARRAY_TASK_ID} | SAMPLE:$SAMPLE | LOCUSTAG: $LOCUSTAG | CPUS:$THREADS"
echo "INPUT: $IN_FA"

echo "===== STEP 1/2: Prokka 注释 ====="
(
  source /path/to/miniconda3/bin/activate /path/to/env/prokka
  for cmd in prokka barrnap aragorn prodigal blastp hmmscan; do
    command -v "$cmd" || { echo "ERROR: 缺少 $cmd"; exit 1; }
  done
  prokka --version
  barrnap --version

  mkdir -p "$(dirname "$OUT_DIR")"
  prokka \
    --outdir "$OUT_DIR" \
    --prefix "$SAMPLE" \
    --locustag "$LOCUSTAG" \
    --kingdom Bacteria \
    --gcode 11 \
    --mincontiglen "$MIN_LEN" \
    --cpus "$THREADS" \
    --force \
    "$IN_FA"

  [[ -s "$OUT_DIR/${SAMPLE}.gff" && -s "$OUT_DIR/${SAMPLE}.txt" ]] || {
    echo "ERROR: Prokka 关键输出（.gff / .txt）未生成"; exit 1;
  }
  echo "---- ${SAMPLE}.txt ----"
  cat "$OUT_DIR/${SAMPLE}.txt"
)

echo "===== STEP 2/2: 单样本确定性汇总 ====="
mkdir -p "$OUT_SUM"
"$PY_BIN" "$BASE/skills/prokka-annotation/scripts/summarize_prokka.py" \
  --base "$BASE" \
  --samples "$SAMPLE" \
  --out-dir "$OUT_SUM" \
  --prefix "prokka_${SAMPLE}"

echo "ALL STEPS DONE: $(date)"
