#!/usr/bin/env python3
"""确定性汇总脚本：解析 Prokka .txt/.gff 与 CheckM 结果，计算 rRNA/tRNA、MIMAG 等级与 GC 偏离片段注释概览。"""

import argparse
import csv
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote


STANDARD_AA = {
    "Ala", "Arg", "Asn", "Asp", "Cys", "Gln", "Glu", "Gly", "His", "Ile",
    "Leu", "Lys", "Met", "Phe", "Pro", "Ser", "Thr", "Trp", "Tyr", "Val",
}
# 常规细菌近全长 rRNA 启发式阈值（约按 5S~120 / 16S~1500 / 23S~2900 nt 的 ~80% 计）
RRNA_MIN_LEN = {"5S": 95, "16S": 1200, "23S": 2300}


def to_float(val: str | None) -> float | None:
    if val is None:
        return None
    s = str(val).replace(",", "").replace("%", "").strip()
    if not s or s.upper() == "NA":
        return None
    return float(s)


def parse_prokka_txt(fp: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not fp.is_file():
        return out
    for raw in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        if ":" in raw:
            k, v = raw.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def parse_attrs(attr_str: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for item in attr_str.split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        attrs[k.strip()] = unquote(v.strip())
    return attrs


def parse_fasta_text(lines: list[str]) -> dict[str, str]:
    seqs: dict[str, str] = {}
    cur_id = ""
    buf: list[str] = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s.startswith(">"):
            if cur_id:
                seqs[cur_id] = "".join(buf).upper()
            cur_id = s[1:].split()[0]
            buf = []
        elif cur_id:
            buf.append(s)
    if cur_id:
        seqs[cur_id] = "".join(buf).upper()
    return seqs


def parse_prokka_gff(gff_path: Path, fna_fallback: Path) -> dict:
    res = {
        "cds_gff": 0,
        "hypo_cds": 0,
        "trna_total": 0,
        "trna_unique_all": 0,
        "trna_unique_std20": 0,
        "tmrna_gff": 0,
        "misc_rna_gff": 0,
        "repeat_gff": 0,
        "rrna_5s": [],
        "rrna_16s": [],
        "rrna_23s": [],
        "rrna_other": [],
        "gc_outlier_summary": "none",
        "gc_outliers_n": 0,
    }
    if not gff_path.is_file():
        return res

    rrna_map = {"5S": [], "16S": [], "23S": []}
    trna_all: set[str] = set()
    trna_std: set[str] = set()
    cds_by_contig: dict[str, int] = defaultdict(int)
    prods_by_contig: dict[str, list[str]] = defaultdict(list)

    lines = gff_path.read_text(encoding="utf-8", errors="replace").splitlines()
    fasta_idx = None
    for i, raw in enumerate(lines):
        if raw.strip() == "##FASTA":
            fasta_idx = i + 1
            break
        if not raw or raw.startswith("#"):
            continue
        cols = raw.split("\t")
        if len(cols) < 9:
            continue
        seqid, _, ftype, start_s, end_s, _, _, _, attr_str = cols[:9]
        try:
            length = max(0, int(end_s) - int(start_s) + 1)
        except ValueError:
            length = 0
        attrs = parse_attrs(attr_str)
        prod = attrs.get("product", "").strip()

        if ftype == "CDS":
            res["cds_gff"] += 1
            cds_by_contig[seqid] += 1
            if prod.lower() == "hypothetical protein" or not prod:
                res["hypo_cds"] += 1
            else:
                prods_by_contig[seqid].append(prod)
        elif ftype == "rRNA":
            note_txt = attrs.get("note", "")
            text_partial = ("partial" in prod.lower()) or ("partial" in note_txt.lower())
            m = re.search(r"\b(5S|16S|23S)\s+ribosomal\s+RNA\b", prod, re.I)
            if not m:
                m = re.search(r"\b(5S|16S|23S)\b", prod, re.I)
            if m:
                rtype = m.group(1).upper()
                len_partial = length < RRNA_MIN_LEN[rtype]
                rrna_map[rtype].append((length, text_partial or len_partial))
            else:
                res["rrna_other"].append(f"{prod}({length}bp)")
        elif ftype == "tRNA":
            res["trna_total"] += 1
            tm = re.search(r"\btRNA-([A-Za-z]+)", prod)
            if tm:
                aa_raw = tm.group(1)
                trna_all.add(aa_raw)
                aa_cap = aa_raw.capitalize()
                if aa_cap in STANDARD_AA:
                    trna_std.add(aa_cap)
        elif ftype == "tmRNA":
            res["tmrna_gff"] += 1
        elif ftype == "misc_RNA":
            res["misc_rna_gff"] += 1
        elif ftype == "repeat_region":
            res["repeat_gff"] += 1

    res["rrna_5s"] = rrna_map["5S"]
    res["rrna_16s"] = rrna_map["16S"]
    res["rrna_23s"] = rrna_map["23S"]
    res["trna_unique_all"] = len(trna_all)
    res["trna_unique_std20"] = len(trna_std)

    seqs: dict[str, str] = {}
    if fasta_idx is not None:
        seqs = parse_fasta_text(lines[fasta_idx:])
    elif fna_fallback.is_file():
        seqs = parse_fasta_text(fna_fallback.read_text(encoding="utf-8", errors="replace").splitlines())

    outliers = []
    for cid, seq in seqs.items():
        if len(seq) > 1000:
            gc = (seq.count("G") + seq.count("C")) / len(seq) * 100.0
            if gc < 42.0 or gc > 49.0:
                outliers.append((cid, len(seq), gc))
    outliers.sort(key=lambda t: -t[1])
    res["gc_outliers_n"] = len(outliers)
    if outliers:
        items = []
        for cid, clen, gc in outliers[:5]:
            n_cds = cds_by_contig.get(cid, 0)
            uniq_prods = []
            for p in prods_by_contig.get(cid, []):
                if p not in uniq_prods:
                    uniq_prods.append(p)
            p_txt = "; ".join(uniq_prods[:4]) if uniq_prods else "all hypothetical/non-CDS"
            items.append(f"{cid}({clen:,}bp, GC={gc:.2f}%, CDS={n_cds}: {p_txt})")
        res["gc_outlier_summary"] = " | ".join(items)
    return res


def fmt_rrna(entries: list[tuple[int, bool]]) -> str:
    if not entries:
        return "0"
    n_full = sum(1 for _, part in entries if not part)
    n_part = sum(1 for _, part in entries if part)
    entries_sorted = sorted(entries, key=lambda x: -x[0])
    max_len = entries_sorted[0][0]
    lens = ",".join(f"{L}bp{'*' if part else ''}" for L, part in entries_sorted[:8])
    more = f",...(+{len(entries_sorted) - 8})" if len(entries_sorted) > 8 else ""
    return f"{len(entries)}(near_full={n_full},part={n_part},max={max_len}bp; {lens}{more})"


def parse_checkm_basic(checkm_dir: Path) -> tuple[float | None, float | None, str]:
    for fname in ("checkm_qa.tsv", "quality_report.tsv"):
        fp = checkm_dir / fname
        if fp.is_file() and fp.stat().st_size > 0:
            with fp.open("r", encoding="utf-8", errors="replace") as fh:
                rows = list(csv.DictReader(fh, delimiter="\t"))
            if rows:
                r = {(k or "").strip(): (v or "").strip() for k, v in rows[0].items()}
                return to_float(r.get("Completeness")), to_float(r.get("Contamination")), fname
    return None, None, "MISSING"


def judge_mimag(comp: float | None, cont: float | None, gff: dict) -> tuple[str, str]:
    if comp is None or cont is None:
        return "UNKNOWN_NO_CHECKM", "缺少 CheckM 结果"
    has_5s = len(gff["rrna_5s"]) > 0
    has_16s = len(gff["rrna_16s"]) > 0
    has_23s = len(gff["rrna_23s"]) > 0
    all3_present = has_5s and has_16s and has_23s
    all3_full = (
        any(not p for _, p in gff["rrna_5s"])
        and any(not p for _, p in gff["rrna_16s"])
        and any(not p for _, p in gff["rrna_23s"])
    )
    trna_ok = gff["trna_total"] >= 18

    notes = []
    if not has_5s:
        notes.append("缺5S")
    if not has_16s:
        notes.append("缺16S")
    if not has_23s:
        notes.append("缺23S")
    short_types = [
        t for t, key in (("5S", "rrna_5s"), ("16S", "rrna_16s"), ("23S", "rrna_23s"))
        if gff[key] and not any(not p for _, p in gff[key])
    ]
    short_txt = ",".join(short_types)
    if short_types:
        notes.append(f"仅检出截短/partial副本({short_txt})")
    if not trna_ok:
        notes.append(f"tRNA<18({gff['trna_total']})")

    if comp > 90.0 and cont < 5.0 and all3_present and trna_ok:
        if all3_full:
            return "High-quality draft", "全部3类rRNA均检出近全长副本(5S>=95/16S>=1200/23S>=2300bp)，tRNA>=18"
        return (
            "High-quality draft (with partial/truncated rRNA)",
            f"3类rRNA均有检出，但{short_txt}仅见截短/partial副本；严格口径偏临界，非完整基因组",
        )
    if comp >= 50.0 and cont < 10.0:
        return "Medium-quality draft", "; ".join(notes) or "未满足高质草图全部条件"
    return "Low-quality draft", "; ".join(notes) or f"Comp={comp}, Cont={cont}"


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


def main() -> None:
    ap = argparse.ArgumentParser(description="prokka-annotation 确定性汇总工具")
    ap.add_argument("--base", default=str(Path.home() / "bio_agent"))
    ap.add_argument("--samples", nargs="*", default=[])
    ap.add_argument("--samples-file", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--prefix", default="prokka_batch")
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
        pdir = base / "results" / "06_prokka" / s
        txt = parse_prokka_txt(pdir / f"{s}.txt")
        gff = parse_prokka_gff(pdir / f"{s}.gff", pdir / f"{s}.fna")
        comp, cont, cm_src = parse_checkm_basic(base / "results" / "04_checkm" / s)
        mimag_tier, mimag_note = judge_mimag(comp, cont, gff)

        cds_n = gff["cds_gff"]
        hypo_pct = (gff["hypo_cds"] / cds_n * 100.0) if cds_n else 0.0
        records.append({
            "sample": s,
            "contigs_annotated": txt.get("contigs", "NA"),
            "bases_annotated": txt.get("bases", "NA"),
            "cds_txt": txt.get("CDS", "NA"),
            "cds_gff": str(cds_n),
            "hypothetical_cds": str(gff["hypo_cds"]),
            "hypothetical_pct": f"{hypo_pct:.2f}",
            "rrna_total_txt": txt.get("rRNA", "NA"),
            "rrna_5s": fmt_rrna(gff["rrna_5s"]),
            "rrna_16s": fmt_rrna(gff["rrna_16s"]),
            "rrna_23s": fmt_rrna(gff["rrna_23s"]),
            "trna_total_gff": str(gff["trna_total"]),
            "trna_unique_all": str(gff["trna_unique_all"]),
            "trna_unique_std20": str(gff["trna_unique_std20"]),
            "tmrna": str(gff["tmrna_gff"]),
            "misc_rna": str(gff["misc_rna_gff"]),
            "repeat_region": str(gff["repeat_gff"]),
            "checkm_completeness": f"{comp:.2f}" if comp is not None else "NA",
            "checkm_contamination": f"{cont:.2f}" if cont is not None else "NA",
            "checkm_source": cm_src,
            "mimag_tier": mimag_tier,
            "mimag_note": mimag_note,
            "gc_outliers_n": str(gff["gc_outliers_n"]),
            "gc_outlier_summary": gff["gc_outlier_summary"],
        })

    cols = list(records[0].keys())
    tsv_path = out_dir / f"{args.prefix}.tsv"
    with tsv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(records)

    brief = [
        f"# prokka-annotation 确定性汇总简报（生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）",
        f"# TSV 总表：{tsv_path}",
        "# 说明：",
        "#   1. rRNA 长度后带 * 表示含 partial 标签或低于近全长阈值（5S<95bp, 16S<1200bp, 23S<2300bp；按常规细菌约 80% 计）。",
        "#   2. MIMAG 高质量草图要求：Completeness>90%, Contamination<5%, 5S/16S/23S 检出, >=18 tRNAs。",
        "",
    ]
    for r in records:
        brief.extend([
            f"## {r['sample']}",
            f"- 注释规模：{r['contigs_annotated']} contigs, {r['bases_annotated']} bp（>=200 bp）",
            f"- CDS：{r['cds_gff']}（txt={r['cds_txt']}）| hypothetical={r['hypothetical_cds']} ({r['hypothetical_pct']}%)",
            f"- rRNA：total(txt)={r['rrna_total_txt']} | 5S={r['rrna_5s']} | 16S={r['rrna_16s']} | 23S={r['rrna_23s']}",
            f"- 其他 RNA/重复：tRNA={r['trna_total_gff']}（覆盖 {r['trna_unique_std20']}/20 标准氨基酸, 含特殊类型共 {r['trna_unique_all']} 种）| tmRNA={r['tmrna']} | misc_RNA={r['misc_rna']} | repeat={r['repeat_region']}",
            f"- CheckM ({r['checkm_source']})：Comp={r['checkm_completeness']}%, Cont={r['checkm_contamination']}%",
            f"- MIMAG 判定：**{r['mimag_tier']}**（{r['mimag_note']}）",
            f"- >1kb GC偏离(42-49%)共 {r['gc_outliers_n']} 条：{r['gc_outlier_summary']}",
            "",
        ])

    brief_path = out_dir / f"{args.prefix}_brief.txt"
    brief_path.write_text("\n".join(brief) + "\n", encoding="utf-8")
    print(f"[OK] 已生成 TSV: {tsv_path}")
    print(f"[OK] 已生成简报: {brief_path}")


if __name__ == "__main__":
    main()
