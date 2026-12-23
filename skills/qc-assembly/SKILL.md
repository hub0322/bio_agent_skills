---
name: qc-assembly
description: 对细菌 Illumina 双端短读数据（rawdata/*_R1/R2.fq.gz）执行原始 FastQC、Trimmomatic 修剪、修剪后 FastQC、Shovill 组装、CheckM v1.4.0 质评与确定性统计汇总。当用户要求质控、修剪、组装、评估原始测序菌株，或汇总已有组装/质评结果时使用；不要用于注释（如 Prokka）或物种 ANI 比对。
---

# 细菌短读质控、组装与 CheckM 质评流程（qc-assembly）

## 1. 环境与配套文件
- `fastqc` (0.12.1)：`~/env/fastqc`
- `trimmomatic` (0.41 + OpenJDK 25)：`~/env/trimmomatic`，接头优先用 `TruSeq3-PE-2.fa`（缺失则回退 `TruSeq3-PE.fa`）
- `shovill` (1.4.2 / SPAdes 3.15.5 / `seqkit` v2.14.0)：`~/env/shovill`
- `checkm` (v1.4.0，底层 `pyhmmer` + `gtdb-gplace`，无独立 `hmmsearch`/`pplacer`)：`~/env/checkm`，数据库已在 `~/.checkm` 配好（不在白名单内，不必调用 `list_dir` 查看）
- 推荐资源：`--cpus-per-task=8 --mem=32G`，多样本用 SLURM 数组作业并加并发上限（如 `--array=1-N%4`）
- Python 汇总解释器：`/path/to/miniconda3/bin/python`

## 2. 标准执行步骤（优先复用配套文件，不要从头重写 bash）
1. **新跑批次**：先用 `list_dir` / `find_files` 确认 `rawdata/` 下待跑样本的真实 R1/R2 文件名与接头文件；用 `write_file` 生成样本清单 `results/samples_<批次>.tsv`（tab 分隔三列：`sampler1r2`，可带表头）。
2. 用 `read_file` 读取 `skills/qc-assembly/assets/pipeline_array.slurm`，仅修改 `--job-name`、`--array=1-N%K`（N 为样本行数）和 `SAMPLES_TSV` 路径，写入 `scripts/qc_asm_<批次>.slurm` 后直接调用 `submit_slurm` 等待人工确认（不要先用文字贴出整份脚本）。
3. 模板内部已让每个子任务在末尾调用 `scripts/summarize_assembly.py` 生成单样本 `results/05_summary/<样本>_auto_brief.txt`；若需多株合并对比，可提交一个轻量汇总脚本（1 核 2G）运行 `summarize_assembly.py --samples-file <清单>`（或 `--samples S1 S2 ...`），或请用户在终端直接运行。
4. **仅汇总已有结果（不重跑流程）**：先用 `list_dir` 查看 `results/05_summary/`，若已有 `*_brief.txt` 则直接 `read_file` 读取；否则按第 3 条生成简报后再汇报，并为新结果调用 `append_log`。

## 3. 本集群实测避坑（必须遵守）
- **环境隔离**：5 个阶段各自包进独立 bash 子 shell `( ... )` 内激活 conda 环境，防止 OpenJDK 25 / 11 与 Python 3.13 串台。
- **FastQC `--extract`**：运行前必须先 `rm -rf` 清理目标输出目录（避免重跑报 `Failed to make dir for Images`）；注意勿与同名运行中作业并发。
- **Trimmomatic**：严禁加 `-trimlog`；子 shell 内必须设置 `export JAVA_TOOL_OPTIONS="-Xmx8g"` 并用 `-threads 4`（实测 8 线程在默认 JVM 堆下易 OOM）。
- **Shovill**：输入已修剪的 `paired.fq.gz` 时不加 `--trim`；加 `--force`（不要提前 `mkdir -p` 建 `--outdir` 后又不加 `--force`）；`--ram` 比 SLURM `--mem` 少 4G；末尾跑 `seqkit stats -a contigs.fa`。
- **CheckM v1.4.0**：不要执行 `checkm --version`；`lineage_wf` 不接受 `--tab_table -f`，需拆为 `checkm lineage_wf -t <cpus> -x fa <in> <out>`（`-x fa` 避开 `spades.fasta`）+ `checkm qa -o 2 -f <out>/checkm_qa.tsv --tab_table -t <cpus> <out>/lineage.ms <out>`（若 `lineage.ms` 已自动压成 `.gz` 且 `quality_report.tsv` 非空，回退复制为 `checkm_qa.tsv`）。

## 4. 指标解读口径（以 `*_brief.txt` 预计算结果为准）
- **`seqkit stats -a` 的 Q1/Q2/Q3**：按长度升序计算，**数值越大表示长 contig 越多、短碎片占比越低**；对比多株时必须区分“短碎片占比”与“绝对条数”。
- **`shovill.corrections` 为 0 B**：必须先核对 `shovill.log` 中是否有 `pilon` 相关记录，不能直接写“未运行”。
- **CheckM `Strain heterogeneity`**：汇报百分比时必须同时给出多拷贝计数（`0/1/2/3/4/5+`）与配对分母（如 `1/8 multicopy pairs with AAI>=90%`，指多拷贝配对中高度相似的比例），不得仅凭百分比下“偏高/污染”结论。
- **CheckM `GC std`**：仅统计 `>1 kb` 的 contig；低污染下升高时优先排查 `>1 kb` 高/低 GC 偏离片段（质粒、基因组岛、MGE 等）。
- **MIMAG 表述**：未检出 5S/16S/23S rRNA 与 ≥18 个 tRNA 前，只能表述为“完整度和污染度达到高质量草图门槛”。
