import builtins
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from openai import OpenAI

try:
    import termios
except ImportError:
    termios = None

HOME = Path.home().resolve()
BASE = (HOME / "bio_agent").resolve()
PROJECT_LOG = (BASE / "results" / "project_log.md").resolve()
SKILLS_DIR = (BASE / "skills").resolve()
READ_ROOTS = [
    BASE,
    (HOME / "env").resolve(),
    Path("/path/to/public_db").resolve(),
]
WRITE_ROOTS = [(BASE / "scripts").resolve(), (BASE / "results").resolve()]
BLOCKED_EXTS = {".gz", ".zip", ".bam", ".bai", ".tar", ".bz2", ".xz", ".fq", ".fastq"}
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "PREEMPTED", "DEADLINE"}


def resolve_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    return (p if p.is_absolute() else BASE / p).resolve()


def in_roots(p: Path, roots: list[Path]) -> bool:
    return any(p == r or r in p.parents for r in roots)


def _logical_lines(text: str) -> list[str]:
    """去掉注释行并合并反斜杠续行，便于跨行校验命令。"""
    buf = ""
    out = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if raw.rstrip().endswith("\\"):
            buf += raw.rstrip()[:-1] + " "
        else:
            buf += raw
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def list_dir(path: str = ".") -> str:
    p = resolve_path(path)
    if not in_roots(p, READ_ROOTS):
        return f"拒绝访问：只允许查看 ~/bio_agent、~/env 和公共数据库目录（收到 {p}）"
    if not p.is_dir():
        return f"不是有效目录：{p}"
    entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    lines = []
    for e in entries[:100]:
        if e.is_dir():
            lines.append(f"[DIR]  {e.name}/")
        elif e.exists():
            size = e.stat().st_size
            size_str = f"{size/1024/1024:.1f} MB" if size >= 1024 * 1024 else f"{size} B"
            lines.append(f"[FILE] {e.name} ({size_str})")
        else:
            lines.append(f"[BROKEN_LINK] {e.name}")
    if len(entries) > 100:
        lines.append(f"... 共 {len(entries)} 项，仅显示前 100 项")
    return "\n".join(lines) or "(空目录)"


def find_files(path: str, pattern: str = "*", max_depth: int = 6) -> str:
    root = resolve_path(path)
    if not in_roots(root, READ_ROOTS):
        return f"拒绝访问：不允许搜索 {root}"
    if not root.is_dir():
        return f"不是有效目录：{root}"
    max_depth = max(1, min(int(max_depth), 8))
    hits = []
    for cur, dirs, files in os.walk(root):
        depth = len(Path(cur).relative_to(root).parts)
        if depth >= max_depth:
            dirs[:] = []
        else:
            dirs[:] = [d for d in sorted(dirs) if d not in {".git", "__pycache__"}]
        for name in sorted(files):
            if fnmatch.fnmatch(name.lower(), pattern.lower()):
                hits.append(str(Path(cur) / name))
                if len(hits) >= 50:
                    return "\n".join(hits) + "\n... (已达 50 条上限)"
    return "\n".join(hits) or f"在 {root} 下未匹配到 {pattern}"


