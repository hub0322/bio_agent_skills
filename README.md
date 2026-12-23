# bio-agent-skills

面向 HPC（SLURM）集群的 **生信 AI Skill 调度原型**：将细菌基因组标准分析流程改造为可按需加载、带安全护栏与确定性汇总的 `SKILL.md` 模块，保障大模型驱动分析时的输出稳定性。

> 说明：本仓库为**脱敏公开展示版**，已移除内部集群分区/账号/路径、API Key 与原始/未发表测序数据；可在无 API Key、无 SLURM 集群的本地环境直接运行离线 Mock 测试。

## 架构总览

```text
用户一句话需求
   │
   ▼
agent.py（调度核心：OpenAI 兼容 Function Calling，单轮 ≤30 步）
   ├── 启动仅加载轻量目录卡（name + description）+ 进度本末尾（≤5,000 字符）
   ├── 9 个最小权限工具（白名单 / rawdata 只读 / 路径防穿越 / 参数防注入）
   ├── submit_slurm 代码级硬拦截 + tcflush 清缓冲 + HITL 人工 y 确认
   └── wait_slurm / check_jobs（支持 SLURM 数组作业 JobID_i 状态追踪）
          │
          ├── 按需 load_skill ──▶ skills/<flow>/
          │                        ├── SKILL.md            # SOP 与解读口径
          │                        ├── assets/*.slurm      # 通用数组模板
          │                        └── scripts/summarize_* # 纯 Python 确定性汇总
          ▼
     SLURM 计算节点（各软件独立 Conda 子 shell 隔离）
          │
          ▼
     TSV 总表 + 口径校验简报（交回 LLM 解读并 append_log 记账）
```

## 目录结构

```text
bio-agent-skills/
├── agent.py                     # 调度核心（9 工具 + 硬护栏 + Skill 加载）
├── env_profile.example.md       # 脱敏版 HPC 环境配置卡示例
├── skills/
│   ├── qc-assembly/             # FastQC → Trimmomatic → FastQC → Shovill → CheckM
│   └── prokka-annotation/       # Prokka 1.15.6（barrnap 1.10.5 / aragorn）+ MIMAG 判定
├── examples/                    # 标准 Tab 样本清单模板与端到端交互摘录
├── docs/lessons_learned.md      # 6 个真实稳定性踩坑与工程修复复盘
└── tests/test_offline.py        # 免 API / 免集群的离线回归测试
```

## 核心设计亮点

| 维度 | 做法 | 解决的问题 |
|---|---|---|
| **流程 Skill 化** | `SKILL.md` 元数据 + 正文 + 配套模板/脚本，通过 `load_skill` 渐进式加载 | 缓解系统提示词膨胀；新增分析流程通常无需修改 `agent.py` |
| **输出稳定性治理** | 纯 Python 标准库汇总脚本接管指标提取、配对分母与 rRNA 长度阈值判定 | 规避 LLM 读反 `Q3` 分位方向、漏看分母及新版工具缺 `partial` 标签造成的误判 |
| **安全护栏与 HITL** | 目录白名单、`rawdata/` 只读、资源上限（≤64G/16核）、`squeue` 防重、已知 CLI 参数陷阱硬拦截 + 人工 `y` 确认 | 防止模型走神提交错误参数、误删原始数据或并发踩踏目录 |
| **工程容错与可测性** | `read_file` 区间翻页、SLURM 数组并发限流（`--array=1-N%K`）、离线 Mock 回归测试 | 解决长文件截断重试死循环，方便低成本验证规则是否生效 |

## 试点验证（3 株细菌草图，已脱敏）

在 3 株试点基因组上跑通 6 阶段端到端分析（FastQC / Trimmomatic / Shovill / CheckM v1.4.0 / Prokka 1.15.6）：
- **批处理效率**：Prokka 单份数组作业（`--array=1-3%3`）并发完成，单任务耗时约 **4.3–4.6 分钟**、峰值内存约 **1 GB**。
- **分析产出**：完整度 **99.73%–100.00%**、污染度 **0.45%–0.84%**、CDS **5,231–5,400**；按修订后的长度阈值正确识别截短 rRNA 与 MIMAG 草图等级，并辅助定位出高 GC 候选可移动片段。
- **稳定性拦截**：提交前主动拦截上游样本清单分隔符缺失（149 B vs 153 B），避免无效算力开销。

详见 [docs/lessons_learned.md](docs/lessons_learned.md)。

## 快速体验（零费用离线自检）

无需 DeepSeek API Key，也无需安装 SLURM：

```bash
python3 -m py_compile agent.py skills/*/scripts/*.py tests/test_offline.py
python3 tests/test_offline.py
```

若要部署到真实 HPC 集群：参考 `env_profile.example.md` 替换 `agent.py` 和 `skills/*/assets/*.slurm` 中的占位符，配置环境变量 `DEEPSEEK_API_KEY` 后运行 `python3 agent.py`。

## 后续演进方向

- 将 `load_skill` 与确定性汇总脚本封装为 **FastAPI / MCP Server**，配合容器化环境便于平台侧部署与调用；
- 流程彻底定型后，可将执行层模板对接 **Snakemake / Nextflow** 以获得更细粒度的 DAG 断点续跑能力。

## License

MIT
