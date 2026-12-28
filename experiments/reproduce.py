#!/usr/bin/env python3
"""Entry point for reproducing the paper's results.

Every level writes under <MAGICFIRM_OUT>/reproduce/<level>/ and never into
experiments/data/circuits/ or experiments/result/, the paper's data.

    python experiments/reproduce.py figures [--only NAME ...] [--out-dir DIR]
        Redraw every figure and table from the stored results under
        experiments/result/ into <out>/reproduce/figures/. Minutes; needs
        only the Python environment.
    python experiments/reproduce.py quick [--out-dir DIR] [--workers N]
        The method end to end on one small circuit (d_cultiv 3, d_escape 11,
        p 1e-3): circuit folder, detector scores, mask and contracted DEM,
        preparation-time estimation and a gap table. A few minutes with
        8 workers; writes under <out>/reproduce/quick/.
    python experiments/reproduce.py representative [--d1 D --d2 D --p P] [--seed S] [--stored-decoder] [--workers N] ...
        One of the paper's configurations (default the flagship: d_cultiv 3,
        d_escape 15, p 1e-3) recomputed from scratch with the paper's settings
        for it: circuit, detector scores, mask, decoder latencies measured on
        micro-blossom, board tree and control latencies, the gap table, the
        operating point t_h* and the LER-matched baseline, and the estimator
        runs behind the preparation-time reduction, each printed next to the
        paper's value. --stored-decoder uses the paper's mask and stored
        characterization instead (no container needed); --seed 0 draws the
        paper's exact samples. The flagship takes about 1.5 hours with 8
        workers; writes under <out>/reproduce/representative/<circuit>/.
    python experiments/reproduce.py full [--stage NAME ...] [--dry-run] [--workers N]
        The paper's campaigns with the paper's parameters, in order, each
        stage resumable: circuits, essentials, masks, control, estimation,
        gap_tables, thresholds, ablation, figures. Days of compute, about
        70 GB under <out>/reproduce/full/, which holds its own circuits/ and
        result/ in the layout of experiments/; a stage skips what is already
        there. The masks stage and the masked-syndrome part of ablation need
        the micro-blossom toolchain container. The FPGA synthesis (Vivado)
        is a separate flow under hardware/; its results are copied in.

Each figure or table is produced by one script under experiments/figures/,
which can also be run on its own (see its --help).
"""
import argparse
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "lib"))
import paths                                                               # noqa: E402
from naming import FREQ_BY_D2, parse_name, freq_tag                        # noqa: E402

FIG = paths.EXPERIMENTS / "figures"
R = paths.RESULT
REPRODUCE = paths.OUT / "reproduce"            # one workspace per level
FLAGSHIP = "end2end_d1=3_d2=15_r1=3_r2=0_p=0.001_inj=unitary_b=Y"

# name, what it shows, script, arguments (the output folder is appended via `out_flag`)
FIGURES = [
    ("gap_shift_and_threshold_sweep", "detector gap-shift maps and preparation time vs t_c, with the consumption pipeline",
     FIG / "fig_gap_shift_and_threshold_sweep.py",
     ["--sens", R / "gap_sensitivity" / FLAGSHIP / "overall_gap_sens_s0_n2000000.json",
      "--sweep", R / "runtime_estimation" / FLAGSHIP / "threshold_sweep_partial_qexp250_cl_wc15_fb3100_csq14f29.json",
      "--pipeline", FIG / "assets" / "pipeline.svg"], "--fig-dir"),
    ("mask_slices", "LAP base mask and its structural closure on one code slice",
     FIG / "fig_mask_slices.py", [], "--out-dir"),
    ("mask_size_sensitivity", "gap agreement vs retained-detector fraction",
     FIG / "fig_mask_size_sensitivity.py", [], "--fig-dir"),
    ("dem_contraction_ablation", "decode latency and gap agreement: complete, masked, contracted",
     FIG / "fig_dem_contraction_ablation.py", [], "--fig-dir"),
    ("iso_ler_scaling", "preparation time at matched LER vs d_escape and p",
     FIG / "fig_iso_ler_scaling.py", [], "--out"),
    ("pareto_frontiers", "preparation time vs LER frontiers and their sensitivity",
     FIG / "fig_pareto_frontiers.py", [], "--out"),
    ("table_mask_strategies", "geometric vs LAP vs LAP + closure at matched size",
     FIG / "table_mask_strategies.py", sorted((R / "mask_ablation").glob("heuristics_*_N336.json")), "--out-dir"),
    ("table_control_latency", "compiled control trees and worst-case latencies",
     FIG / "table_control_latency.py", [], "--out-dir"),
    ("table_fpga_resources", "per-role FPGA resources and Fmax",
     FIG / "table_fpga_resources.py", [], "--out-dir"),
]


