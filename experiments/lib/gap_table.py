# gap_table.py — per-shot gap tables: sampling, gating-rule statistics and the
# input fingerprints that guard table and result reuse.
#
# A table stores, per post-selected shot, the complete gap gc, the partial gap
# gp (-1 without a partial decoder) and err (complete prediction != observable).
# Any gating rule's accept rate and LER follow from it without re-decoding.

import hashlib
import json
import pathlib

import numpy as np

import paths
from circuit_folder import load_circuit_folder, compile_samplers

GAP_TABLE_DIR = paths.OUT / "gap_tables"       # <circuit>/<partial tag>_s<seed>.npz (+ .meta.json)


def rule_stats(gc, gp, err, *, tc, tl=None, th=None):
    """(accepted, errors, ler) of a gating rule over the table (numpy arrays).
    th None: complete decoder only, accept gc >= tc. Else two-stage: accept
    gp > th, or gp >= tl and gc >= tc."""
    if th is None:
        acc = gc >= tc
    else:
        fast = gp > th
        acc = fast | ((gp >= (tl or 0)) & ~fast & (gc >= tc))
    n = int(acc.sum()); e = int((acc & err).sum())
    return n, e, (e / n if n else float("nan"))


def select_operating_point(gc, gp, err, tc, rel_tol, tc_grid):
    """Two-stage operating point from a per-shot gap table, held out: t_h* is the
    smallest t_h in [t_c, cap] whose LER on the FIRST half is within (1 + rel_tol)
    of the complete rule's, and every reported LER plus the LER-matched baseline
    come from the SECOND half. The baseline is a per-preparation randomized
    threshold, t1 w.p. 1-q and t2 w.p. q on `tc_grid`, so its LER and its mean
    time are linear mixtures with the same q = (L1 - LER_pcp) / (L1 - L2).
    Returns th_star, cap, the evaluation-half statistics and the bracket."""
    tc = float(tc); cap = int(gp.max())
    h = len(gc) // 2
    A = (gc[:h], gp[:h], err[:h]); B = (gc[h:], gp[h:], err[h:])
    ler_bA = rule_stats(*A, tc=tc)[2]
    th_star = None
    for th in range(int(tc), cap + 1):
        if rule_stats(*A, tc=tc, tl=0, th=th)[2] <= (1 + rel_tol) * ler_bA:
            th_star = th; break
    n_b, e_b, ler_b = rule_stats(*B, tc=tc)
    n_p, e_p, ler_p = rule_stats(*B, tc=tc, tl=0, th=th_star)
    grid_s = {t: rule_stats(*B, tc=t) for t in sorted(set(tc_grid) | {int(tc)})}
    tcs = sorted(grid_s); note = ""
    if ler_p > grid_s[tcs[0]][2]:
        t1 = t2 = tcs[0]; q = 0.0; note = f"pcp LER above tc={tcs[0]} (clamped)"
    elif ler_p < grid_s[tcs[-1]][2]:
        t1 = t2 = tcs[-1]; q = 0.0; note = f"pcp LER below tc={tcs[-1]} (clamped)"
    else:
        for a, b in zip(tcs, tcs[1:]):
            L1, L2 = grid_s[a][2], grid_s[b][2]
            if L1 >= ler_p >= L2:
                t1, t2 = a, b; q = (L1 - ler_p) / (L1 - L2) if L1 != L2 else 0.0; break
    return dict(th_star=th_star, cap=cap, eval_shots=len(gc) - h,
                n_base=int(n_b), e_base=int(e_b), ler_base=ler_b,
                n_pcp=int(n_p), e_pcp=int(e_p), ler_pcp=ler_p,
                grid={t: (int(v[0]), int(v[1]), v[2]) for t, v in grid_s.items()},
                t1=t1, t2=t2, q=q, tc_b=t1 + q * (t2 - t1), note=note)