def read_file(path: str, mode: str = "tail", lines: int = 80, start_line: int = 1) -> str:
    p = resolve_path(path)
    if not in_roots(p, READ_ROOTS):
        return f"拒绝访问：不允许读取 {p}"
    if not p.is_file():
        return f"找不到文件：{p}"
    if p.suffix.lower() in BLOCKED_EXTS:
        return f"拒绝读取二进制或原始测序文件：{p.name}"
    max_chars = 10000
    n = max(1, min(int(lines), 300))
    all_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(all_lines)
    if total == 0:
        return "(空文件)"
    if mode == "all":
        s_idx, e_idx = 0, total
    elif mode in {"head", "range"}:
        s_idx = max(0, int(start_line) - 1)
        if s_idx >= total:
            return f"(行号超出范围：文件共 {total} 行，请求 start_line={start_line})"
        e_idx = min(total, s_idx + n)
    else:
        s_idx, e_idx = max(0, total - n), total

    selected = all_lines[s_idx:e_idx]
    chunk = "\n".join(selected)
    truncated_char = False
    if len(chunk) > max_chars:
        truncated_char = True
        acc, size = [], 0
        it = reversed(selected) if mode == "tail" else selected
        for ln in it:
            add = len(ln) + (1 if acc else 0)
            if size + add > max_chars:
                if not acc:
                    acc.append(ln[-max_chars:] if mode == "tail" else ln[:max_chars])
                break
            acc.append(ln)
            size += add
        if mode == "tail":
            acc.reverse()
            s_idx = e_idx - len(acc)
        else:
            e_idx = s_idx + len(acc)
        chunk = "\n".join(acc)

    if s_idx > 0 or e_idx < total:
        if mode == "tail" and s_idx > 0:
            note = f"共 {total} 行，当前显示第 {s_idx + 1}-{e_idx} 行（尾部）；如需更早内容请用 mode='range', start_line=1"
        elif e_idx < total:
            reason = f"单次 {max_chars} 字符上限" if truncated_char else "行数窗口"
            note = (
                f"共 {total} 行，当前显示第 {s_idx + 1}-{e_idx} 行（因{reason}截断）；"
                f"不要加大 lines，请改用 mode='range', start_line={e_idx + 1} 继续翻页"
            )
        else:
            note = f"共 {total} 行，当前显示第 {s_idx + 1}-{e_idx} 行"
        return f"{chunk}\n... ({note})"
    return chunk


def write_file(path: str, content: str) -> str:
    p = resolve_path(path)
    if not in_roots(p, WRITE_ROOTS):
        return f"拒绝写入：只允许写入 ~/bio_agent/scripts/ 或 ~/bio_agent/results/（收到 {p}）"
    if p == PROJECT_LOG:
        return "拦截：禁止用 write_file 覆盖 project_log.md，请改用 append_log 工具追加记录"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix in {".sh", ".slurm"}:
        content = content.replace("\r\n", "\n")
    p.write_text(content, encoding="utf-8")
    return f"已写入：{p}（{len(content)} 字符）"


def append_log(
    sample: str,
    step: str,
    status: str,
    job_id: str = "-",
    output_path: str = "-",
    metrics: str = "-",
    note: str = "-",
) -> str:
    PROJECT_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not PROJECT_LOG.exists() or PROJECT_LOG.stat().st_size == 0:
        PROJECT_LOG.write_text(
            "# HPC Bio-Agent 跨窗口进度本\n\n"
            "每完成一步（或失败重试）追加一条记录；新会话启动时自动加载末尾最新片段。\n\n",
            encoding="utf-8",
        )
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    clean = lambda s: " ".join(str(s).splitlines()).strip() or "-"
    entry = (
        f"## [{ts}] {clean(sample)} | {clean(step)} | {clean(status)}\n"
        f"- JobID: {clean(job_id)}\n"
        f"- 输出: {clean(output_path)}\n"
        f"- 指标: {clean(metrics)}\n"
        f"- 备注: {clean(note)}\n\n"
    )
    with PROJECT_LOG.open("a", encoding="utf-8") as fh:
        fh.write(entry)
    return f"已追加进度到 {PROJECT_LOG}（{sample} | {step} | {status}）"


