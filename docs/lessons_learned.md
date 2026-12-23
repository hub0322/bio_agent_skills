# 稳定性踩坑与工程修复复盘

构建这套原型最有价值的经验，不是“让大模型调了 API”，而是在真实集群运行中遇到的 6 类翻车场景及对应修复机制：

| # | 遇到的真实问题 | 根因定位 | 工程修复 |
|---|---|---|---|
| 1 | 系统提示词膨胀、新增流程要改 `agent.py` | 所有软件参数和避坑细则都写死在主提示词里 | 引入 `SKILL.md` 三层架构（目录卡 → 正文 SOP → `assets/`/`scripts/`），通过 `load_skill` 按需加载 |
| 2 | LLM 读反 `seqkit` `Q3` 方向、遗漏 CheckM `Strain heterogeneity` 配对分母 | 让概率模型口算和推断统计口径 | 把解析、分母核算与异常标记下沉到纯 Python 脚本（`summarize_assembly.py`、`summarize_prokka.py`），输出明确说明（如 `1/8 multicopy pairs with AAI>=90%`） |
| 3 | 新版 Prokka 1.15.6 / barrnap 1.10.5 未标注 `partial`，掩盖截短 16S/23S rRNA | 仅依赖 GFF `product=` 文本关键词判断是否完整 | 升级为“文本标签 + 近全长阈值启发式（`5S≥95 / 16S≥1,200 / 23S≥2,300 bp`）”双判定，并在简报中强制列出 `max=` 长度 |
| 4 | 读取较长 `.py` 脚本被截断后，模型反复加大 `lines` 重读直至撞上 30 步上限 | `read_file` 硬截在 6,000 字符且无翻页参数 | 放宽至 10,000 字符并新增 `mode="range"` / `start_line`；截断提示直接指引“勿加大 `lines`，请翻页” |
| 5 | 提交数组作业前上游 `samples_prokka.tsv` 丢失 4 个 Tab 字符（149 B vs 153 B） | 复制 heredoc 时字面量 Tab 被吞 | `SKILL.md` 强制预检清单，Agent 在 `submit_slurm` 前拦截；示例脚本改用 `printf '\t'` 生成 |
| 6 | SLURM 数组作业无法被单 JobID 轮询识别；模板混入 Markdown 转义残留 | `sacct` 将数组展开为 `JobID_i`；人工粘贴带出 `\vert` / `\%` | 升级 `wait_slurm` 支持 `JobID_i` 聚合状态并新增只读 `check_jobs` 工具；增加 `bash -n` 与残留字符体检 |