def mask_fingerprint(folder, partial):
    """sha of the decoder inputs a table depends on: the complete DEM and, for
    a partial tag, its mask and contracted DEM. Stored in the meta, checked on reuse."""
    h = hashlib.sha256((folder / "desaturated_with_obs.dem").read_bytes())
    if partial:
        h.update((folder / partial / "mask_bool.npy").read_bytes()); h.update((folder / partial / "contracted.dem").read_bytes())
    return h.hexdigest()[:16]


def mb_fingerprint(path):
    """sha of a micro-blossom characterization file's content without its `raw` section,
    which records a machine-specific cache path and not an input of the result."""
    path = pathlib.Path(path)
    if not path.exists():
        return None
    j = {k: v for k, v in json.loads(path.read_text()).items() if k != "raw"}
    return hashlib.sha256(json.dumps(j, sort_keys=True).encode()).hexdigest()[:16]


def result_fingerprint(folder, partial, *, mb_shots, mb_seed, mb_freq_hz, mb_freq_partial_hz=None,
                       control_latency=None, mb_result_dir=None):
    """Every input an estimator result depends on: the mask fingerprint plus the
    content sha of the MB characterization file(s) and the sha of the control-latency
    profile. Recorded in the result JSON (config.inputs) and compared before reuse."""
    folder = pathlib.Path(folder)
    def sha(path):
        return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()[:16] if path and pathlib.Path(path).exists() else None
    mbdir = pathlib.Path(mb_result_dir) if mb_result_dir else paths.RESULT / "mb_characterization"
    ftag = f"{mb_freq_hz / 1e6:g}MHz"
    ptag = f"{(mb_freq_partial_hz or mb_freq_hz) / 1e6:g}MHz"
    fp = {"mask_sha": mask_fingerprint(folder, partial),
          "mb_complete_sha": mb_fingerprint(mbdir / f"{folder.name}__complete__s{mb_seed}_n{mb_shots}_{ftag}_realsched.json"),
          "mb_partial_sha": mb_fingerprint(mbdir / f"{folder.name}__{partial}__s{mb_seed}_n{mb_shots}_{ptag}_realsched.json") if partial else None,
          "control_latency_sha": sha(control_latency)}
    return fp


def decode_chunk(folder, partial, seed, chunk, want, batch):
    """Sample until `want` post-selected shots are collected for this chunk
    (sampler seed = seed * 1_000_003 + chunk, so chunks are reproducible).
    Returns (gc, gp, err, attempts, passed); gaps are integer dB, rounded up."""
    cf = load_circuit_folder(folder, partial)
    complete, part = compile_samplers(cf)
    sampler = cf.gap_circuit.compile_detector_sampler(seed=seed * 1_000_003 + chunk)
    gcs, gps, errs = [], [], []
    attempts = passed = 0          # post-selection acceptance is counted BEFORE truncation
    got = 0
    while got < want:
        dets, obs = sampler.sample(batch, separate_observables=True, bit_packed=True)
        keep = ~np.any(dets & complete._discard_mask, axis=1)
        attempts += batch; passed += int(keep.sum())
        dets, obs = dets[keep], obs[keep][:, 0]
        if not len(dets):
            continue
        take = min(len(dets), want - got)
        dets, obs = dets[:take], obs[:take]
        # partial first: it repacks (non-mutating); the complete decode mutates in place
        if part is not None:
            _, gp = part._decode_batch_overwrite_last_byte(dets)
            gps.append(np.ceil(gp).astype(np.int16))
        pred, gc = complete._decode_batch_overwrite_last_byte(dets)
        gcs.append(np.ceil(gc).astype(np.int16))
        errs.append((pred.astype(bool) != obs.astype(bool)))
        got += take
    gc = np.concatenate(gcs); err = np.concatenate(errs)
    gp = np.concatenate(gps) if gps else np.full(len(gc), -1, np.int16)
    return gc, gp, err, attempts, passed