def submit_slurm(script_path: str) -> str:
    p = resolve_path(script_path)
    if not in_roots(p, [(BASE / "scripts").resolve()]):
        return f"拦截：只能提交 ~/bio_agent/scripts/ 下的脚本（收到 {p}）"
    if not p.is_file():
        return f"找不到脚本：{p}"
    text = p.read_text(encoding="utf-8", errors="replace")

    for req in ("--partition=YOUR_PARTITION", "--qos=YOUR_QOS", "--account=YOUR_ACCOUNT"):
        if req not in text:
            return f"拦截：缺少 HPC 必需参数 {req}"

    mem_m = re.search(r"^#SBATCH\s+--mem(?:=|\s+)(\d+)([KMGTP]?)(?:B?)\b", text, re.M | re.I)
    if not mem_m:
        return "拦截：请在 #SBATCH 中明确写出 --mem=（如 --mem=8G）"
    unit = (mem_m.group(2) or "M").upper()
    mult = {"K": 1 / (1024 * 1024), "M": 1 / 1024, "G": 1, "T": 1024, "P": 1024 * 1024}
    mem_gb = int(mem_m.group(1)) * mult[unit]
    if mem_gb > 64:
        return f"拦截：申请内存 {mem_gb:.1f}G 超过安全上限 64G，请调小或请人工处理"

    cpu_m = re.search(r"^#SBATCH\s+--cpus-per-task(?:=|\s+)(\d+)\b", text, re.M)
    if cpu_m and int(cpu_m.group(1)) > 16:
        return f"拦截：cpus-per-task={cpu_m.group(1)} 超过安全上限 16"

    logical_lines = _logical_lines(text)
    all_code = "\n".join(logical_lines)

    for idx, ln in enumerate(logical_lines):
        if "rawdata" in ln and (
            re.search(r"\b(rm|mv|chmod|chown|truncate|unlink)\b", ln)
            or re.search(r">+\s*\S*rawdata", ln)
        ):
            return f"拦截：检测到可能修改或删除 rawdata 的命令：{ln}"

        segs = re.split(r"(?:&&|\|\||;|\|)", ln)
        for s_idx, seg in enumerate(segs):
            seg = seg.strip()
            if not seg or re.match(r"^\s*echo\b", seg):
                continue

            prior_lines = logical_lines[:idx] + segs[:s_idx]
            prior_code = "\n".join(prior_lines)

            if re.search(r"\btrimmomatic\b", seg, re.I) and re.search(r"(?:^|\s)-trimlog(?:\s|=|$)", seg):
                return "拦截：Trimmomatic 禁止加 -trimlog（单样本日志可达数百 MB，容易撑爆磁盘）"

            if re.search(r"\btrimmomatic\s+(?:PE|SE)\b", seg, re.I):
                has_xmx = bool(
                    re.search(r"(?:JAVA_TOOL_OPTIONS|_JAVA_OPTIONS)\s*=\s*['\"]?[^'\"\n]*-Xmx\d+[kKmMgG]\b", prior_code)
                    or re.search(r"-Xmx\d+[kKmMgG]\b", seg)
                )
                if not has_xmx:
                    return '拦截：Trimmomatic 运行前需在子 shell 内设置 export JAVA_TOOL_OPTIONS="-Xmx8g"（避免默认 JVM 堆溢出 OOM）'
                th_m = re.search(r"(?:^|\s)-threads(?:\s|=)+(\d+)\b", seg)
                if th_m and int(th_m.group(1)) > 4:
                    return f"拦截：Trimmomatic -threads {th_m.group(1)} 偏高（实测 8 线程易 OOM），请改为 -threads 4"

            if re.search(r"\bfastqc\b", seg) and re.search(r"(?:^|\s)--extract(?:\s|$)", seg):
                out_m = re.search(r"(?:^|\s)(?:-o|--outdir)(?:\s|=)+['\"]?([^\s'\"]+)['\"]?", seg)
                if out_m:
                    raw_out = out_m.group(1).rstrip("/")
                    candidates = [raw_out]
                    vm = re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", raw_out)
                    if vm:
                        candidates.append(vm.group(1))
                    cleaned = any(
                        re.search(r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*|--recursive)\b", pl)
                        and any(re.search(r"(?<![A-Za-z0-9_])" + re.escape(c) + r"(?![A-Za-z0-9_])", pl) for c in candidates)
                        for pl in prior_lines
                    )
                    if not cleaned:
                        return f"拦截：FastQC --extract 前必须先 rm -rf 清理目标目录 {raw_out}（避免重跑报 Failed to make dir for Images；切勿动 rawdata）"

            if re.search(r"\bcheckm\s+--version\b", seg):
                return "拦截：CheckM v1.4.0 不支持 checkm --version（在 set -e 下会直接退出），请改用 command -v checkm 和 python --version"

            if re.search(r"\bcheckm\s+lineage_wf\b", seg):
                if re.search(r"(?:^|\s)(?:--tab_table|-f)(?:\s|=|$)", seg):
                    return "拦截：CheckM v1.4.0 的 lineage_wf 不接受 --tab_table 或 -f，请拆为 lineage_wf + checkm qa -o 2 -f <out>/checkm_qa.tsv --tab_table"
                if "03_assembly" in all_code and not re.search(r"(?:^|\s)(?:-x|--extension)(?:\s|=)+['\"]?fa['\"]?(?:\s|$)", seg):
                    return "拦截：评估 03_assembly/ 目录时必须在 lineage_wf 中显式指定 -x fa（避开同目录的 spades.fasta）"

            if re.search(r"\bnohup\s+conda\b", seg):
                return "拦截：nohup 无法调用 shell 函数 conda，容易误调系统 anaconda3；请写完整路径 /path/to/miniconda3/bin/conda"

    jn_m = re.search(r"^#SBATCH\s+(?:--job-name(?:=|\s+)|-J\s+)(\S+)", text, re.M)
    user = os.getenv("USER", "")
    if jn_m and user:
        job_name = jn_m.group(1).strip("'\"")
        try:
            sq = subprocess.run(
                ["squeue", "-u", user, "-h", "-o", "%i %j %T"],
                capture_output=True, text=True, check=False,
            )
            if sq.returncode == 0:
                dups = [ln.strip() for ln in sq.stdout.splitlines() if len(ln.split()) >= 2 and ln.split()[1] == job_name]
                if dups:
                    return f"拦截：已有同名作业正在排队或运行，避免 rm -rf 互相踩目录：{'; '.join(dups)}"
        except OSError:
            pass

    print("\n" + "=" * 56)
    print(f"[待确认 SLURM 脚本] {p}")
    print("-" * 56)
    print(text.rstrip())
    print("=" * 56)
    if termios is not None and sys.stdin.isatty() and input is builtins.input:
        try:
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
        except Exception:
            pass
    ans = input("确认提交？输入 y 提交；直接回车取消，或输入修改意见: ").strip()
    if ans.lower() not in {"y", "yes"}:
        return f"用户未批准提交（{p.name}）。用户反馈：{ans or '取消操作'}"

    sub = subprocess.run(["sbatch", "--parsable", str(p)], capture_output=True, text=True, check=False)
    if sub.returncode != 0:
        return f"sbatch 提交失败（{p.name}）：{sub.stderr.strip()}"
    job_id = sub.stdout.strip().split(";")[0]
    return f"提交成功（{p.name}），JobID={job_id}"


