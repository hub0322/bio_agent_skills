#!/usr/bin/env python3
"""确定性汇总脚本：读取 qc-assembly 各步真实输出，产出 TSV 总表与带口径说明的简报。"""

import argparse
import csv
import re
from datetime import datetime
from pathlib import Path


TRIM_RE = re.compile(
    r"Input Read Pairs:\s*(\d+)\s+"
    r"Both Surviving:\s*(\d+)\s*\(([\d.]+)%?\)\s+"
    r"Forward Only Surviving:\s*(\d+)\s*\(([\d.]+)%?\)\s+"
    r"Reverse Only Surviving:\s*(\d+)\s*\(([\d.]+)%?\)\s+"
    r"Dropped:\s*(\d+)\s*\(([\d.]+)%?\)"
)


def to_int(val: str | None) -> int | None:
    if val is None:
        return None
    s = str(val).replace(",", "").strip()
    if not s or s.upper() == "NA":
        return None
    return int(round(float(s)))


def to_float(val: str | None) -> float | None:
    if val is None:
        return None
    s = str(val).replace(",", "").replace("%", "").strip()
    if not s or s.upper() == "NA":
        return None
    return float(s)


def parse_trim_stats(base: Path, sample: str) -> dict:
    candidates = [base / "results" / "02_trimmed" / sample / "trim_stats.log"]
    logs_dir = base / "logs"
    if logs_dir.is_dir():
        candidates.extend(sorted(logs_dir.glob(f"trim_{sample}.*.err"), reverse=True))
        candidates.extend(sorted(logs_dir.glob(f"trim_{sample}.*.out"), reverse=True))
    for fp in candidates:
        if not fp.is_file():
            continue
        text = fp.read_text(encoding="utf-8", errors="replace")
        m = TRIM_RE.search(text)
        if m:
            return {
                "trim_source": str(fp.relative_to(base)) if base in fp.parents else str(fp),
                "input_pairs": m.group(1),
                "both_surviving": m.group(2),
                "both_pct": f"{float(m.group(3)):.2f}",
                "fwd_only_pct": f"{float(m.group(5)):.2f}",
                "rev_only_pct": f"{float(m.group(7)):.2f}",
                "dropped_pct": f"{float(m.group(9)):.2f}",
            }
    return {
        "trim_source": "MISSING",
        "input_pairs": "NA",
        "both_surviving": "NA",
        "both_pct": "NA",
        "fwd_only_pct": "NA",
        "rev_only_pct": "NA",
        "dropped_pct": "NA",
    }


def parse_fastqc_merged(fp: Path) -> str:
    if not fp.is_file():
        return "MISSING"
    label = "ALL"
    issues: dict[str, list[str]] = {}
    for raw in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("---") and line.endswith("---"):
            inner = line.strip("- ").upper()
            if "R1" in inner:
                label = "R1"
            elif "R2" in inner:
                label = "R2"
            else:
                label = inner or "ALL"
            continue
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] in {"WARN", "FAIL"}:
            issues.setdefault(label, []).append(f"{parts[0]}:{parts[1]}")
    if not issues:
        return "ALL_PASS"
    return "; ".join(f"{k}[{','.join(v)}]" for k, v in issues.items())