def run_figures(args) -> int:
    out = args.out_dir.resolve(); out.mkdir(parents=True, exist_ok=True)
    todo = [f for f in FIGURES if not args.only or f[0] in args.only]
    unknown = set(args.only or []) - {f[0] for f in FIGURES}
    if unknown:
        sys.exit(f"unknown figure name(s): {sorted(unknown)}; choose from {[f[0] for f in FIGURES]}")
    failed = []
    for name, what, script, extra, out_flag in todo:
        cmd = [sys.executable, str(script), *map(str, extra), out_flag, str(out)]
        log = out / f"{name}.log"
        r = subprocess.run(cmd, cwd=paths.REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log.write_text(" ".join(cmd) + "\n\n" + r.stdout)
        status = "ok" if r.returncode == 0 else f"FAILED (rc {r.returncode}, see {log.name})"
        print(f"{name:32s} {status}")
        if r.returncode:
            failed.append(name); print(r.stdout[-1500:])
    print(f"\noutputs in {out}")
    for name, what, *_ in todo:
        if name not in failed:
            print(f"  {name:32s} {what}")
    return 1 if failed else 0


# ---------------------------------------------------------------- quick
GEN = paths.EXPERIMENTS / "generate"
QUICK_D1, QUICK_D2, QUICK_P = 3, 11, 0.001
QUICK_NAME = f"end2end_d1={QUICK_D1}_d2={QUICK_D2}_r1={QUICK_D1}_r2=0_p={QUICK_P:g}_inj=unitary_b=Y"
QUICK_KQ, QUICK_TAG = 200, "partial_qexp200_cl_wc15"
QUICK_ESSENTIALS_SHOTS, QUICK_EPOCHS, QUICK_TABLE_SHOTS = 200_000, 200_000, 1_000_000
TC, TH = 35, 45
# decoder latencies (parallel mean, us) measured on the RTL simulator for this circuit
# at 77 MHz; used as constants when the stored characterization is absent
FALLBACK_LATENCY_US = {"complete": 4.34587, "partial": 2.566745}


def sh(cmd, log, env=None, cwd=None):
    """Run one stage; append its command and output to `log`; raise on failure."""
    import os
    cmd = [str(c) for c in cmd]
    with open(log, "a") as lf:
        lf.write("$ " + " ".join(cmd) + "\n"); lf.flush()
        r = subprocess.run(cmd, cwd=cwd or paths.REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           env={**os.environ, **(env or {})})
        lf.write(r.stdout + "\n")
    if r.returncode:
        print(r.stdout[-2000:]); raise SystemExit(f"stage failed (rc {r.returncode}); log: {log}")
    return r.stdout


def quick_latency_us():
    """Stored micro-blossom means for the quick circuit, else the fallback."""
    import json
    mb = R / "mb_characterization"
    files = {"complete": mb / f"{QUICK_NAME}__complete__s0_n1000_77MHz_realsched.json",
             "partial": mb / f"{QUICK_NAME}__{QUICK_TAG}__s0_n1000_77MHz_realsched.json"}
    if all(f.exists() for f in files.values()):
        return {k: json.loads(f.read_text())["latency"]["parallel"]["mean_us"] for k, f in files.items()}, "stored MB characterization"
    return dict(FALLBACK_LATENCY_US), "built-in constants"


def estimator_summary(path):
    import json
    j = json.loads(pathlib.Path(path).read_text())
    ready = j["config"]["estimator"]["stage_names"].index("ready")
    us = j["records_until_success"]
    return {k: us[k]["mean"][ready] / 1000 for k in ("total", "gate", "feedback", "gap_decode")} | {
        "ler": j["logical_error_rate"], "accept": j["accept_rate"], "epochs": j["epoch"]}


def run_quick(args) -> int:
    import json, time
    import numpy as np
    from gap_table import rule_stats
    W = args.workers
    Q = (args.out_dir or REPRODUCE / "quick").resolve(); (Q / "logs").mkdir(parents=True, exist_ok=True)
    env = {"MAGICFIRM_OUT": str(Q)}           # traces, gap tables and caches of this run live under Q
    folder = Q / "circuits" / QUICK_NAME
    stem = folder / f"{QUICK_NAME}.stim"
    print(f"quick reproduction: {QUICK_NAME}, {W} workers, workspace {Q}\n")
    t0 = time.time()
    def stage(n, what, done, cmd, log, **kw):
        if done():
            print(f"[{n}/6] {what:38s} exists, skip"); return
        t = time.time(); sh(cmd, Q / "logs" / log, env=env, **kw)
        print(f"[{n}/6] {what:38s} {time.time() - t:5.0f} s")
    py = sys.executable
    stage(1, "circuit folder + gap DEM", lambda: (folder / "postselected_detectors.json").exists(),
          [py, GEN / "gen_circuit_folders.py", "--d1", QUICK_D1, "--d2", QUICK_D2, "--p", QUICK_P, "--out-root", Q / "circuits"], "1_circuit.log")
    ess = folder / f"{QUICK_NAME}_logical_ambiguity_shots{QUICK_ESSENTIALS_SHOTS}.json"
    stage(2, f"logical-ambiguity scores, {QUICK_ESSENTIALS_SHOTS:,} shots", ess.exists,
          [py, paths.ALGORITHMS / "gen_essentials.py", "--circuit", stem, "--out", folder, "--type", "logical_ambiguity",
           "--shots", QUICK_ESSENTIALS_SHOTS, "--workers", W], "2_essentials.log")
    stage(3, f"mask K_Q={QUICK_KQ} + closure + contraction", lambda: (folder / QUICK_TAG / "contracted.dem").exists(),
          [py, paths.ALGORITHMS / "gen_partial_mask_dem.py", "--out", folder, "--base-size", QUICK_KQ, "--q-type", "exp",
           "--closure", "--contract", "--weight-cutoff", 15.0, "--essentials-logical-ambiguity", ess], "3_mask.log")
    lat, lat_src = quick_latency_us()
    print(f"      decoder latency: complete {lat['complete']:.2f} us, partial {lat['partial']:.2f} us ({lat_src})")
    est_dir = Q / "estimation"
    common = ["--epochs", QUICK_EPOCHS, "--latency", "constant", "--decoder-ns", lat["complete"] * 1000,
              "--partial-decoder-ns", lat["partial"] * 1000, "--trace", "--workers", W, "--out-root", Q, "--result-dir", est_dir]
    w = f"_w{W}" if W > 1 else ""
    single = est_dir / QUICK_NAME / f"complete__single_tc{TC}__lat-constant_trace-s0_e{QUICK_EPOCHS}{w}.json"
    pcp = est_dir / QUICK_NAME / f"{QUICK_TAG}__pcp_tc{TC}_tl0_th{TH}__lat-constant_trace-s0_e{QUICK_EPOCHS}{w}.json"
    stage(4, f"estimator, complete only, t_c={TC}", single.exists,
          [py, GEN / "run_runtime_estimation.py", folder, "--mode", "single", "--tc", TC, *common], "4_single.log")
    stage(5, f"estimator, two-stage, t_c={TC} t_h={TH}", pcp.exists,
          [py, GEN / "run_runtime_estimation.py", folder, "--partial", QUICK_TAG, "--mode", "pcp", "--tc", TC, "--tl", 0, "--th", TH, *common], "5_pcp.log")
    table = Q / "gap_tables" / QUICK_NAME / f"{QUICK_TAG}_s0.npz"
    stage(6, f"gap table, {QUICK_TABLE_SHOTS:,} shots", table.exists,
          [py, GEN / "collect_gap_table.py", folder, "--partial", QUICK_TAG, "--shots", QUICK_TABLE_SHOTS, "--seed", 0, "--workers", W], "6_gap_table.log")
    # summary
    s1, s2 = estimator_summary(single), estimator_summary(pcp)
    z = np.load(table); gc, gp, err = z["gc"], z["gp"], z["err"]
    n1, e1, l1 = rule_stats(gc, gp, err, tc=TC); n2, e2, l2 = rule_stats(gc, gp, err, tc=TC, tl=0, th=TH)
    red = 1 - s2["total"] / s1["total"]
    summary = {"circuit": QUICK_NAME, "mask": QUICK_TAG, "latency_us": lat, "latency_source": lat_src,
               "complete": {**s1, "table_ler": l1, "table_accept_errors": [n1, e1]},
               "two_stage": {**s2, "th": TH, "table_ler": l2, "table_accept_errors": [n2, e2]},
               "reduction": red, "elapsed_s": time.time() - t0}
    (Q / "summary.json").write_text(json.dumps(summary, indent=1))
    print(f"\nscheme       prep (us)   gate   feedback  gap-decode   LER (table, {len(gc):,} shots)")
    for name, s, l in (("complete", s1, l1), ("two-stage", s2, l2)):
        print(f"{name:12s} {s['total']:8.2f} {s['gate']:7.2f} {s['feedback']:8.2f} {s['gap_decode']:10.2f}   {l:.2e}")
    print(f"\ntwo-stage reduces mean preparation time by {red:.1%} (t_c={TC}, t_h={TH}); "
          f"summary in {Q / 'summary.json'}; {summary['elapsed_s']:.0f} s")
    return 0


# ---------------------------------------------------------------- full
import json
import shutil

COMPILER = paths.REPO / "hardware" / "compiler" / "control_system"
CS_Q, CS_F = 14, 29
ESS_SHOTS = 2_000_000
GRID_D1 = (3, 5)                     # the paper's grid: d_cultiv 3 and 5 at the generator's default d_escape and p lists
FLAGSHIPS = {3: "end2end_d1=3_d2=15_r1=3_r2=0_p=0.001_inj=unitary_b=Y", 5: "end2end_d1=5_d2=15_r1=5_r2=0_p=0.001_inj=unitary_b=Y"}
# threshold sweeps of the design-space figures: (circuit, mask tag); their gap tables
# hold 100M shots (d_cultiv 3) or 1B shots (d_cultiv 5); every other campaign circuit 20M
SWEEPS = [(f"end2end_d1=3_d2=15_r1=3_r2=0_p={p}_inj=unitary_b=Y", f"partial_qexp{k}_cl_wc15")
          for p, ks in (("0.0005", (100, 250)), ("0.0009", (250,)), ("0.001", (250, 350, 600))) for k in ks] + \
         [("end2end_d1=5_d2=15_r1=5_r2=0_p=0.0005_inj=unitary_b=Y", "partial_qexp250_cl_wc15"),
          ("end2end_d1=5_d2=15_r1=5_r2=0_p=0.001_inj=unitary_b=Y", "partial_qexp450_cl_wc15")]
GAP_TABLE_SHOTS = {(n, t): (1_000_000_000 if n.startswith("end2end_d1=5_") else 100_000_000) for n, t in SWEEPS}
GAP_CHUNK = 100_000                  # post-selected shots per chunk; part of a table's identity
MASK_SIZE_SWEEP = {3: (250, 350, 450, 600, 800), 5: (250, 350, 450, 550, 700)}
STAGES = ["circuits", "essentials", "masks", "control", "estimation", "gap_tables", "thresholds", "ablation", "figures"]


def mb_toolchain_available() -> bool:
    if not shutil.which("docker"):
        return False
    r = subprocess.run(["docker", "image", "inspect", "micro-blossom:latest"], capture_output=True)
    return r.returncode == 0


def campaign_circuits():
    """(name, mask tag, clock) of every circuit with a chosen mask, from the mask campaign."""
    f = R / "mask_campaign" / "summary.json"
    if not f.exists():
        return []
    return [(n, r["partial_tag"], r["frequency_hz"]) for n, r in sorted(json.loads(f.read_text()).items())
            if r.get("partial_tag")]


def profile_of(name):
    return paths.CIRCUITS / name / "control_system" / f"latency_q{CS_Q}_f{CS_F}.json"


def full_stage_commands(stage, W, mb_ok):
    """[(description, command, done-check or None, cwd)] for one stage.
    A None done-check means the driver resumes by itself."""
    py, alg = sys.executable, paths.ALGORITHMS
    C = paths.CIRCUITS
    out = []
    if stage == "circuits":
        out.append(("circuit folders, paper grid", [py, GEN / "gen_circuit_folders.py", "--d1", *GRID_D1], None, None))
    elif stage == "essentials":
        for f in sorted(C.glob("end2end_*")):
            ess = f / f"{f.name}_logical_ambiguity_shots{ESS_SHOTS}.json"
            out.append((f"essentials {f.name}", [py, alg / "gen_essentials.py", "--circuit", f / f"{f.name}.stim", "--out", f,
                        "--type", "logical_ambiguity", "--shots", ESS_SHOTS, "--workers", W], ess.exists, None))
    elif stage == "masks":
        cmd = [py, GEN / "run_mask_campaign.py", "--eval-workers", W, "--mb-workers", min(W, 8)]
        if not mb_ok:
            cmd.append("--no-mb")
        out.append(("mask campaign: sweep K_Q, select, generate, characterize on micro-blossom" + ("" if mb_ok else " (toolchain missing: --no-mb)"), cmd, None, None))
    elif stage == "control":
        for n, _, _ in campaign_circuits() or [(f.name, None, None) for f in sorted(C.glob("end2end_*"))]:
            links = C / n / "control_system" / f"links_q{CS_Q}_f{CS_F}.json"
            out.append((f"board tree {n}", [py, COMPILER / "gen_control_config.py", C / n, "--q", CS_Q, "--fanout", CS_F], links.exists, COMPILER))
            out.append((f"latency profile {n}", [py, alg / "control_latency.py", C / n, "--q", CS_Q, "--fanout", CS_F, "--legacy-link", "--save"],
                        profile_of(n).exists, None))
    elif stage == "estimation":
        cs = ["--cs", f"{CS_Q},{CS_F}"]
        out.append(("baseline + two-stage sweep, 1M epochs", [py, GEN / "run_estimation_campaign.py", *cs, "--epochs", 1_000_000, "--workers", W], None, None))
        out.append(("operating points, 10M epochs", [py, GEN / "run_estimation_campaign.py", *cs, "--reuse-th-from", R / "runtime_estimation" / f"summary_csq{CS_Q}f{CS_F}.json",
                    "--epochs", 10_000_000, "--workers", W], None, None))
    elif stage == "gap_tables":
        chosen = {(n, t) for n, t, _ in campaign_circuits()}
        for n, tag in sorted(chosen) + [p for p in SWEEPS if p not in chosen]:
            if (n, tag) not in chosen:       # a sweep mask the campaign did not choose: generate it and measure its decoder first
                k, f = int(re.search(r"qexp(\d+)", tag).group(1)), FREQ_BY_D2[parse_name(n)[1]]
                out.append((f"mask {tag} {n}", [py, alg / "gen_partial_mask_dem.py", "--out", C / n, "--base-size", k, "--q-type", "exp", "--closure",
                            "--contract", "--weight-cutoff", 15.0], (C / n / tag / "contracted.dem").exists, None))
                mb = R / "mb_characterization" / f"{n}__{tag}__s0_n1000_{freq_tag(f)}_realsched.json"
                if mb_ok or mb.exists():
                    out.append((f"micro-blossom {n} {tag}", [py, GEN / "run_mb_characterization.py", C / n, "--partial", tag, "--shots", 1000,
                                "--seed", 0, "--frequency", f, "--workers", min(W, 8)], mb.exists, None))
            shots = GAP_TABLE_SHOTS.get((n, tag), 20_000_000)
            out.append((f"gap table {n} {tag} {shots // 1_000_000}M", [py, GEN / "collect_gap_table.py", C / n, "--partial", tag, "--shots", shots,
                        "--seed", 0, "--chunk", GAP_CHUNK, "--workers", W], None, None))
    elif stage == "thresholds":
        cs = ["--cs", f"{CS_Q},{CS_F}"]
        out.append(("select t_h* from the gap tables", [py, GEN / "select_th_from_tables.py", *cs, "--rel-tol", 0.25, "--tc-grid", 29, 31, 33, 35], None, None))
        out.append(("LER-matched baselines", [py, GEN / "run_tc_match.py", *cs, "--epochs", 10_000_000], None, None))
        for n, tag in SWEEPS:
            base = [py, GEN / "collect_threshold_sweep.py", C / n, "--partial", tag, "--feedback-ns", 3100, "--control-latency", profile_of(n),
                    "--epochs", 1_000_000, "--workers", W]
            out.append((f"threshold sweep {n} {tag}", base + ["--tc-grid", 30, 35, 40, 45, 50, 55, 60, 65, 67], None, None))
            out.append((f"two-stage envelope {n} {tag}", base + ["--modes", "pcp", "--th-grid", 30, 35, 40, 45, 50, 55, 60, 65, 67, "cap"], None, None))
    elif stage == "ablation":
        for d1, n in FLAGSHIPS.items():
            out.append((f"gap sensitivity {n}", [py, GEN / "run_gap_sensitivity.py", C / n, "--shots", 2_000_000, "--seed", 0, "--workers", W, "--cmap", "black_red"],
                        (R / "gap_sensitivity" / n / "overall_gap_sens_s0_n2000000.json").exists, None))
        for d2 in (13, 15, 17):
            n = f"end2end_d1=3_d2={d2}_r1=3_r2=0_p=0.001_inj=unitary_b=Y"
            out.append((f"mask strategies {n}", [py, GEN / "run_mask_heuristics.py", C / n, "--ref", "partial_qexp250_cl_wc15", "--size", 336,
                        "--shots", 200_000, "--workers", W], (R / "mask_ablation" / f"heuristics_{n}_N336.json").exists, None))
        for d1, n in FLAGSHIPS.items():
            for k in MASK_SIZE_SWEEP[d1]:
                tag = f"partial_qexp{k}_cl_wc15"
                out.append((f"mask {tag} {n}", [py, alg / "gen_partial_mask_dem.py", "--out", C / n, "--base-size", k, "--q-type", "exp", "--closure",
                            "--contract", "--weight-cutoff", 15.0], (C / n / tag / "contracted.dem").exists, None))
                out.append((f"mask accuracy {n} {tag}", [py, GEN / "collect_mask_ablation.py", C / n, "--partial", tag, "--shots", 200_000, "--seed", 0, "--workers", W],
                            (R / "mask_ablation" / "accuracy" / n / f"{tag}_s0.json").exists, None))
        for n, tag, f in campaign_circuits():
            if not n.startswith("end2end_d1=3_"):
                continue
            out.append((f"mask accuracy {n} {tag}", [py, GEN / "collect_mask_ablation.py", C / n, "--partial", tag, "--shots", 200_000, "--seed", 0, "--workers", W],
                        (R / "mask_ablation" / "accuracy" / n / f"{tag}_s0.json").exists, None))
            out.append((f"pymatching latency {n} {tag}", [py, GEN / "collect_pymatching_latency.py", C / n, "--partial", tag],
                        (R / "mask_ablation" / "pymatching" / f"{n}__{tag}_s0.json").exists, None))
            ftag = f"{f / 1e6:g}MHz"
            masked = R / "mb_characterization" / f"{n}__complete__s0_n1000_{ftag}_realsched_mask-{tag}.json"
            if mb_ok or masked.exists():
                out.append((f"micro-blossom, masked syndrome {n} {tag}", [py, GEN / "run_mb_characterization.py", C / n, "--mask-only", tag, "--shots", 1000,
                            "--seed", 0, "--frequency", f, "--workers", min(W, 8)], masked.exists, None))
        out.append(("mask-size table", [py, GEN / "collect_mask_size_table.py"], None, None))
        out.append(("control-parameter sensitivity, d_cultiv 3 flagship", [py, GEN / "run_control_sensitivity.py", "--only", FLAGSHIPS[3],
                    "--summary", f"summary_csq{CS_Q}f{CS_F}.json", "--q", 14, 20, "--gbps", 10, 25, "--l-fixed", 100, 157, 300, "--clock", 100, 200, "--legacy-link", "--workers", W], None, None))
    elif stage == "figures":
        out.append(("paper figures and tables", [py, paths.EXPERIMENTS / "reproduce.py", "figures", "--out-dir", R / "figures"], None, None))
    return out


STORED = paths.EXPERIMENTS / "result"          # the paper's results, read only


def run_full(args) -> int:
    import os, shutil, time
    inside = os.environ.get("MAGICFIRM_REPRODUCE_FULL")
    ws = pathlib.Path(inside) if inside else REPRODUCE / "full"
    if not inside:
        # Point every path at the workspace and restart, so that this process's
        # own path constants (R, paths.CIRCUITS) and every child script use it.
        for d in ("circuits", "result"):
            (ws / d).mkdir(parents=True, exist_ok=True)
        os.environ.update(MAGICFIRM_REPRODUCE_FULL=str(ws), MAGICFIRM_OUT=str(ws),
                          MAGICFIRM_CIRCUITS=str(ws / "circuits"), MAGICFIRM_RESULT=str(ws / "result"))
        os.execv(sys.executable, [sys.executable, *sys.argv])
    stages = args.stage or STAGES
    bad = [s for s in stages if s not in STAGES]
    if bad:
        sys.exit(f"unknown stage(s) {bad}; choose from {STAGES}")
    mb_ok = mb_toolchain_available()
    logs = ws / "logs"; logs.mkdir(parents=True, exist_ok=True)
    print(f"full reproduction in {ws}: stages {stages}; {args.workers} workers; micro-blossom toolchain "
          f"{'available' if mb_ok else 'NOT available'}; logs under {logs}\n")
    copies = [("FPGA synthesis results (Vivado flow, not rerun)", "synthesis"),
              ("decoder synthesis results (Vivado flow, not rerun)", "mb_synthesis")]
    if not mb_ok:
        copies.append(("decoder characterizations (toolchain missing)", "mb_characterization"))
    print("== stored results copied in, not regenerated")
    for what, sub in copies:
        if args.dry_run:
            print(f"   {what}\n      copy {STORED / sub} -> {R / sub}"); continue
        if (R / sub).exists():
            print(f"   {what:70s} done"); continue
        shutil.copytree(STORED / sub, R / sub); print(f"   {what:70s} copied")
    for stage in stages:
        cmds = full_stage_commands(stage, args.workers, mb_ok)
        print(f"== {stage} ({len(cmds)} commands)")
        for what, cmd, done, cwd in cmds:
            if args.dry_run:
                print(f"   {what}\n      $ " + " ".join(map(str, cmd))); continue
            if done is not None and done():
                print(f"   {what:70s} done"); continue
            t = time.time()
            sh(cmd, logs / f"{stage}.log", cwd=cwd)
            print(f"   {what:70s} {time.time() - t:6.0f} s")
    return 0


# ---------------------------------------------------------------- representative
REP_D1, REP_D2, REP_P = 3, 15, 0.001                # default: the paper's flagship
REP_TC_GRID, REP_REL_TOL = [29, 31, 33, 35], 0.25   # the thresholds stage's settings
REP_EPOCHS = 200_000


def paper_config(d1, d2, p):
    """The paper's settings and results for one configuration: mask tag and K_Q,
    decoder clock, t_c, gap-table size, operating point and LER-matched baseline
    from the stored summary; control latencies from the stored profile; the
    complete-only preparation times on the t_c grid from the stored result files."""
    import campaign as rec
    name = f"end2end_d1={d1}_d2={d2}_r1={d1}_r2=0_p={p:g}_inj=unitary_b=Y"
    summary = json.loads((R / "runtime_estimation" / f"summary_csq{CS_Q}f{CS_F}.json").read_text())
    if name not in summary or "tc_matched" not in summary[name]:
        have = sorted({(r["d1"], r["d2"], r["p"]) for r in summary.values() if "tc_matched" in r})
        sys.exit(f"no paper operating point for d1={d1} d2={d2} p={p:g}; the paper's configurations are\n  "
                 + "\n  ".join(f"--d1 {a} --d2 {b} --p {c:g}" for a, b, c in have))
    r = summary[name]
    m, ev = r["tc_matched"], r["table"]["eval_half"]
    a = argparse.Namespace(epochs=0, workers=32, cs_tag=f"_csq{CS_Q}f{CS_F}")
    grid = {}
    for t in REP_TC_GRID:
        for a.epochs in (10_000_000, 1_000_000):        # the refined run when the paper has one
            f = rec.expected_path(name, "complete", f"single_tc{t}", a)
            if f.exists():
                grid[t] = rec.summarize(f)["prep_us"]; break
    prof = json.loads(profile_of(name).read_text())
    return dict(name=name, d1=d1, d2=d2, p=p, tag=r["partial_tag"],
                kq=int(re.fullmatch(r"partial_qexp(\d+)_cl_wc15", r["partial_tag"]).group(1)),
                freq_hz=float(r["frequency_hz"]), tc=float(r["tc"]), table_shots=r["table"]["shots"],
                th_star=r["th_star"], ler_base=ev["ler_base"], ler_pcp=ev["ler_pcp"],
                t1=m["bracket"][0], t2=m["bracket"][1], q=m["q"], tc_b=m["tc_b"], grid=grid,
                prep_pcp=r["partial"]["prep_us"], prep_matched=m["baseline"]["prep_us"], reduction=m["reduction"],
                deliver_ns=prof["deliver_ns"], gap_feedback_ns=prof["gap_feedback_ns"])


def run_representative(args) -> int:
    import time
    import numpy as np
    import campaign as rec
    from gap_table import select_operating_point, mask_fingerprint
    from naming import freq_tag
    W, E, S = args.workers, args.epochs, args.seed
    P = paper_config(args.d1, args.d2, args.p)
    name, tag, tc = P["name"], P["tag"], P["tc"]
    shots = args.table_shots or P["table_shots"]
    Q = ((args.out_dir or REPRODUCE / "representative") / (name + ("_stored-decoder" if args.stored_decoder else ""))).resolve()
    (Q / "logs").mkdir(parents=True, exist_ok=True)
    env = {"MAGICFIRM_OUT": str(Q)}           # traces, gap tables and caches of this run live under Q
    folder = Q / "circuits" / name
    ref = paths.CIRCUITS / name                # the paper's folder, read only
    mb_paper = R / "mb_characterization"
    mb_dir = mb_paper if args.stored_decoder else Q / "mb_characterization"
    mb_seed = 0 if args.stored_decoder else S  # the stored characterization is the paper's trace, seed 0
    if not args.stored_decoder:
        if not mb_toolchain_available():
            sys.exit("the default run measures the decoders on micro-blossom and needs its toolchain container "
                     "(docker image micro-blossom, see the root README); without it pass --stored-decoder")
        if not Q.is_relative_to(paths.OUT):
            sys.exit(f"measuring on micro-blossom needs the workspace under MAGICFIRM_OUT ({paths.OUT}), "
                     "the directory the container mounts; pass --stored-decoder or drop --out-dir")
    print(f"representative reproduction: {name}\n{W} workers, seed {S}{' (the paper' + chr(39) + 's draws)' if S == 0 else ''}, "
          f"workspace {Q}\n"
          + ("the paper's mask and stored decoder characterization (--stored-decoder); everything else recomputed\n"
             if args.stored_decoder else
             f"everything recomputed, the decoder latencies measured on micro-blossom at {P['freq_hz'] / 1e6:g} MHz\n"))
    t0 = time.time()

    def stage(what, done, cmd, log, **kw):
        if done():
            print(f"{what:52s} exists, skip"); return
        t = time.time(); sh(cmd, Q / "logs" / log, env=env, **kw)
        print(f"{what:52s} {time.time() - t:6.0f} s")
    py, alg = sys.executable, paths.ALGORITHMS

    # inputs: circuit, scores, mask, control tree and latencies
    stage("circuit folder + gap DEM", lambda: (folder / "postselected_detectors.json").exists(),
          [py, GEN / "gen_circuit_folders.py", "--d1", P["d1"], "--d2", P["d2"], "--p", P["p"], "--out-root", Q / "circuits"], "1_circuit.log")
    mb_file = lambda v, seed=mb_seed: f"{name}__{v}__s{seed}_n{rec.MB_SHOTS}_{freq_tag(P['freq_hz'])}_realsched.json"
    if args.stored_decoder:
        if not (folder / tag / "contracted.dem").exists():
            shutil.copytree(ref / tag, folder / tag)
        print(f"{'mask and decoder latencies':52s} the paper's")
    else:
        ess = folder / f"{name}_logical_ambiguity_shots{ESS_SHOTS}.json"
        stage(f"logical-ambiguity scores, {ESS_SHOTS:,} shots", ess.exists,
              [py, alg / "gen_essentials.py", "--circuit", folder / f"{name}.stim", "--out", folder, "--type", "logical_ambiguity",
               "--shots", ESS_SHOTS, "--workers", W], "2_essentials.log")
        stage(f"mask K_Q={P['kq']} + closure + contraction", lambda: (folder / tag / "contracted.dem").exists(),
              [py, alg / "gen_partial_mask_dem.py", "--out", folder, "--base-size", P["kq"], "--q-type", "exp",
               "--closure", "--contract", "--weight-cutoff", 15.0, "--essentials-logical-ambiguity", ess], "3_mask.log")
        mine, theirs = np.load(folder / tag / "mask_bool.npy"), np.load(ref / tag / "mask_bool.npy")
        print(f"      mask: {int(mine.sum())} detectors; " + ("identical to the paper's" if (mine == theirs).all() else
              f"{int((mine != theirs).sum())} detectors differ from the paper's ({int(theirs.sum())}): the detector "
              "scores are a fresh sample"))
        for v in ("complete", tag):
            stage(f"micro-blossom latency, {'complete' if v == 'complete' else 'partial'}, {rec.MB_SHOTS} shots",
                  (mb_dir / mb_file(v)).exists,
                  [py, GEN / "run_mb_characterization.py", folder, *([] if v == "complete" else ["--partial", v]),
                   "--shots", rec.MB_SHOTS, "--seed", S, "--frequency", P["freq_hz"], "--workers", min(W, 8),
                   "--result-dir", mb_dir], "3b_micro_blossom.log")
    same_mask = mask_fingerprint(folder, tag) == mask_fingerprint(ref, tag)
    mean_us = lambda f: json.loads(f.read_text())["latency"]["parallel"]["mean_us"]
    lat = {v: (mean_us(mb_dir / mb_file(v)), mean_us(mb_paper / mb_file(v, 0))) for v in ("complete", tag)}   # the paper's files are seed 0
    print("      decoder latency, parallel mean: " + ", ".join(
        f"{'complete' if v == 'complete' else 'partial'} {m:.2f} us (paper {p:.2f})" for v, (m, p) in lat.items()))
    cs = folder / "control_system"
    links, prof = cs / f"links_q{CS_Q}_f{CS_F}.json", cs / f"latency_q{CS_Q}_f{CS_F}.json"
    stage(f"board tree, Q={CS_Q} fanout={CS_F}", links.exists,
          [py, COMPILER / "gen_control_config.py", folder, "--q", CS_Q, "--fanout", CS_F], "4_control.log", cwd=COMPILER)
    stage("control-latency profile", prof.exists,
          [py, alg / "control_latency.py", folder, "--q", CS_Q, "--fanout", CS_F, "--legacy-link", "--save"], "4_control.log")
    pr = json.loads(prof.read_text())
    print(f"      control: {pr['layers']} layers {pr['boards_per_layer']}, deliver {pr['deliver_ns']:.1f} ns, "
          f"gap feedback {pr['gap_feedback_ns']:.1f} ns (paper {P['deliver_ns']:.1f} / {P['gap_feedback_ns']:.1f})")

    # gap table and the operating point selected from it, as the thresholds stage does
    table = Q / "gap_tables" / name / f"{tag}_s{S}.npz"
    stage(f"gap table, {shots:,} post-selected shots", lambda: table.exists() and len(np.load(table)["gc"]) >= shots,
          [py, GEN / "collect_gap_table.py", folder, "--partial", tag, "--shots", shots, "--seed", S,
           "--chunk", GAP_CHUNK, "--workers", W], "5_gap_table.log")
    z = np.load(table); gc, gp, err = (z[k][:shots] for k in ("gc", "gp", "err"))   # chunks are seeded by index: the first N rows are the N-shot table
    op = select_operating_point(gc, gp, err, tc, REP_REL_TOL, REP_TC_GRID)
    th, t1, t2, q = op["th_star"], op["t1"], op["t2"], op["q"]
    print(f"      t_h* = {th} (paper {P['th_star']}); LER-matched bracket [{t1}, {t2}] q = {q:.3f} "
          f"(paper [{P['t1']}, {P['t2']}] {P['q']:.3f}) {op['note']}")

    # estimator runs at the selected thresholds
    est_dir = Q / "estimation"

    def estimate(variant, mode_args, what):
        m = dict(zip(mode_args[::2], mode_args[1::2]))
        thr = "".join(f"_{k}{m['--' + k]:g}" for k in ("tc", "tl", "th") if "--" + k in m)
        base = f"{variant}__{m['--mode']}{thr}__lat-mb_trace-s{S}_e{E}"
        # exact epochs; any worker count (each worker runs its share of the epochs on its own trace
        # partition, so the attempt set differs but the result is statistically equivalent); optional _cs tag
        found = lambda: sorted(p for p in (est_dir / name).glob(f"{base}*.json")
                               if re.fullmatch(r"(_w\d+)?(_cs\w+)?", p.name[len(base):-5]))
        stage(what, lambda: bool(found()),
              [py, GEN / "run_runtime_estimation.py", folder, *([] if variant == "complete" else ["--partial", variant]), *mode_args,
               "--epochs", E, "--latency", "mb", "--mb-freq", f"{P['freq_hz']:g}", "--mb-seed", mb_seed, "--mb-result-dir", mb_dir,
               "--trace", "--trace-seed", S, "--workers", W,
               "--control-latency", prof, "--out-root", Q, "--result-dir", est_dir], "6_estimation.log")
        return rec.summarize(found()[0])
    single = {t: estimate("complete", ["--mode", "single", "--tc", t], f"estimator, complete, t_c={t}, {E:,} epochs") for t in sorted({t1, t2})}
    pcp = estimate(tag, ["--mode", "pcp", "--tc", tc, "--tl", 0, "--th", th], f"estimator, two-stage, t_c={tc:g} t_h={th}, {E:,} epochs")
    matched = (1 - q) * single[t1]["prep_us"] + q * single[t2]["prep_us"]
    red = 1 - pcp["prep_us"] / matched

    # comparison with the paper
    rows = [("t_h*", th, P["th_star"], "d"),
            (f"LER complete @ t_c={tc:g} (eval half)", op["ler_base"], P["ler_base"], "e"),
            ("LER two-stage @ t_h* (eval half)", op["ler_pcp"], P["ler_pcp"], "e"),
            ("LER-matched t_c,b", op["tc_b"], P["tc_b"], "f"),
            *[(f"prep complete @ t_c={t} (us)", single[t]["prep_us"], P["grid"].get(t), "f") for t in single],
            ("prep two-stage @ t_h* (us)", pcp["prep_us"], P["prep_pcp"], "f"),
            ("prep LER-matched complete (us)", matched, P["prep_matched"], "f"),
            ("iso-LER reduction", red, P["reduction"], "%")]
    fmt = {"d": "{:d}", "e": "{:.2e}", "f": "{:.2f}", "%": "{:.1%}"}
    print(f"\n{'':38s} {'yours':>10s} {'paper':>10s} {'deviation':>10s}    (table {len(gc):,} shots, paper {P['table_shots']:,})")
    for label, mine, theirs, k in rows:
        dev = "" if theirs is None else (f"{mine - theirs:+d}" if k == "d" else f"{(mine - theirs) * 100:+.1f} pt" if k == "%"
                                         else f"{mine / theirs - 1:+.1%}")
        print(f"{label:38s} {fmt[k].format(mine):>10s} {fmt[k].format(theirs) if theirs is not None else '-':>10s} {dev:>10s}")
    summary = {"circuit": name, "mask": tag, "mask_identical_to_paper": same_mask, "seed": S,
               "decoder": {"source": "stored" if args.stored_decoder else "measured", "frequency_hz": P["freq_hz"],
                           "parallel_mean_us": {v: m for v, (m, _) in lat.items()},
                           "paper_parallel_mean_us": {v: p for v, (_, p) in lat.items()}},
               "control": {"deliver_ns": pr["deliver_ns"], "gap_feedback_ns": pr["gap_feedback_ns"]},
               "table": {"file": str(table), "shots": int(len(gc)), "rel_tol": REP_REL_TOL, "tc_grid": REP_TC_GRID,
                         **{k: v for k, v in op.items() if k != "grid"}, "grid": {str(t): v for t, v in op["grid"].items()}},
               "complete": {str(t): s for t, s in single.items()}, "two_stage": pcp,
               "matched_baseline_prep_us": matched, "iso_ler_reduction": red,
               "paper": P, "epochs": E, "workers": W, "elapsed_s": time.time() - t0}
    (Q / "summary.json").write_text(json.dumps(summary, indent=1))
    print(f"\nsummary in {Q / 'summary.json'}; {summary['elapsed_s']:.0f} s")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("figures", help="redraw every figure and table from stored results")
    f.add_argument("--only", nargs="+", metavar="NAME", help="subset: " + " ".join(x[0] for x in FIGURES))
    f.add_argument("--out-dir", type=pathlib.Path, default=REPRODUCE / "figures")
    q = sub.add_parser("quick", help="the method end to end on one small circuit")
    q.add_argument("--out-dir", type=pathlib.Path, default=None, help="workspace (default <MAGICFIRM_OUT>/reproduce/quick)")
    q.add_argument("--workers", type=int, default=8)
    rp = sub.add_parser("representative", help="one of the paper's configurations recomputed from scratch")
    rp.add_argument("--d1", type=int, default=REP_D1, help="cultivation distance")
    rp.add_argument("--d2", type=int, default=REP_D2, help="escape distance")
    rp.add_argument("--p", type=float, default=REP_P, help="physical error rate")
    rp.add_argument("--out-dir", type=pathlib.Path, default=None, help="workspace (default <MAGICFIRM_OUT>/reproduce/representative)")
    rp.add_argument("--workers", type=int, default=8)
    rp.add_argument("--table-shots", type=int, default=None,
                    help="post-selected shots of the gap table (default: the paper's for this configuration, "
                         "100M for the flagship, about an hour with 8 workers)")
    rp.add_argument("--epochs", type=int, default=REP_EPOCHS, help="accepted shots per estimator run")
    rp.add_argument("--seed", type=int, default=1,
                    help="sampling seed of the gap table, the attempt trace and the decoder measurement; 0 draws "
                         "exactly the paper's shots, any other value an independent sample (default 1)")
    rp.add_argument("--stored-decoder", action="store_true",
                    help="without the micro-blossom toolchain: use the paper's mask and its stored decoder "
                         "characterization instead of rebuilding the mask and measuring both decoders")
    fu = sub.add_parser("full", help="the paper's campaigns, resumable")
    fu.add_argument("--stage", nargs="+", metavar="NAME", help="subset, in order: " + " ".join(STAGES))
    fu.add_argument("--dry-run", action="store_true", help="print every command, run nothing")
    fu.add_argument("--workers", type=int, default=32,
                    help="estimator workers; the stored results were produced with 32 (the trace partition, and so "
                         "the exact shot set, depends on it; results with another count are statistically equivalent "
                         "and are reused when present)")
    args = ap.parse_args()
    paths.setup_imports()
    if args.cmd == "figures":
        sys.exit(run_figures(args))
    if args.cmd == "quick":
        sys.exit(run_quick(args))
    if args.cmd == "representative":
        sys.exit(run_representative(args))
    sys.exit(run_full(args))


if __name__ == "__main__":
    main()
