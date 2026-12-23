#!/bin/bash
#SBATCH --partition=YOUR_PARTITION
#SBATCH --qos=YOUR_QOS
#SBATCH --account=YOUR_ACCOUNT
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --time=24-00:00:00
#SBATCH --job-name=qc_asm_batch
#SBATCH --array=1-2%2
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --output=/path/to/bio_agent/logs/%x.%A_%a.out
#SBATCH --error=/path/to/bio_agent/logs/%x.%A_%a.err

set -eo pipefail

BASE=/path/to/bio_agent
SAMPLES_TSV=$BASE/results/samples_batch.tsv
THREADS=${SLURM_CPUS_PER_TASK:-8}
SHOVILL_RAM=28
PY_BIN=/path/to/miniconda3/bin/python
ADAPTER_DIR=/path/to/env/trimmomatic/share/trimmomatic-0.41-0/adapters

[[ -s "$SAMPLES_TSV" ]] || { echo "ERROR: 找不到样本清单 $SAMPLES_TSV"; exit 1; }

LINE=$(awk -F'\t' -v id="$SLURM_ARRAY_TASK_ID" '
  BEGIN { n = 0 }
  { sub(/\r$/, "") }
  $0 ~ /^[[:space:]]*$/ || $1 ~ /^#/ { next }
  n == 0 && tolower($1) == "sample" { next }
  { n++; if (n == id) { print $1 "\t" $2 "\t" $3; exit } }
' "$SAMPLES_TSV")

[[ -n "$LINE" ]] || { echo "ERROR: 清单中不存在第 ${SLURM_ARRAY_TASK_ID} 个样本"; exit 1; }
IFS=$'\t' read -r SAMPLE R1_RAW R2_RAW <<< "$LINE"
[[ "$R1_RAW" = /* ]] || R1_RAW="$BASE/$R1_RAW"
[[ "$R2_RAW" = /* ]] || R2_RAW="$BASE/$R2_RAW"

RES=$BASE/results
OUT_RAWQC=$RES/01_raw_fastqc/$SAMPLE
OUT_TRIM=$RES/02_trimmed/$SAMPLE
OUT_TRIMQC=$RES/02_trimmed_fastqc/$SAMPLE
OUT_ASM=$RES/03_assembly/$SAMPLE
OUT_CHECKM=$RES/04_checkm/$SAMPLE
OUT_SUM=$RES/05_summary

echo "HOSTNAME: $(hostname) | START: $(date)"
echo "ARRAY_TASK_ID: ${SLURM_ARRAY_TASK_ID} | SAMPLE: $SAMPLE | CPUS: $THREADS"
for f in "$R1_RAW" "$R2_RAW"; do
  [[ -s "$f" ]] || { echo "ERROR: 缺少输入 $f"; exit 1; }
done

if [[ -s "$ADAPTER_DIR/TruSeq3-PE-2.fa" ]]; then
  ADAPTER=$ADAPTER_DIR/TruSeq3-PE-2.fa
elif [[ -s "$ADAPTER_DIR/TruSeq3-PE.fa" ]]; then
  ADAPTER=$ADAPTER_DIR/TruSeq3-PE.fa
else
  echo "ERROR: $ADAPTER_DIR 下未找到 TruSeq3-PE*.fa"; exit 1
fi

echo "===== STEP 1/6: FastQC raw ====="
(
  source /path/to/miniconda3/bin/activate /path/to/env/fastqc
  command -v fastqc
  fastqc --version
  rm -rf "$OUT_RAWQC"
  mkdir -p "$OUT_RAWQC"
  fastqc -t "$THREADS" --extract -o "$OUT_RAWQC" "$R1_RAW" "$R2_RAW"
  : > "$OUT_RAWQC/fastqc_summary_merged.txt"
  for s in "$OUT_RAWQC"/*_fastqc/summary.txt; do
    [[ -s "$s" ]] || { echo "ERROR: 缺少 summary.txt"; exit 1; }
    echo "--- $(basename "$(dirname "$s")") ---" >> "$OUT_RAWQC/fastqc_summary_merged.txt"
    cat "$s" >> "$OUT_RAWQC/fastqc_summary_merged.txt"
    echo "" >> "$OUT_RAWQC/fastqc_summary_merged.txt"
  done
)

echo "===== STEP 2/6: Trimmomatic ====="
(
  source /path/to/miniconda3/bin/activate /path/to/env/trimmomatic
  command -v trimmomatic
  trimmomatic -version
  rm -rf "$OUT_TRIM"
  mkdir -p "$OUT_TRIM"
  export JAVA_TOOL_OPTIONS="-Xmx8g"
  trimmomatic PE -threads 4 -phred33 \
    "$R1_RAW" "$R2_RAW" \
    "$OUT_TRIM/${SAMPLE}_R1.paired.fq.gz" "$OUT_TRIM/${SAMPLE}_R1.unpaired.fq.gz" \
    "$OUT_TRIM/${SAMPLE}_R2.paired.fq.gz" "$OUT_TRIM/${SAMPLE}_R2.unpaired.fq.gz" \
    ILLUMINACLIP:"$ADAPTER":2:30:10 \
    LEADING:3 TRAILING:3 SLIDINGWINDOW:4:20 MINLEN:50 \
    2> "$OUT_TRIM/trim_stats.log"
  cat "$OUT_TRIM/trim_stats.log"
)

TRIM_R1=$OUT_TRIM/${SAMPLE}_R1.paired.fq.gz
TRIM_R2=$OUT_TRIM/${SAMPLE}_R2.paired.fq.gz
for f in "$TRIM_R1" "$TRIM_R2"; do
  [[ -s "$f" ]] || { echo "ERROR: 缺少修剪输出 $f"; exit 1; }
done

echo "===== STEP 3/6: FastQC trimmed ====="
(
  source /path/to/miniconda3/bin/activate /path/to/env/fastqc
  command -v fastqc
  rm -rf "$OUT_TRIMQC"
  mkdir -p "$OUT_TRIMQC"
  fastqc -t "$THREADS" --extract -o "$OUT_TRIMQC" "$TRIM_R1" "$TRIM_R2"
  : > "$OUT_TRIMQC/fastqc_summary_merged.txt"
  for s in "$OUT_TRIMQC"/*_fastqc/summary.txt; do
    [[ -s "$s" ]] || { echo "ERROR: 缺少 summary.txt"; exit 1; }
    echo "--- $(basename "$(dirname "$s")") ---" >> "$OUT_TRIMQC/fastqc_summary_merged.txt"
    cat "$s" >> "$OUT_TRIMQC/fastqc_summary_merged.txt"
    echo "" >> "$OUT_TRIMQC/fastqc_summary_merged.txt"
  done
)

echo "===== STEP 4/6: Shovill ====="
(
  source /path/to/miniconda3/bin/activate /path/to/env/shovill
  command -v shovill seqkit
  shovill --version
  seqkit version
  shovill --outdir "$OUT_ASM" --R1 "$TRIM_R1" --R2 "$TRIM_R2" \
    --cpus "$THREADS" --ram "$SHOVILL_RAM" --force
  [[ -s "$OUT_ASM/contigs.fa" ]] || { echo "ERROR: contigs.fa 未生成"; exit 1; }
  seqkit stats -a "$OUT_ASM/contigs.fa" | tee "$OUT_ASM/assembly_stats.txt"
)

echo "===== STEP 5/6: CheckM v1.4.0 ====="
(
  source /path/to/miniconda3/bin/activate /path/to/env/checkm
  python --version
  for tool in checkm prodigal gplace; do
    command -v "$tool" || { echo "ERROR: 缺少 $tool"; exit 1; }
  done
  mkdir -p "$OUT_CHECKM"
  checkm lineage_wf -t "$THREADS" -x fa "$OUT_ASM" "$OUT_CHECKM"
  if [[ -s "$OUT_CHECKM/lineage.ms" ]]; then
    checkm qa -o 2 -f "$OUT_CHECKM/checkm_qa.tsv" --tab_table -t "$THREADS" \
      "$OUT_CHECKM/lineage.ms" "$OUT_CHECKM"
  elif [[ -s "$OUT_CHECKM/lineage.ms.gz" && -s "$OUT_CHECKM/quality_report.tsv" ]]; then
    echo "WARN: lineage.ms 已压缩，回退复制 quality_report.tsv"
    cp "$OUT_CHECKM/quality_report.tsv" "$OUT_CHECKM/checkm_qa.tsv"
  else
    echo "ERROR: 缺少 lineage.ms 或 quality_report.tsv"; exit 1
  fi
)

echo "===== STEP 6/6: 单样本确定性汇总 ====="
mkdir -p "$OUT_SUM"
"$PY_BIN" "$BASE/skills/qc-assembly/scripts/summarize_assembly.py" \
  --base "$BASE" \
  --samples "$SAMPLE" \
  --out-dir "$OUT_SUM" \
  --prefix "${SAMPLE}_auto"

echo "ALL STEPS DONE: $(date)"