def parse_seqkit_stats(fp: Path) -> dict:
    if not fp.is_file():
        return {}
    lines = [ln.strip() for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if ln.lower().startswith("file") and i + 1 < len(lines):
            sep = "\t" if "\t" in ln else None
            keys = [k.strip() for k in (ln.split(sep) if sep else ln.split())]
            vals = [v.strip() for v in (lines[i + 1].split(sep) if sep else lines[i + 1].split())]
            return dict(zip(keys, vals))
    return {}


def parse_pilon(asm_dir: Path) -> dict:
    log_fp = asm_dir / "shovill.log"
    corr_fp = asm_dir / "shovill.corrections"
    corr_bytes = corr_fp.stat().st_size if corr_fp.is_file() else None
    pilon_executed = "UNKNOWN"
    pilon_hits = 0
    if log_fp.is_file():
        hits = [ln.strip() for ln in log_fp.read_text(encoding="utf-8", errors="replace").splitlines() if "pilon" in ln.lower()]
        pilon_hits = len(hits)
        pilon_executed = "YES" if pilon_hits > 0 else "NO"
    return {
        "pilon_executed": pilon_executed,
        "pilon_log_lines": str(pilon_hits),
        "corrections_bytes": str(corr_bytes) if corr_bytes is not None else "MISSING",
    }


def analyze_fasta(fa_path: Path) -> dict:
    if not fa_path.is_file():
        return {}
    seqs: list[str] = []
    cur: list[str] = []
    for raw in fa_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if raw.startswith(">"):
            if cur:
                seqs.append("".join(cur).upper())
                cur = []
        else:
            s = raw.strip()
            if s:
                cur.append(s)
    if cur:
        seqs.append("".join(cur).upper())

    total_bp = sum(len(x) for x in seqs)
    out = {"fa_contigs": len(seqs), "fa_total_bp": total_bp}
    for thr in (200, 500, 1000):
        kept = [len(x) for x in seqs if len(x) >= thr]
        lost_bp = total_bp - sum(kept)
        lost_pct = (lost_bp / total_bp * 100.0) if total_bp else 0.0
        out[f"ge{thr}_n"] = len(kept)
        out[f"lt{thr}_n"] = len(seqs) - len(kept)
        out[f"lt{thr}_bp"] = lost_bp
        out[f"lt{thr}_pct"] = lost_pct

    outliers = []
    for idx, seq in enumerate(seqs, 1):
        if len(seq) > 1000:
            gc = (seq.count("G") + seq.count("C")) / len(seq) * 100.0
            if gc < 42.0 or gc > 49.0:
                outliers.append((idx, len(seq), gc))
    outliers.sort(key=lambda t: -t[1])
    out["gc_outliers_gt1kb_n"] = len(outliers)
    out["gc_outliers_top5"] = "; ".join(f"c{i}:{L}bp({g:.2f}%)" for i, L, g in outliers[:5]) or "none"
    out["gc_outliers_max_high_bp"] = max((L for _, L, g in outliers if g > 49.0), default=0)
    out["gc_outliers_max_low_bp"] = max((L for _, L, g in outliers if g < 42.0), default=0)
    return out


def parse_checkm(checkm_dir: Path) -> dict:
    for fname in ("checkm_qa.tsv", "quality_report.tsv"):
        fp = checkm_dir / fname
        if fp.is_file() and fp.stat().st_size > 0:
            with fp.open("r", encoding="utf-8", errors="replace") as fh:
                reader = csv.DictReader(fh, delimiter="\t")
                rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in reader]
            if not rows:
                continue
            r = rows[0]
            counts = [to_int(r.get(k, "0")) or 0 for k in ("0", "1", "2", "3", "4", "5+")]
            pairs_exact = counts[2] * 1 + counts[3] * 3 + counts[4] * 6
            sh_val = to_float(r.get("Strain heterogeneity"))
            if counts[5] == 0:
                pairs_expr = str(pairs_exact)
                if sh_val is not None:
                    matched = round(pairs_exact * sh_val / 100.0) if pairs_exact > 0 else 0
                    sh_detail = f"{sh_val:.2f}% ({matched}/{pairs_exact} multicopy pairs with AAI>=90%)"
                else:
                    sh_detail = "NA"
            else:
                pairs_expr = f">={pairs_exact + counts[5] * 10}"
                sh_detail = f"{sh_val:.2f}% (pairs {pairs_expr}, 含 5+)" if sh_val is not None else "NA"

            return {
                "checkm_source": fname,
                "bin_id": r.get("Bin Id", "NA"),
                "marker_lineage": r.get("Marker lineage", "NA"),
                "n_genomes": r.get("# genomes", "NA"),
                "n_markers": r.get("# markers", "NA"),
                "n_marker_sets": r.get("# marker sets", "NA"),
                "completeness": r.get("Completeness", "NA"),
                "contamination": r.get("Contamination", "NA"),
                "strain_het": r.get("Strain heterogeneity", "NA"),
                "strain_het_detail": sh_detail,
                "multicopy_0_5p": "/".join(str(c) for c in counts),
                "multicopy_pairs": pairs_expr,
                "gc_checkm": r.get("GC", "NA"),
                "gc_std": r.get("GC std (scaffolds > 1kbp)", "NA"),
                "coding_density": r.get("Coding density", "NA"),
                "predicted_genes": r.get("# predicted genes", "NA"),
            }
    return {"checkm_source": "MISSING"}


def load_samples_from_file(fp: Path) -> list[str]:
    names = []
    for raw in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        first = line.split("\t")[0].strip()
        if not names and first.lower() == "sample":
            continue
        names.append(first)
    return names


