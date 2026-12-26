#!/usr/bin/env python3
"""Re-estimate the paper's operating points with each decoder at its measured post-route clock.

Per circuit at p in the reference summary, every estimator run its numbers rest on (baseline,
partial at t_h*, tc-matched grid) is re-run with its stored arguments, except --mb-freq and
--mb-freq-partial = floor(Fmax) of the synthesized decoders, into a separate result dir.
Gating does not depend on latency, so t_h*, the bracket and q carry over; each re-run must
reproduce its stored error count.

Usage:
    python experiments/generate/run_fmax_estimation.py [--p 0.001] [--only PATTERN ...]
    -> experiments/result/runtime_estimation_fmax/<circuit>/*.json, summary_csq14f29_fmax.{json,md}
"""
import argparse
import copy
import json
import math
import pathlib
import subprocess
import sys

sys.path.insert(0, next(str(p / "lib") for p in pathlib.Path(__file__).resolve().parents
                        if (p / "lib" / "paths.py").is_file()))
import paths; paths.setup_imports()                                         # noqa: E402,E702
from campaign import ESTIMATOR, PY, REPO, log, summarize                    # noqa: E402

REF = paths.RESULT / "runtime_estimation" / "summary_csq14f29.json"
SYNTH = paths.RESULT / "mb_synthesis" / "results.json"
OUT = paths.RESULT / "runtime_estimation_fmax"


def clocks(p: float) -> dict[str, tuple[float, float]]:
    """circuit -> (complete, partial) clock in Hz: the measured post-route Fmax, floored to MHz."""
    by = {}
    for d in json.loads(SYNTH.read_text())["designs"]:
        if d["p"] == p:
            by.setdefault(d["circuit"], {})[d["kind"]] = math.floor(d["fmax_mhz"]) * 1e6
    return {c: (g["complete"], g["partial"]) for c, g in by.items()}


def rerun(stored: str, fc: float, fp: float, log_path: pathlib.Path) -> dict:
    """Re-run the estimator job of a stored result at clocks (fc, fp) into OUT, all other
    arguments kept (--workers too: it sets the trace partition, hence the error count).
    An existing result at the same clocks is reused. Returns summarize() of the new result."""
    argv, it = [], iter(json.loads((REPO / stored).read_text())["config"]["argv"])
    for a in it:
        if a in ("--mb-freq", "--mb-freq-partial", "--result-dir"):
            next(it)
        else:
            argv.append(a)
    argv += ["--mb-freq", f"{fc:g}", "--mb-freq-partial", f"{fp:g}", "--result-dir", str(OUT)]
    out = OUT / pathlib.Path(stored).parent.name / pathlib.Path(stored).name
    lat = json.loads(out.read_text())["config"]["latency"] if out.exists() else {}
    if (lat.get("mb_freq_hz"), lat.get("mb_freq_partial_hz")) != (fc, fp):
        with open(log_path, "a") as lf:
            lf.write(f"\n$ {' '.join(argv)}\n")
            lf.flush()
            subprocess.run([PY, str(ESTIMATOR), *argv], stdout=lf, stderr=subprocess.STDOUT,
                           cwd=REPO, check=True)
    new, ref = summarize(out), summarize(REPO / stored)
    if (new["errors"], new["epochs"], new["accept"]) != (ref["errors"], ref["epochs"], ref["accept"]):
        raise RuntimeError(f"{out}: {new['errors']} errors / accept {new['accept']} "
                           f"vs stored {ref['errors']} / {ref['accept']}")
    return new


TIME_KEYS = ("prep_us", "gate_us", "feedback_us", "gap_decode_us", "accept")


def refresh_record(r: dict, fc: float, fp: float) -> dict:
    """Summary record r with its estimator results re-run at (fc, fp): same t_h*, bracket and q;
    new times, tc-matched baseline mixture and reductions. The 1M t_h sweep is dropped."""
    n = copy.deepcopy(r)
    log_path = OUT / r["circuit"] / "estimation.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    n["baseline"] = rerun(r["baseline"]["file"], fc, fp, log_path)
    n["partial"] = rerun(r["partial"]["file"], fc, fp, log_path)
    n["reduction"] = 1 - n["partial"]["prep_us"] / n["baseline"]["prep_us"]
    t = n["tc_matched"]
    t["grid"] = {k: rerun(g["file"], fc, fp, log_path) for k, g in r["tc_matched"]["grid"].items()}
    (t1, t2), q = t["bracket"], t["q"]
    t["baseline"].update({k: (1 - q) * t["grid"][str(t1)][k] + q * t["grid"][str(t2)][k]
                          for k in TIME_KEYS})
    t["reduction"] = 1 - n["partial"]["prep_us"] / t["baseline"]["prep_us"]
    n.pop("sweep", None)
    n.update(frequency_hz=fc, frequency_partial_hz=fp,
             clock_from=paths.rel(SYNTH), ref_summary=paths.rel(REF))
    return n


def markdown(ref: dict, summary: dict) -> str:
    lines = ["| d1 | d2 | clock MHz C / P | complete µs @tc_b | partial µs | iso-LER reduction |",
             "|---|---|---|---|---|---|"]
    for name, n in sorted(summary.items(), key=lambda kv: (kv[1]["d1"], kv[1]["d2"])):
        r, t, to = ref[name], n["tc_matched"], ref[name]["tc_matched"]
        lines.append(f"| {n['d1']} | {n['d2']} | {n['frequency_hz'] / 1e6:g} / {n['frequency_partial_hz'] / 1e6:g} | "
                     f"{t['baseline']['prep_us']:.2f} ({to['baseline']['prep_us']:.2f}) | "
                     f"{n['partial']['prep_us']:.2f} ({r['partial']['prep_us']:.2f}) | "
                     f"{t['reduction']:.1%} ({to['reduction']:.1%}) |")
    return ("\n".join(lines) + "\n\nIn brackets: the reference summary "
            f"({REF.name}, one assumed clock per d2 for both decoders).\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--p", type=float, default=0.001)
    ap.add_argument("--only", nargs="*", default=None, help="circuit name substrings")
    args = ap.parse_args()
    ref, clk = json.loads(REF.read_text()), clocks(args.p)
    path = OUT / f"{REF.stem}_fmax.json"
    summary = json.loads(path.read_text()) if path.exists() else {}
    for name, r in sorted(ref.items(), key=lambda kv: (kv[1]["d1"], kv[1]["d2"])):
        if (r["p"] != args.p or r.get("th_star") is None
                or (args.only and not any(s in name for s in args.only))):
            continue
        fc, fp = clk[name]
        log(f"=== {name}  complete {fc / 1e6:g} MHz, partial {fp / 1e6:g} MHz")
        summary[name] = n = refresh_record(r, fc, fp)
        path.write_text(json.dumps(summary, indent=1))
        log(f"  partial {n['partial']['prep_us']:.2f} us vs tc-matched complete "
            f"{n['tc_matched']['baseline']['prep_us']:.2f} us: {n['tc_matched']['reduction']:.1%} "
            f"(was {r['tc_matched']['reduction']:.1%})")
    path.with_suffix(".md").write_text(markdown(ref, summary))
    log("FMAX ESTIMATION DONE")


if __name__ == "__main__":
    main()
