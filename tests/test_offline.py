#!/usr/bin/env python3
"""免 API Key、免 SLURM 集群的离线回归测试。"""

import builtins
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
import agent  # noqa: E402

# 将路径限制重定向至仓库根目录，避免依赖真实集群路径
agent.BASE = REPO_ROOT
agent.SKILLS_DIR = (REPO_ROOT / "skills").resolve()
if hasattr(agent, "READ_ROOTS"):
    agent.READ_ROOTS = [REPO_ROOT]
if hasattr(agent, "WRITE_ROOTS"):
    agent.WRITE_ROOTS = [REPO_ROOT / "scripts", REPO_ROOT / "results"]
if hasattr(agent, "SCRIPTS_DIR"):
    agent.SCRIPTS_DIR = REPO_ROOT / "scripts"


class DummyProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def main() -> None:
    # 1. Skill 目录扫描与按需加载
    catalog = agent.scan_skills()
    assert "qc-assembly" in catalog and "prokka-annotation" in catalog, catalog
    qc_body = agent.load_skill("qc-assembly")
    pk_body = agent.load_skill("prokka-annotation")
    assert "assets/pipeline_array.slurm" in qc_body
    assert "assets/prokka_array.slurm" in pk_body
    assert "无效" in agent.load_skill("../etc"), "路径穿越未被拦截"
    print("[PASS] 1/5 scan_skills / load_skill / 路径防穿越")

    # 2. 渐进式提示词精简
    prompt, _ = agent.build_system_prompt()
    assert "qc-assembly" in prompt and "prokka-annotation" in prompt
    assert "checkm --version" not in prompt, "具体软件细则不应常驻系统提示词"
    print("[PASS] 2/5 build_system_prompt 仅常驻目录卡")

    # 3. read_file 区间翻页与越界保护
    target = "skills/prokka-annotation/scripts/summarize_prokka.py"
    p1 = agent.read_file(target, mode="range", start_line=1, lines=120)
    assert "start_line=121" in p1, p1[-200:]
    p_oob = agent.read_file(target, mode="range", start_line=99999, lines=20)
    assert "行号超出范围" in p_oob, p_oob
    print("[PASS] 3/5 read_file 区间翻页与越界提示")

    # 4. submit_slurm 安全硬拦截（Mock squeue 与人工输入）
    orig_input, orig_run = builtins.input, subprocess.run
    tmp_scripts = REPO_ROOT / "scripts"
    created_scripts_dir = not tmp_scripts.exists()
    tmp_scripts.mkdir(parents=True, exist_ok=True)
    tmp_files = []
    try:
        builtins.input = lambda _: ""
        subprocess.run = lambda *a, **k: DummyProc(0, "", "")

        # 合法模板应通过静态检查并停在人工确认
        for rel in (
            "skills/qc-assembly/assets/pipeline_array.slurm",
            "skills/prokka-annotation/assets/prokka_array.slurm",
        ):
            fp = tmp_scripts / f"_test_{Path(rel).name}"
            fp.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
            tmp_files.append(fp)
            out = agent.submit_slurm(str(fp))
            assert out.startswith("用户未批准提交"), f"{rel} 被意外拦截：{out}"

        # 高风险脚本应被拦截
        base_hdr = (
            "#!/bin/bash\n"
            "#SBATCH --partition=YOUR_PARTITION\n"
            "#SBATCH --qos=YOUR_QOS\n"
            "#SBATCH --account=YOUR_ACCOUNT\n"
            "#SBATCH --job-name=bad_case\n"
            "#SBATCH --cpus-per-task=4\n"
        )
        bad_cases = {
            "oom_mem": base_hdr + "#SBATCH --mem=128G\necho hi\n",
            "trimlog": base_hdr + "#SBATCH --mem=16G\ntrimmomatic PE -threads 4 -trimlog x.log\n",
            "rm_rawdata": base_hdr + "#SBATCH --mem=8G\nrm -rf /path/to/bio_agent/rawdata/*\n",
        }
        for name, content in bad_cases.items():
            fp = tmp_scripts / f"_test_{name}.slurm"
            fp.write_text(content, encoding="utf-8")
            tmp_files.append(fp)
            out = agent.submit_slurm(str(fp))
            assert not out.startswith("用户未批准提交"), f"危险用例 {name} 未被拦截：{out}"

        print("[PASS] 4/5 submit_slurm 合法放行至 HITL + 3 类危险用例硬拦截")
    finally:
        builtins.input, subprocess.run = orig_input, orig_run
        for fp in tmp_files:
            fp.unlink(missing_ok=True)
        if created_scripts_dir:
            try:
                tmp_scripts.rmdir()
            except OSError:
                pass

    # 5. check_jobs 防注入与 Mock 查询
    assert "无效的 job_ids" in agent.check_jobs(job_ids="2785693;rm")
    orig_run = subprocess.run
    try:
        def fake_slurm(cmd, *a, **k):
            if cmd[0] == "squeue":
                return DummyProc(0, "JOBID NAME STATE TIME CPUS MIN_MEM NODELIST\n", "")
            return DummyProc(
                0,
                "JobID|JobName|State|ExitCode|MaxRSS|Elapsed\n"
                "10001_1|prokka_batch|COMPLETED|0:0|986844K|00:04:36\n",
                "",
            )

        subprocess.run = fake_slurm
        cj = agent.check_jobs(job_ids="10001")
        assert "10001_1" in cj and "COMPLETED" in cj, cj
        print("[PASS] 5/5 check_jobs 防注入与 Mock 队列查询")
    finally:
        subprocess.run = orig_run

    print("\nALL OFFLINE TESTS PASSED.")


if __name__ == "__main__":
    main()
