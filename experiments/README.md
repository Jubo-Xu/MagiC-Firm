# experiments/

Everything used to produce the paper's results: the scripts that generate
data, the scripts that draw the figures and tables, the stored results they
read, and one entry point that chains them.

```
experiments/
├── reproduce.py     entry point: figures | quick | representative | full
├── generate/        scripts that produce data (campaigns, tables, ablations)
├── figures/         one script per paper figure or table; extra/ holds diagnostics
├── tools/           maintenance scripts and the mask viewer notebook
├── lib/             code shared by the scripts (paths, naming, plotting, campaign helpers)
├── data/circuits/   inputs: one folder per circuit (circuit, DEMs, detector scores, masks)
└── result/          stored results the figures read; result/figures/ holds the outputs
```

Each subfolder has its own README describing its scripts. The method itself
lives in [`../algorithms/`](../algorithms/README.md); the scripts here only
call it.

## Reproducing the paper

Three levels, from cheapest to most complete. All need the setup in the
[root README](../README.md).

### 1. Redraw the figures from stored results

```bash
python experiments/reproduce.py figures            # a few minutes, Python only
```

Writes every figure and table to `experiments/result/figures/`. The table
below maps them to the paper.

| Paper item | Output files | Script |
|---|---|---|
| Gap-shift maps and preparation time vs t_c, with the consumption pipeline | `paper_gap_panels_*` | `figures/fig_gap_shift_and_threshold_sweep.py` |
| Mask slice before and after closure | `mask_slice_base.svg`, `mask_slice_closure.svg` | `figures/fig_mask_slices.py` |
| Gap agreement vs mask size | `mask_size.*` | `figures/fig_mask_size_sensitivity.py` |
| DEM-contraction ablation | `contraction_grid.*` | `figures/fig_dem_contraction_ablation.py` |
| Preparation time at matched LER vs d_escape and p | `paper_scaling_*` | `figures/fig_iso_ler_scaling.py` |
| Preparation time vs LER frontiers and their sensitivity | `paper_frontiers_*` | `figures/fig_pareto_frontiers.py` |
| Mask-construction strategies at matched size | `mask_heuristics_table.*` | `figures/table_mask_strategies.py` |
| Control configurations and latencies | `control_latency_table.*` | `figures/table_control_latency.py` |
| FPGA resources per board role | `fpga_resources_table.*` | `figures/table_fpga_resources.py` |

`--only NAME ...` runs a subset; names are listed by `--help`.

### 2. Run the method end to end on one small circuit

```bash
python experiments/reproduce.py quick --workers 8   # a few minutes with 8 workers
```

Circuit `d_cultiv = 3, d_escape = 11, p = 1e-3`: circuit folder, detector
scores, mask with closure and contracted DEM, complete-only and two-stage
estimation, a 1M-shot gap table, and a printed summary with the
preparation-time reduction. Decoder latencies come from the stored
micro-blossom characterization of this circuit. Everything is written under
`<output dir>/quick/`; the paper's data is not touched.

### 3. Recompute one of the paper's configurations

```bash
python experiments/reproduce.py representative --workers 8                     # the flagship, about 1.5 hours
python experiments/reproduce.py representative --stored-decoder --seed 0       # the paper's exact numbers, no container
python experiments/reproduce.py representative --d1 3 --d2 13 --p 0.001        # another configuration of the grid
```

