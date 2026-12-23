# HPC 环境配置卡（脱敏示例）

使用前请在本地复制为实际环境说明，并替换 `agent.py` 及 `skills/*/assets/*.slurm` 中的占位符：

- 分区：`YOUR_PARTITION`
- QOS：`YOUR_QOS`
- 计费账号：`YOUR_ACCOUNT`
- Conda 安装路径：`/path/to/miniconda3`
- 分析环境目录：`/path/to/env/<env_name>`
- 工作根目录：`/path/to/bio_agent`

| 环境名 | 核心工具 | 用途 |
|---|---|---|
| `bioagent` | Python 3.10+ / OpenAI SDK | 运行 `agent.py` 调度核心 |
| `fastqc` | FastQC 0.12.1 | 原始与修剪后读段质控 |
| `trimmomatic` | Trimmomatic 0.41 | 双端接头与低质量修剪 |
| `shovill` | Shovill 1.4.2 / SPAdes 3.15.5 / seqkit v2.14.0 | 短读细菌基因组组装与统计 |
| `checkm` | CheckM v1.4.0 | 完整度与污染度质评 |
| `prokka` | Prokka 1.15.6 / barrnap 1.10.5 / aragorn | 结构/功能注释与 rRNA/tRNA 检测 |