def wait_slurm(job_id: str, max_wait_min: int = 20) -> str:
    jid = str(job_id).strip()
    if not re.fullmatch(r"\d+(?:_\d+)?", jid):
        return f"无效的 JobID：{jid}"
    deadline = time.time() + max(1, min(int(max_wait_min), 120)) * 60
    last_state = ""
    while time.time() < deadline:
        q = subprocess.run(
            ["sacct", "-j", jid, "--format=JobID,State,ExitCode,MaxRSS,Elapsed", "--noheader", "--parsable2"],
            capture_output=True, text=True, check=False,
        )
        rows = [ln.split("|") for ln in q.stdout.splitlines() if ln.strip()]
        main_row = next((r for r in rows if r[0] == jid), None)
        batch_row = next((r for r in rows if r[0] == f"{jid}.batch"), None)
        if main_row and len(main_row) >= 5:
            state = main_row[1].split()[0].rstrip("+")
            if state != last_state:
                print(f"  [Job {jid}] {state}")
                last_state = state
            if state in TERMINAL:
                if batch_row and len(batch_row) >= 5 and "OUT_OF_MEMORY" in batch_row[1]:
                    state = "OUT_OF_MEMORY"
                exit_code = batch_row[2] if (batch_row and len(batch_row) >= 5 and batch_row[2] != "0:0") else main_row[2]
                max_rss = batch_row[3] if (batch_row and len(batch_row) >= 5 and batch_row[3]) else main_row[3]
                return f"JobID={jid} State={state} ExitCode={exit_code} MaxRSS={max_rss or 'N/A'} Elapsed={main_row[4]}"
        else:
            arr_rows = [r for r in rows if len(r) >= 5 and r[0].startswith(f"{jid}_") and "." not in r[0]]
            if arr_rows:
                states = [r[1].split()[0].rstrip("+") for r in arr_rows]
                summary_state = ",".join(f"{r[0].split('_', 1)[1]}:{st}" for r, st in zip(arr_rows, states))
                if summary_state != last_state:
                    print(f"  [Array {jid}] {summary_state}")
                    last_state = summary_state
                if all(st in TERMINAL for st in states):
                    sq = subprocess.run(["squeue", "-j", jid, "-h"], capture_output=True, text=True, check=False)
                    if not sq.stdout.strip():
                        details = []
                        for r, st in zip(arr_rows, states):
                            b = next((x for x in rows if len(x) >= 5 and x[0] == f"{r[0]}.batch"), None)
                            if b and "OUT_OF_MEMORY" in b[1]:
                                st = "OUT_OF_MEMORY"
                            ec = b[2] if (b and b[2] != "0:0") else r[2]
                            rss = (b[3] if (b and b[3]) else r[3]) or "N/A"
                            details.append(f"{r[0]}={st}(Exit={ec},MaxRSS={rss},Elapsed={r[4]})")
                        return f"ArrayJobID={jid} DONE | " + "; ".join(details)
        time.sleep(15)
    return f"JobID={jid} 等待超过 {max_wait_min} 分钟仍在运行（最后状态：{last_state or 'UNKNOWN'}），可继续调用 wait_slurm"