One configuration of the paper's grid (default the flagship, `d_cultiv = 3,
d_escape = 15, p = 1e-3`) with the paper's settings for it: the circuit, the
detector scores (2M shots), the mask and contracted DEM, the complete and the
partial decoder characterized on micro-blossom (1000 shots each, the paper's
clock), the board tree and its control-latency profile, the gap table (the
paper's size, 100M post-selected shots for the flagship), the operating point
t_h* and the LER-matched baseline selected from the table exactly as the
`thresholds` stage does, and the estimator runs at the selected thresholds
(200k accepted shots each; `--epochs` changes it). Nothing stored is reused.
The run ends with a table of each quantity next to the paper's value and
writes `<output dir>/representative/<circuit>/summary.json`. The decoder
characterization needs the micro-blossom container and is the longest part
after the gap table (about 20 minutes for the flagship with 8 workers).

Two switches:

- `--stored-decoder` copies the paper's mask and uses its stored decoder
  characterization; everything else is recomputed. For a machine without the
  container, and for the exact comparison below.
- `--seed` (default 1) seeds the gap table, the attempt trace and the decoder
  measurement. Sampling is deterministic, so `--seed 0` draws exactly the
  paper's shots: with `--stored-decoder` every printed value then matches the
  paper's, which is how the stored results can be checked. Any other seed is
  an independent sample. The detector scores have no seed, so a rebuilt mask
  differs from the paper's at its boundary by a few tens of detectors; the
  run prints the difference.

What to expect from the default run (fresh mask, fresh samples, measured
decoders): t_h* within a step or two of the paper's, preparation times within
about 1%, and the iso-LER reduction within about one point. Re-measuring the
flagship's decoders with the shipped container gives per-shot latencies that
agree with the stored characterization on most shots and means 1.5%
(complete) and about 3% (partial, on the paper's mask) below it; the stored
files date from August 2026 in an earlier instance of the same image. The
preparation times move by under 1%. `--table-shots` trades table precision
for time: the LERs, t_h* and q depend on it, the preparation times do not.

### 4. Rerun the campaigns

```bash
python experiments/reproduce.py full --dry-run      # print every command
python experiments/reproduce.py full                # days; resumable
python experiments/reproduce.py full --stage masks  # one stage
```

Stages, in order: `circuits`, `essentials`, `masks`, `control`,
`estimation`, `gap_tables`, `thresholds`, `ablation`, `figures`. Every
stage skips work whose output exists. Requirements: about 70 GB under the
output directory, many cores (the paper used 32 workers), and the
micro-blossom toolchain container for the `masks` stage and the
masked-syndrome part of `ablation`. Without the container those commands
are skipped and later stages use the stored decoder characterizations.
Parallel characterization (`--workers N`) keeps one micro-blossom checkout
per worker next to the main one, each several GB once built; the paper's
32-worker pool took about 190 GB.

What each stage reuses, and how to make it recompute:

| Stage | Reused when present | Recomputed by |
|---|---|---|
| `circuits` | the circuit folder under `experiments/data/circuits/` (tracked) | deleting the folder |
| `essentials` | the score file in the circuit folder (tracked) | deleting it |
| `masks` | per circuit: the K_Q sweep under `<output dir>/mask_campaign/`, the chosen mask folder (tracked), its micro-blossom characterization in `result/mb_characterization/` (tracked) | deleting the item; the characterization needs the container |
| `control` | the board tree and latency profile under `control_system/` in the circuit folder (tracked) | deleting them |
| `estimation` | a result in `result/runtime_estimation/` whose recorded inputs (mask, DEM, characterizations, control profile, epochs) match the current files | changing an input, or deleting the file |
| `gap_tables` | the table under `<output dir>/gap_tables/`, extended chunk by chunk to the requested shots | deleting it |
| `thresholds` | nothing: t_h* and the LER-matched baselines are rederived from the tables; the estimator runs they need are reused as in `estimation` | always |
| `ablation` | each result file under `result/mask_ablation/`, `result/gap_sensitivity/`, `result/mb_characterization/` | deleting it |

No stage substitutes a stored result for a mismatching one: an estimator
result whose recorded inputs differ from the current files is rerun, and a
gap table sampled with another mask stops the run with a message instead of
being extended.

Two things to know before running it on a checkout that already holds the
paper's results:

- The stored results are the subset the paper needed. A full run computes
  the missing sweep points and rewrites the summary files; the `thresholds`
  stage then re-derives the operating points from the gap tables.
- Estimator result files record the worker count, because the trace is
  partitioned across workers. A result produced with another worker count
  is statistically equivalent and is reused when present.

The FPGA synthesis is a separate flow that needs Vivado; see
[`../hardware/synth/`](../hardware/synth/README.md). Its stored summary is
what the FPGA table reads.

`full` estimates with one decoder clock per escape distance, as the paper does.
Re-estimating with each decoder at its own post-route clock is a separate,
optional flow that needs Vivado; see the synthesis section of
[`generate/README.md`](generate/README.md).

## Running your own experiment

The scripts under `generate/` are independent programs with their own
options (`--help`). The chain for one circuit:

```bash
F=experiments/data/circuits/<name>
python experiments/generate/gen_circuit_folders.py --d1 3 --d2 13 --p 0.001
python algorithms/gen_essentials.py --circuit $F/<name>.stim --out $F --type logical_ambiguity --shots 2000000
python algorithms/gen_partial_mask_dem.py --out $F --base-size 200 --q-type exp --closure --contract
python experiments/generate/run_eval_partial_mask.py $F --base-size 300 --closure --shots 200000   # try a mask in memory
python experiments/generate/run_mb_characterization.py $F --partial partial_<tag> --shots 1000 --frequency 62e6
python experiments/generate/run_runtime_estimation.py $F --partial partial_<tag> --mode pcp --tc 35 --tl 0 --th 45 \
    --epochs 1000000 --latency mb --trace
python experiments/generate/collect_gap_table.py $F --partial partial_<tag> --shots 20000000
```

The campaign scripts (`run_mask_campaign.py`, `run_estimation_campaign.py`,
`run_control_sensitivity.py`) take `--only` filters and parameter options,
so a sweep can be restricted or changed without editing them.

## Where data lives

| What | Where | In git |
|---|---|---|
| Circuit folders: circuit, DEMs, detector scores, masks, control trees | `data/circuits/` | yes |
| Distilled results: summaries, characterizations, accuracy tables, figures | `result/` | yes |
| Shot traces, gap tables, decoder runs, latency caches, quick workspaces | `<output dir>/` | no |

The output directory defaults to `out/` in the repository and is set by
`setup_local.sh` or the `MAGICFIRM_OUT` environment variable (see
[`lib/README.md`](lib/README.md)).
