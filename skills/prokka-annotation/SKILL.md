---
name: prokka-annotation
description: 对细菌组装基因组（results/03_assembly/<样本>/contigs.fa）使用 Prokka 1.15.6 执行结构与功能注释、barrnap 1.10.5 rRNA 检测、aragorn tRNA 检测，并结合 CheckM 结果完成确定性汇总与 MIMAG 草图等级判定。当用户要求对菌株做 Prokka 注释、基因预测、统计 rRNA/tRNA 或补全 MIMAG 判定时使用；不要用于原始测序质控/组装（qc-assembly）。
---

# 细菌基因组 Prokka 注释与 MIMAG 汇总流程（prokka-annotation）

## 1. 环境与配套文件
- `prokka` (1.15.6)：`~/env/prokka`（含 `barrnap` 1.10.5、`aragorn`、`prodigal`、`blastp`、`hmmscan`）
- 内置库：`/path/to/env/prokka/db`
  - `Genera` 仅含 `Enterococcus`、`Escherichia`、`Staphylococcus`（**不含 `Vibrio`**），因此**不要加 `--usegenus`**；使用 `--kingdom Bacteria --gcode 11`。
- 推荐资源：`--cpus-per-task=8 --mem=16G`，多样本使用 SLURM 数组作业并加并发上限（如 `--array=1-N%3`）。
- 汇总解释器：`/path/to/miniconda3/bin/python`

## 2. 标准执行步骤（优先复用数组模板，不要逐株生成多份脚本）
1. 先用 `list_dir` / `read_file` 确认待注释清单（如 `results/samples_prokka.tsv`，tab 分隔两列：`samplecontigs_fa`，可带表头）及对应 `contigs.fa` 是否存在；若无清单则用 `write_file` 生成。
2. 用 `read_file` 读取 `skills/prokka-annotation/assets/prokka_array.slurm`，仅修改 `--job-name`、`--array=1-N%K`（N 为样本行数）和 `SAMPLES_TSV` 路径，写入 `scripts/prokka_<批次>.slurm` 后直接调用 `submit_slurm` 等人工确认（不要先用文字贴出整份脚本）。
3. 提交后调用 `wait_slurm` 等待数组作业全部结束；随后检查各子任务的 `.err` 末尾（Prokka 自身会生成 `.err` 验证文件，注意区分程序报错与正常的 `tbl2asn`/表格告警）。
4. 若需多株合并对比，读取或生成汇总简报 `results/05_summary/prokka_batch_brief.txt`（可通过轻量脚本运行 `summarize_prokka.py --samples-file <清单>`，或请用户在终端直接运行），确认非空后用 `append_log` 逐株登记（`step=06_prokka`）。

## 3. 本集群实测参数与避坑
- **过滤长度**：默认加 `--mincontiglen 200`（仅丢弃 <200 bp 碎片，保留 `500–999 bp` 可能含局部 ORF、IS 边界或抗性/MGE 片段的序列；一般不建议注释阶段直接砍到 1 kb）。
- **`--locustag`**：Prokka 对连字符 `-` 敏感，模板会自动将样本名里的非字母数字字符替换为 `_`（如 `Strain-A` → `Strain_A`）。
- **可选 `--rfam`**：内置库已含 `CMs`（Archaea/Bacteria/Viruses）；默认关闭以加快速度，如需额外 `misc_RNA`/ncRNA 搜索再加。
- **不加 `--compliant`**：保留 Shovill 原始 contig ID（如 `contig00001`），方便与 `qc-assembly` 的 GC 偏离 contig 统计直接对应。
- **环境隔离**：`prokka` 必须在子 shell `( ... )` 内通过 `source /path/to/miniconda3/bin/activate /path/to/env/prokka` 激活。

## 4. 指标解读口径（以 `*_brief.txt` 预计算结果为准）
- **MIMAG 高质量草图标准**：完整度 >90%、污染度 <5%，且同时检出 **5S、16S、23S rRNA** 和 **≥18 个 tRNA**。
  - 新版 Prokka 1.15.6 / barrnap 1.10.5 可能不在 `product=` 中写 `partial`，汇总脚本已改为同时按长度阈值（`5S≥95 bp / 16S≥1200 bp / 23S≥2300 bp`）识别截短副本；**汇报时必须列出 `max=` 长度并区分“检出”与“近全长”**，不得把存在截短 rRNA 的结果误称“完整基因组”。
- **假定蛋白比例（hypothetical%）**：作为功能注释丰度的参考；高比例常见于缺乏近缘属特异库（如非三大内置属），后续可接 `eggnog_mapper` 深化注释。
- **GC 偏离 contig（>1 kb，GC <42% 或 >49%）**：结合其上注释出的基因（如转座酶、整合酶、质粒复制/接合基因或防御系统等），辅助判断是否为质粒、基因组岛或 MGE。