def _parse_frontmatter(md_text: str) -> tuple[dict, str]:
    """仅用标准库解析 SKILL.md 顶部的 YAML frontmatter（name / description）。"""
    text = md_text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip("'\"")
    body = text[end + 4:].lstrip("\n")
    return meta, body


def _skill_dirs() -> list[Path]:
    if not SKILLS_DIR.is_dir():
        return []
    return [d for d in sorted(SKILLS_DIR.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file()]


def scan_skills() -> str:
    """启动时仅扫描 name + description，拼成极短目录卡（渐进式加载第 1 层）。"""
    rows = []
    for d in _skill_dirs():
        meta, _ = _parse_frontmatter((d / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
        name = meta.get("name", d.name)
        desc = meta.get("description", "(无描述)")
        rows.append(f"- `{name}`（目录：`skills/{d.name}/`）：{desc}")
    return "\n".join(rows) or "(当前无可用 Skill)"


def load_skill(skill_name: str) -> str:
    """按需加载某份 SKILL.md 正文，并列出同目录下配套模板与脚本（第 2/3 层）。"""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", str(skill_name)):
        return f"无效的 skill 名称：{skill_name}"
    skill_dir = (SKILLS_DIR / skill_name).resolve()
    if not in_roots(skill_dir, [SKILLS_DIR]):
        return f"拒绝访问：{skill_name}"
    sf = skill_dir / "SKILL.md"
    if not sf.is_file():
        avail = ", ".join(d.name for d in _skill_dirs()) or "无"
        return f"找不到 Skill '{skill_name}'（当前可用：{avail}）"
    _, body = _parse_frontmatter(sf.read_text(encoding="utf-8", errors="replace"))
    extras = []
    for sub in ("assets", "scripts", "references"):
        sd = skill_dir / sub
        if sd.is_dir():
            for f in sorted(sd.iterdir()):
                if f.is_file():
                    extras.append(f"skills/{skill_name}/{sub}/{f.name}")
    extra_block = "\n".join(f"- {x}" for x in extras) or "(无配套文件)"
    return f"{body}\n\n## 可读取的配套文件（用 read_file 查看）\n{extra_block}"


def check_jobs(job_ids: str = "", recent_hours: int = 24) -> str:
    """只读查看当前用户的 SLURM 排队/运行作业与近期历史终态（squeue + sacct）。"""
    user = os.getenv("USER") or os.getenv("LOGNAME") or ""
    if not user:
        return "无法确定当前用户名（USER/LOGNAME 为空）"
    raw_ids = str(job_ids or "").replace(" ", "").strip(",")
    if raw_ids and not re.fullmatch(r"\d+(?:_\d+)?(?:,\d+(?:_\d+)?)*", raw_ids):
        return f"无效的 job_ids 格式：{job_ids}（应为逗号分隔的纯数字或数组 ID，如 2785693 或 2785693_1）"
    hours = max(1, min(int(recent_hours), 168))
    parts = []

    sq_cmd = ["squeue", "-u", user, "-o", "%.12i %.22j %.10T %.10M %.6C %.8m %R"]
    if raw_ids:
        sq_cmd.extend(["-j", raw_ids])
    sq = subprocess.run(sq_cmd, capture_output=True, text=True, check=False)
    if sq.returncode == 0:
        sq_out = sq.stdout.strip()
        parts.append("=== squeue（当前排队/运行）===\n" + (sq_out if len(sq_out.splitlines()) > 1 else "(当前无匹配排队或运行作业)"))
    elif raw_ids and "Invalid job id" in sq.stderr:
        parts.append("=== squeue（当前排队/运行）===\n(当前无匹配排队或运行作业；查询 ID 可能已结束)")
    else:
        parts.append(f"=== squeue 失败 ===\n{sq.stderr.strip()}")

    if raw_ids:
        sa_cmd = ["sacct", "-j", raw_ids, "--format=JobID,JobName%22,State,ExitCode,MaxRSS,Elapsed", "--parsable2"]
    else:
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - hours * 3600))
        sa_cmd = ["sacct", "-u", user, "-S", since, "--format=JobID,JobName%22,State,ExitCode,MaxRSS,Elapsed", "--parsable2"]
    sa = subprocess.run(sa_cmd, capture_output=True, text=True, check=False)
    if sa.returncode == 0:
        kept = [ln for ln in sa.stdout.splitlines() if ln.strip() and not ln.split("|", 1)[0].endswith(".extern")]
        if len(kept) > 40:
            kept = [kept[0]] + kept[-39:] + ["... (仅显示表头与最近 39 条)"]
        parts.append("=== sacct（作业终态记录）===\n" + ("\n".join(kept) if len(kept) > 1 else "(无匹配历史记录)"))
    else:
        parts.append(f"=== sacct 失败 ===\n{sa.stderr.strip()}")

    return "\n\n".join(parts)


TOOL_MAP = {
    "list_dir": list_dir,
    "find_files": find_files,
    "read_file": read_file,
    "write_file": write_file,
    "append_log": append_log,
    "submit_slurm": submit_slurm,
    "wait_slurm": wait_slurm,
    "load_skill": load_skill,
    "check_jobs": check_jobs,
}


def fn_schema(name: str, desc: str, props: dict, req: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS = [
    fn_schema("list_dir", "列出目录中的子目录和文件及大小（只读）", {"path": {"type": "string"}}, ["path"]),
    fn_schema("find_files", "按通配符递归查找文件（最多 50 条）", {
        "path": {"type": "string"},
        "pattern": {"type": "string", "description": "如 *TruSeq* 或 *.err"},
        "max_depth": {"type": "integer"},
    }, ["path", "pattern"]),
    fn_schema("read_file", "读取文本文件（不支持 .gz/.zip/.fq 等二进制或原始数据）；单次上限 10000 字符，遇截断请用 mode=range 和 start_line 翻页，勿盲目加大 lines", {
        "path": {"type": "string"},
        "mode": {"type": "string", "enum": ["head", "tail", "all", "range"]},
        "lines": {"type": "integer", "description": "每次读取行数，默认 80，上限 300"},
        "start_line": {"type": "integer", "description": "1-based 起始行号（用于 mode=range 或 head 翻页）"},
    }, ["path"]),
    fn_schema("write_file", "在 ~/bio_agent/scripts/ 或 results/ 下写入脚本或报告（禁止覆盖 project_log.md）", {
        "path": {"type": "string"},
        "content": {"type": "string"},
    }, ["path", "content"]),
    fn_schema("append_log", "向跨窗口进度本 results/project_log.md 追加一条记录（只追加不覆盖）", {
        "sample": {"type": "string", "description": "样本名，如 Strain-A"},
        "step": {"type": "string", "description": "步骤名，如 02_trimmomatic / 03_shovill / 04_checkm"},
        "status": {"type": "string", "description": "如 COMPLETED / FAILED / RETRY_OK"},
        "job_id": {"type": "string", "description": "SLURM JobID"},
        "output_path": {"type": "string", "description": "主要输出目录或文件"},
        "metrics": {"type": "string", "description": "真实读到的关键指标（不要编造）"},
        "note": {"type": "string", "description": "结论、异常或下次要避开的坑"},
    }, ["sample", "step", "status"]),
    fn_schema("submit_slurm", "校验并提交 ~/bio_agent/scripts/ 下的 SLURM 脚本（会打印脚本并等待人工确认）", {"script_path": {"type": "string"}}, ["script_path"]),
    fn_schema("wait_slurm", "每隔 15 秒轮询 sacct 等待作业结束", {
        "job_id": {"type": "string"},
        "max_wait_min": {"type": "integer"},
    }, ["job_id"]),
    fn_schema("load_skill", "按需加载指定流程说明书（SKILL.md）并列出其配套模板与脚本路径", {
        "skill_name": {"type": "string", "description": "Skill 目录名，如 qc-assembly"},
    }, ["skill_name"]),
    fn_schema("check_jobs", "只读查看当前用户的 SLURM 排队/运行作业与近期历史终态（squeue + sacct）", {
        "job_ids": {"type": "string", "description": "可选，逗号分隔的 JobID（支持数组 ID），如 2785693 或 2785183,2785184"},
        "recent_hours": {"type": "integer", "description": "未指定 job_ids 时回看多少小时的 sacct 记录，默认 24，上限 168"},
    }, []),
]


def load_log_tail(max_chars: int = 5000) -> str:
    if not PROJECT_LOG.is_file():
        return "(尚无历史进度记录)"
    text = PROJECT_LOG.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return "(尚无历史进度记录)"
    if len(text) <= max_chars:
        return text
    return "...(更早记录已省略，如需查看请用 read_file 读取 results/project_log.md)...\n\n" + text[-max_chars:]


def build_system_prompt() -> tuple[str, int]:
    manual_path = BASE / "env_profile.example.md"
    manual = manual_path.read_text(encoding="utf-8", errors="replace") if manual_path.is_file() else "(未找到 env_profile.example.md)"
    log_tail = load_log_tail()
    skill_catalog = scan_skills()
    prompt = f"""你是运行在 HPC 集群登录节点上的生信分析 Agent。
工作目录：{BASE}
- rawdata/：只读原始数据
- scripts/：存放你编写的 .slurm 脚本
- logs/：SLURM 输出统一写到 {BASE}/logs/%x.%j.out 和 {BASE}/logs/%x.%j.err
- results/：存放分析输出目录
- results/project_log.md：跨窗口进度本（只允许用 append_log 追加，禁止用 write_file 覆盖）

核心工作规范：
1. 动手写脚本前，先用 list_dir / find_files 确认真实输入文件、环境文件和接头文件等路径，不要猜路径。
2. 所有计算都通过 write_file 写 .slurm 脚本并用 submit_slurm 提交，脚本里包含 set -eo pipefail、command -v 检查、输出目录创建（shovill 例外，见下）。写完脚本后直接调用 submit_slurm，不要先用文字输出整份脚本询问用户确认（submit_slurm 工具端会统一打印脚本并弹窗等待人工确认 y）。
3. submit_slurm 后用 wait_slurm 等作业结束；结束后必须用 read_file 检查对应 .err/.out 日志，并用 list_dir 检查输出文件是否生成且非空。
4. 若作业失败，先查日志找原因；能修复的说明原因后改脚本重新申请提交（最多重试 2 次），否则停下汇报。
5. 如果用户取消提交并给了修改意见，按意见修改后再试。
6. 汇报结果时只引用真实读到的数字和日志原文，不编造指标。
7. 进度本纪律：每完成一个分析步骤（作业终态 + 核对日志和输出文件后），必须调用 append_log 记入 sample、step、status、job_id、output_path、metrics 和 note，再向用户汇报；失败重试也要记录失败 JobID 和原因。

通用红线（所有流程必遵守）：
- Conda 路径：脚本中激活环境统一写 `source /path/to/miniconda3/bin/activate /path/to/env/<环境名>`；若需调用 conda 本体，写 `/path/to/miniconda3/bin/conda`。
- `rawdata/` 只读；同名 SLURM 作业避免并发提交。
- 按需加载流程说明书：动手执行某类标准分析或汇总前，先调用 `load_skill` 读取对应说明书和配套文件清单（不要凭记忆猜软件参数）。

可用流程说明书（Agent Skills）：
{skill_catalog}

以下是服务器使用备忘（env_profile.example.md）：
{manual}

以下是跨窗口进度本最新记录（results/project_log.md）：
{log_tail}
"""
    return prompt, (0 if log_tail == "(尚无历史进度记录)" else len(log_tail))


def _fmt_tool_result(name: str, result: str) -> str:
    s = str(result)
    one = " | ".join(ln.strip() for ln in s.splitlines() if ln.strip())
    if name in {"submit_slurm", "wait_slurm", "append_log", "write_file", "check_jobs"}:
        return one if len(one) <= 260 else one[:260] + "..."
    lines = s.splitlines()
    preview = one if len(one) <= 140 else one[:140] + "..."
    return f"（{len(lines)} 行 / {len(s)} 字符）{preview}"


def read_user_prompt() -> str | None:
    try:
        first = input("\n你> ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已退出。")
        return None
    if not first:
        return ""
    if first == "<<<":
        print("（多行模式：粘贴后另起一行输入 >>> 结束；Ctrl+C 取消本条）")
        lines = []
        while True:
            try:
                ln = input("... ")
            except KeyboardInterrupt:
                print("\n（已取消本条多行输入）")
                return ""
            except EOFError:
                break
            if ln.strip() == ">>>":
                break
            lines.append(ln)
        return "\n".join(lines).strip()
    if first.startswith("@"):
        raw_path = first[1:].strip().strip("'\"")
        if not raw_path:
            return ""
        fp = resolve_path(raw_path)
        if not fp.is_file():
            print(f"[提示] 找不到任务文件：{fp}")
            return ""
        text = fp.read_text(encoding="utf-8", errors="replace").strip()
        print(f"[已读入任务文件] {fp}（{len(text)} 字符）")
        return text
    return first


def main():
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(errors="replace")

    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise SystemExit("还没导入 Key，请先用 read -s 导入 DEEPSEEK_API_KEY。")

    system_prompt, log_len = build_system_prompt()
    client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    messages = [{"role": "system", "content": system_prompt}]
    status_str = f"已加载进度本（{log_len} 字符）" if log_len else "进度本为空"
    print(f"HPC 极简 Bio-Agent 已启动 | {status_str} | 可用 Skill：{len(_skill_dirs())} 个")
    print("（输入 exit 退出；多行任务请用 @文件路径，或先输入 <<< 回车粘贴、独立一行 >>> 结束）")

    while True:
        user_text = read_user_prompt()
        if user_text is None:
            break
        if not user_text:
            continue
        if user_text.lower() in {"exit", "quit"}:
            break

        messages.append({"role": "user", "content": user_text})
        for step in range(30):
            resp = client.chat.completions.create(
                model="deepseek-chat",
                temperature=0,
                tools=TOOLS,
                messages=messages,
            )
            msg = resp.choices[0].message
            assistant_msg = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in msg.tool_calls
                ]
            messages.append(assistant_msg)

            if not msg.tool_calls:
                print(f"\nAgent>\n{msg.content}")
                break

            for tc in msg.tool_calls:
                name = tc.function.name
                print(f"[工具] {name}({tc.function.arguments})")
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    result = TOOL_MAP[name](**args)
                except Exception as e:
                    result = f"工具执行出错：{type(e).__name__}: {e}"
                print(f"[返回] {_fmt_tool_result(name, result)}")
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": str(result)})
        else:
            print("\n[提示] 本轮已达 30 步工具调用上限，已暂停。")


if __name__ == "__main__":
    main()
