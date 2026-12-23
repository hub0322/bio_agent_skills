# 端到端交互示例（脱敏摘录）

启动 `python agent.py` 后，系统提示词仅加载 `skills/` 目录卡（`name` + `description`）。

## 用户输入

> 请按 `prokka-annotation` 流程用 1 份 SLURM 数组作业并发注释 `results/samples_prokka.tsv` 中的 3 株菌，跑完后检查日志、汇总 3 株菌对比并给出 MIMAG 判定。

## Agent 执行轨迹

1. `load_skill({"skill_name": "prokka-annotation"})` → 读取操作规程与配套模板路径。
2. `list_dir` / `read_file` → 检查输入 `contigs.fa`、CheckM 报告与样本清单格式。
   - 真实运行中曾在此步发现上游清单缺失 4 个 Tab 分隔符（149 B vs 153 B），主动中止并提示修正后再继续，避免 3 个子任务白跑。
3. `write_file` → 基于 `assets/prokka_array.slurm` 生成 1 份 `--array=1-3%3` 脚本。
4. `submit_slurm` → 通过集群参数、资源上限、`squeue` 查重与参数陷阱硬拦截，清空缓冲后等待人工输入 `y` 放行。
5. `wait_slurm` → 每 15 秒轮询 `sacct`，跟踪 `JobID_1/_2/_3` 全部到达 `COMPLETED`（约 4.3–4.6 min/株，峰值内存约 1 GB）。
6. `read_file` → 直接读取确定性脚本 `summarize_prokka.py` 产出的 `*_brief.txt`，而非让大模型心算或通读长日志。
7. `append_log` → 追加记录到 `results/project_log.md`，输出带口径说明的 3 株对比表。
