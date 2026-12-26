#!/usr/bin/env python3
"""Collect the post-route results of the gen_mb_synth.py bundles: per design, vertices,
resources, SLL crossings and Fmax, complete next to contracted.

Fmax = 1 / (period - WNS); a design that met its target (WNS >= 0) reports a lower bound.

Usage:
    python experiments/generate/collect_mb_synth.py [<bundle root>]
    -> experiments/result/mb_synthesis/{designs.csv, table.md, results.json}
"""
import argparse
import csv
import json
import pathlib
import re
import sys

sys.path.insert(0, next(str(p / "lib") for p in pathlib.Path(__file__).resolve().parents
                        if (p / "lib" / "paths.py").is_file()))
import paths; paths.setup_imports()                                         # noqa: E402,E702
sys.path.insert(0, str(paths.REPO / "hardware" / "synth"))
from collect_synth import parse_util                                        # noqa: E402


def _row_count(rpt: str, label: str) -> int:
    """Used count of the first '| <label> | n |' row of a utilization report, 0 if absent."""
    m = re.search(rf"^\|\s*{re.escape(label)}\s*\|\s*(\d+)\s*\|", rpt, re.M)
    return int(m.group(1)) if m else 0


def collect(root: pathlib.Path) -> list[dict]:
    """One row per bundle: design.json fields, post-route utilization, SLLs and timing
    (status: met / failed / missing)."""
    rows = []
    for dj in sorted(root.glob("*/design.json")):
        info = json.loads(dj.read_text())
        run = dj.parent / "runs" / "mb"
        row = {k: info[k] for k in ("name", "circuit", "d1", "d2", "p", "variant",
                                    "vertices", "edges", "layers")}
        row["kind"] = "complete" if info["variant"] == "complete" else "partial"
        if not (run / "summary.json").exists():
            rows.append({**row, "status": "missing"})
            continue
        s = json.loads((run / "summary.json").read_text())
        rpt = (run / "util_route.rpt").read_text()
        rows.append({**row, **parse_util(run / "util_route.rpt"),
                     "dsp": _row_count(rpt, "DSP Slices"), "sll": _row_count(rpt, "Total SLLs Used"),
                     "status": "met" if s["wns_ns"] >= 0 else "failed",
                     "period_ns": s["period_ns"], "wns_ns": s["wns_ns"], "fmax_mhz": s["fmax_mhz"],
                     "crit_start": s["crit_start"], "crit_end": s["crit_end"]})
    return rows


PAIR_FIELDS = ("vertices", "lut", "ff", "dsp", "sll", "fmax_mhz", "status")


def pair_table(rows: list[dict]) -> list[dict]:
    """Per circuit: complete and partial side by side, with LUT/vertex, the partial/complete
    LUT ratio and Fmax ratio."""
    by = {}
    for r in rows:
        if r["status"] != "missing":
            by.setdefault(r["circuit"], {})[r["kind"]] = r
    out = []
    for g in by.values():
        c, q = g.get("complete"), g.get("partial")
        ref = c or q
        e = {k: ref[k] for k in ("circuit", "d1", "d2", "p")}
        for tag, r in (("complete", c), ("partial", q)):
            if r:
                e |= {f"{tag}_{k}": r[k] for k in PAIR_FIELDS}
                e[f"{tag}_lut_per_vertex"] = round(r["lut"] / r["vertices"])
        if c and q:
            e["lut_ratio"] = round(q["lut"] / c["lut"], 3)
            e["fmax_ratio"] = round(q["fmax_mhz"] / c["fmax_mhz"], 3)
        out.append(e)
    return out


def markdown(pairs: list[dict]) -> str:
    lines = ["| d1 | d2 | vertices C / P | kLUT C / P | LUT P/C | Fmax MHz C / P | Fmax P/C |",
             "|---|---|---|---|---|---|---|"]
    for e in pairs:
        fm = lambda t: f"{e[f'{t}_fmax_mhz']:.1f}" + ("†" if e[f"{t}_status"] == "failed" else "")
        lines.append(f"| {e['d1']} | {e['d2']} | {e['complete_vertices']} / {e['partial_vertices']} | "
                     f"{e['complete_lut'] / 1e3:.0f} / {e['partial_lut'] / 1e3:.0f} | {e['lut_ratio']:.2f} | "
                     f"{fm('complete')} / {fm('partial')} | {e['fmax_ratio']:.2f} |")
    return ("\n".join(lines) + "\n\nC = complete, P = partial (contracted). Fmax = 1 / (period - WNS); "
            "a design that met its target reports a lower bound, † = missed the target.\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=pathlib.Path, nargs="?",
                    default=paths.OUT / "mb_synth" / "bundles")
    ap.add_argument("--out-dir", type=pathlib.Path, default=paths.RESULT / "mb_synthesis")
    args = ap.parse_args()

    rows = collect(args.root)
    pairs = pair_table(rows)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with open(args.out_dir / "designs.csv", "w", newline="") as f:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    (args.out_dir / "results.json").write_text(
        json.dumps({"designs": rows, "pairs": pairs}, indent=1))
    md = markdown(pairs)
    (args.out_dir / "table.md").write_text(md)
    print(md)
    missing = [r["name"] for r in rows if r["status"] == "missing"]
    if missing:
        print(f"missing results: {', '.join(missing)}")


if __name__ == "__main__":
    main()