def build_flags(rec: dict) -> list[str]:
    flags = []
    both = to_float(rec.get("both_pct"))
    if both is not None and both < 90.0:
        flags.append(f"Trimmomatic保留率偏低({both:.2f}%)")
    comp = to_float(rec.get("completeness"))
    cont = to_float(rec.get("contamination"))
    if comp is not None and comp < 95.0:
        flags.append(f"完整度<95%({comp:.2f})")
    if cont is not None and cont > 5.0:
        flags.append(f"污染度>5%({cont:.2f})")
    gc_std = to_float(rec.get("gc_std"))
    if gc_std is not None and gc_std > 3.0:
        flags.append(f"GC_std升高({gc_std:.2f},仅>1kb)")
    max_hi = to_int(rec.get("gc_outliers_max_high_bp")) or 0
    if max_hi >= 10000:
        flags.append(f"存在大高GC片段({max_hi:,}bp,>49%)")
    if rec.get("pilon_executed") == "YES" and rec.get("corrections_bytes") == "0":
        flags.append("Pilon已执行且无记录修正(0B,非未运行)")
    elif rec.get("pilon_executed") == "NO":
        flags.append("shovill.log未见Pilon记录")
    return flags


def main() -> None:
    ap = argparse.ArgumentParser(description="qc-assembly 确定性汇总工具")
    ap.add_argument("--base", default=str(Path.home() / "bio_agent"))
    ap.add_argument("--samples", nargs="*", default=[])
    ap.add_argument("--samples-file", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--prefix", default="qc_assembly_batch")
    args = ap.parse_args()

    base = Path(args.base).expanduser().resolve()
    samples = list(args.samples)
    if args.samples_file:
        samples.extend(load_samples_from_file(Path(args.samples_file).expanduser()))
    seen = set()
    samples = [s for s in samples if not (s in seen or seen.add(s))]
    if not samples:
        raise SystemExit("ERROR: 请通过 --samples 或 --samples-file 指定至少 1 个样本")

    out_dir = Path(args.out_dir).expanduser() if args.out_dir else (base / "results" / "05_summary")
    out_dir.mkdir(parents=True, exist_ok=True)

    records = []
    for s in samples:
        trim = parse_trim_stats(base, s)
        raw_fqc = parse_fastqc_merged(base / "results" / "01_raw_fastqc" / s / "fastqc_summary_merged.txt")
        trm_fqc = parse_fastqc_merged(base / "results" / "02_trimmed_fastqc" / s / "fastqc_summary_merged.txt")
        asm_dir = base / "results" / "03_assembly" / s
        sk = parse_seqkit_stats(asm_dir / "assembly_stats.txt")
        pil = parse_pilon(asm_dir)
        fa = analyze_fasta(asm_dir / "contigs.fa")
        cm = parse_checkm(base / "results" / "04_checkm" / s)

        rec = {
            "sample": s,
            **trim,
            "raw_fastqc_issues": raw_fqc,
            "trimmed_fastqc_issues": trm_fqc,
            "contigs": sk.get("num_seqs", str(fa.get("fa_contigs", "NA"))),
            "sum_len_bp": sk.get("sum_len", str(fa.get("fa_total_bp", "NA"))),
            "min_len": sk.get("min_len", "NA"),
            "max_len": sk.get("max_len", "NA"),
            "N50": sk.get("N50", "NA"),
            "N50_num": sk.get("N50_num", "NA"),
            "Q1": sk.get("Q1", "NA"),
            "Q2": sk.get("Q2", "NA"),
            "Q3": sk.get("Q3", "NA"),
            "GC_seqkit": sk.get("GC(%)", "NA"),
            "sum_n": sk.get("sum_n", sk.get("sum_gap", "NA")),
            "ge200_n": str(fa.get("ge200_n", "NA")),
            "lt200_n": str(fa.get("lt200_n", "NA")),
            "lt200_bp": str(fa.get("lt200_bp", "NA")),
            "ge1000_n": str(fa.get("ge1000_n", "NA")),
            "lt1000_n": str(fa.get("lt1000_n", "NA")),
            "lt1000_bp": str(fa.get("lt1000_bp", "NA")),
            "gc_outliers_gt1kb_n": str(fa.get("gc_outliers_gt1kb_n", "NA")),
            "gc_outliers_top5": fa.get("gc_outliers_top5", "NA"),
            "gc_outliers_max_high_bp": str(fa.get("gc_outliers_max_high_bp", 0)),
            **pil,
            **cm,
        }
        rec["flags"] = "; ".join(build_flags(rec)) or "OK"
        records.append(rec)

    cols = [
        "sample", "both_pct", "input_pairs", "both_surviving", "fwd_only_pct", "rev_only_pct", "dropped_pct",
        "contigs", "sum_len_bp", "N50", "N50_num", "min_len", "max_len", "Q1", "Q2", "Q3", "GC_seqkit", "sum_n",
        "ge200_n", "lt200_bp", "ge1000_n", "lt1000_n", "lt1000_bp",
        "pilon_executed", "pilon_log_lines", "corrections_bytes",
        "marker_lineage", "completeness", "contamination", "strain_het", "strain_het_detail",
        "multicopy_0_5p", "multicopy_pairs", "gc_std", "coding_density", "predicted_genes",
        "gc_outliers_gt1kb_n", "gc_outliers_top5", "raw_fastqc_issues", "trimmed_fastqc_issues",
        "flags", "trim_source", "checkm_source",
    ]

    tsv_path = out_dir / f"{args.prefix}.tsv"
    with tsv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        for r in records:
            w.writerow(r)

    brief_lines = [
        f"# qc-assembly 确定性汇总简报（生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）",
        f"# TSV 总表：{tsv_path}",
        "# 口径提醒：",
        "#   1. seqkit Q1/Q2/Q3 按长度升序计算：数值越大 = 长 contig 越多、短碎片占比越低。",
        "#   2. Strain heterogeneity 必须连同多拷贝计数(0/1/2/3/4/5+)和配对分母一起汇报。",
        "#   3. MIMAG 高质量草图除完整度>90%/污染度<5%外还要求 rRNA/tRNA；未检测前勿称完整基因组。",
        "#   4. CheckM GC std 仅在 >1 kb 的 contig 上计算。",
        "",
    ]
    for r in records:
        brief_lines.extend([
            f"## {r['sample']}",
            f"- 修剪保留：{r['both_pct']}% ({r['both_surviving']}/{r['input_pairs']} pairs) | "
            f"Fwd/Rev/Drop={r['fwd_only_pct']}%/{r['rev_only_pct']}%/{r['dropped_pct']}% | 来源: {r['trim_source']}",
            f"- FastQC 异常：raw={r['raw_fastqc_issues']} | trimmed={r['trimmed_fastqc_issues']}",
            f"- 组装：{r['contigs']} contigs, 总长={r['sum_len_bp']} bp, N50={r['N50']} bp (N50_num={r['N50_num']}), "
            f"min={r['min_len']} bp, max={r['max_len']} bp, GC={r['GC_seqkit']}%, N={r['sum_n']}",
            f"- 长度分位 Q1/Q2/Q3：{r['Q1']} / {r['Q2']} / {r['Q3']}（值越大，短碎片占比越低）",
            f"- 过滤预估：>=200bp 留 {r['ge200_n']} 条(失 {r['lt200_bp']} bp)；"
            f">=1000bp 留 {r['ge1000_n']} 条(丢 {r['lt1000_n']} 条, 失 {r['lt1000_bp']} bp)",
            f"- Pilon：executed={r['pilon_executed']} (日志 {r['pilon_log_lines']} 行), "
            f"shovill.corrections={r['corrections_bytes']} B",
            f"- CheckM ({r.get('checkm_source', 'NA')})：{r.get('marker_lineage', 'NA')} | "
            f"Completeness={r.get('completeness', 'NA')} | Contamination={r.get('contamination', 'NA')} | "
            f"StrainHet={r.get('strain_het_detail', 'NA')} | 0/1/2/3/4/5+={r.get('multicopy_0_5p', 'NA')}",
            f"- 基因与GC：Coding={r.get('coding_density', 'NA')}% | genes={r.get('predicted_genes', 'NA')} | "
            f"GC_std(>1kb)={r.get('gc_std', 'NA')} | >1kb偏离(42-49%)共 {r['gc_outliers_gt1kb_n']} 条: {r['gc_outliers_top5']}",
            f"- 自动标记：{r['flags']}",
            "",
        ])

    if len(records) >= 2:
        by_q3 = sorted(
            [(r["sample"], to_float(r["Q3"])) for r in records if to_float(r["Q3"]) is not None],
            key=lambda x: x[1],
        )
        by_lt1k = sorted(
            [(r["sample"], to_int(r["lt1000_n"])) for r in records if to_int(r["lt1000_n"]) is not None],
            key=lambda x: -x[1],
        )
        brief_lines.append("## 跨样本客观排序（防读反）")
        if by_q3:
            brief_lines.append("- 短碎片【占比】从高到低（按 Q3 升序）：" + " > ".join(f"{s}(Q3={int(v)})" for s, v in by_q3))
        if by_lt1k:
            brief_lines.append("- <1 kb 短碎片【绝对条数】从多到少：" + " > ".join(f"{s}({v}条)" for s, v in by_lt1k))

    brief_path = out_dir / f"{args.prefix}_brief.txt"
    brief_path.write_text("\n".join(brief_lines) + "\n", encoding="utf-8")
    print(f"[OK] 已生成 TSV: {tsv_path}")
    print(f"[OK] 已生成简报: {brief_path}")


if __name__ == "__main__":
    main()
