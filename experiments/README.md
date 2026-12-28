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
└── result/          stored results the figures read, including the paper's copies of the figures
```

Each subfolder has its own README describing its scripts. The method itself
lives in [`../algorithms/`](../algorithms/README.md); the scripts here only
call it.

## Reproducing the paper

Four levels, from cheapest to most complete. All need the setup in the
[root README](../README.md). Every level writes under
`<output dir>/reproduce/<level>/` and never into `data/circuits/` or
`result/`, the paper's data.

### 1. Redraw the figures from stored results

```bash
python experiments/reproduce.py figures            # a few minutes, Python only
```

Writes every figure and table to `<output dir>/reproduce/figures/`; the
paper's copies are under `result/figures/`. The table below maps them to
the paper.

| Paper | Shows | Output files | Script |
|---|---|---|---|
| Fig. 2 | Gap-shift maps, preparation time vs t_c, consumption pipeline | `paper_gap_panels_*` | `figures/fig_gap_shift_and_threshold_sweep.py` |
| Table 1 | Control configurations and worst-case latencies | `control_latency_table.*` | `figures/table_control_latency.py` |
| Table 2 | Post-route FPGA resources per board role | `fpga_resources_table.*` | `figures/table_fpga_resources.py` |
| Table 3 | Mask-construction strategies at matched size | `mask_heuristics_table.*` | `figures/table_mask_strategies.py` |
| Fig. 4 | Mask slice before and after closure | `mask_slice_base.svg`, `mask_slice_closure.svg` | `figures/fig_mask_slices.py` |
| Fig. 6 | Gap agreement vs mask size | `mask_size.*` | `figures/fig_mask_size_sensitivity.py` |
| Fig. 7 | DEM-contraction ablation | `contraction_grid.*` | `figures/fig_dem_contraction_ablation.py` |
| Fig. 8 | Preparation time at matched LER vs d_escape and p | `paper_scaling_*` | `figures/fig_iso_ler_scaling.py` |
| Figs. 9, 10 | Preparation-time–LER frontiers (panel a) and their sensitivity (panel b) | `paper_frontiers_*` | `figures/fig_pareto_frontiers.py` |

Figures 1, 3 and 5 are drawings and are not generated.

`--only NAME ...` runs a subset; names are listed by `--help`.

### 2. Run the method end to end on one small circuit

```bash
python experiments/reproduce.py quick --workers 8   # a few minutes with 8 workers
```

Runs the whole method on the smallest circuit of the grid, `d_cultiv = 3,
d_escape = 11, p = 1e-3`. It generates the circuit folder, scores the
detectors, builds the mask with closure and the contracted DEM, runs the
estimator for complete-only and two-stage gating, samples a 1M-shot gap
table, and prints a summary with the preparation-time reduction. Decoder
latencies are taken from the stored micro-blossom characterization of this
circuit, so no container is needed. It writes:

```
reproduce/quick/
├── circuits/<circuit>/     circuit, gap circuit, DEMs, detector scores, partial_<tag>/ (mask, contracted DEM)
├── estimation/<circuit>/   the two estimator results (complete-only, two-stage)
├── gap_tables/<circuit>/   the 1M-shot gap table
├── traces/<circuit>/       the attempt trace the estimator replays
├── logs/                   one log per step
└── summary.json            the printed summary: latencies, prep times, LERs, reduction
```

### 3. Recompute one of the paper's configurations

```bash
python experiments/reproduce.py representative --workers 8                     # the flagship, about 1.5 hours
python experiments/reproduce.py representative --stored-decoder --seed 0       # the paper's configuration with its stored decoder, no container
python experiments/reproduce.py representative --d1 3 --d2 13 --p 0.001        # another configuration of the grid
```

Recomputes one configuration of the paper's grid from scratch with the
paper's settings. The default is the flagship, `d_cultiv = 3, d_escape = 15,
p = 1e-3`; `--d1 --d2 --p` select another one. The run does, in order:

1. generates the circuit and scores its detectors (2M shots);
2. builds the mask and the contracted DEM;
3. characterizes the complete and the partial decoder on micro-blossom
   (1000 shots each, at the paper's clock);
4. compiles the board tree and its control-latency profile;
5. samples the gap table at the paper's size (100M post-selected shots for
   the flagship);
6. selects the operating point t_h* and the LER-matched baseline from the
   table, exactly as the `thresholds` stage does;
7. runs the estimator at the selected thresholds (200k accepted shots each;
   `--epochs` changes this).

Nothing stored is reused. At the end it prints each quantity next to the
paper's value. Step 3 needs the micro-blossom container; after the gap table
it is the longest step (about 20 minutes for the flagship with 8 workers).
It writes:

```
reproduce/representative/<circuit>[_stored-decoder]/
├── circuits/<circuit>/     circuit, DEMs, detector scores, partial_<tag>/, control_system/ (board tree, latency profile)
├── mb_characterization/    the measured decoder latencies (not with --stored-decoder)
├── estimation/<circuit>/   the estimator results at t_h* and at the two bracketing complete thresholds
├── gap_tables/<circuit>/   the gap table
├── traces/<circuit>/       the attempt trace
├── logs/                   one log per step
└── summary.json            every printed quantity with the paper's value beside it
```

Two switches:

- `--stored-decoder` skips steps 2 and 3: the run copies the paper's mask,
  uses its stored decoder characterization, and recomputes everything else.
  Use it on a machine without the container, or for the exact check below.
- `--seed` (default 1) seeds the gap table, the attempt trace and the decoder
  measurement. The sampling is deterministic, so `--seed 0` draws exactly the
  shots the paper used. Together with `--stored-decoder`, every quantity
  derived from the table (t_h*, the LERs, t_c,b and q) then matches the
  paper's exactly, and the preparation times agree to about 0.1% (they are
  estimated from 200k accepted shots, the paper's from 1M to 10M); this is the way
  to check the stored results. Any other seed draws an independent sample. The detector scores are not seeded,
  so a rebuilt mask differs from the paper's by a few tens of detectors at
  its boundary; the run prints how many.

What to expect from the default run (new mask, new samples, re-measured
decoders): t_h* within 2 dB of the paper's value, preparation times within
about 1% of the paper's, and the iso-LER reduction within about one
percentage point. Re-measured decoder latencies come out a few percent below
the stored characterization; this moves the preparation times by less than
1%. `--table-shots` trades precision for time: the LERs, t_h* and the
baseline mixture q depend on the table size, the preparation times do not.

### 4. Rerun the campaigns

```bash
python experiments/reproduce.py full --dry-run      # print every command
python experiments/reproduce.py full                # days; resumable
python experiments/reproduce.py full --stage masks  # one stage
```

| Stage | What it does | Writes under `reproduce/full/` |
|---|---|---|
| `circuits` | Generates the 60 circuit folders of the grid (`d_cultiv` 3 and 5, `d_escape` 11–21, five `p`): the cultivation circuit, the gap circuit, their DEMs and the post-selected detector list | `circuits/<circuit>/` |
| `essentials` | Scores every detector of each circuit by logical ambiguity, 2M shots | `circuits/<circuit>/*_logical_ambiguity_shots2000000.json` |
| `masks` | Per circuit: sweeps K_Q (100k shots per candidate), selects the mask by modelled saving, builds it with closure and the contracted DEM, characterizes the complete and the partial decoder on micro-blossom (1000 shots) | `circuits/<circuit>/partial_<tag>/`, `result/mask_campaign/`, `result/mb_characterization/` |
| `control` | Compiles the board tree (Q = 14, F = 29) and the control-latency profile of each circuit | `circuits/<circuit>/control_system/` |
| `estimation` | Runs the estimator over the grid: the complete-only t_c sweep and the two-stage (t_c, t_h) sweep at 1M epochs, then the operating points at 10M | `result/runtime_estimation/<circuit>/`, `result/runtime_estimation/summary_csq14f29.json` |
| `gap_tables` | Samples the per-shot gap tables: 20M post-selected shots per circuit, 100M for the `d_cultiv = 3` sweep configurations, 1B for `d_cultiv = 5` | `gap_tables/<circuit>/` |
| `thresholds` | Selects t_h* and the LER-matched baseline of each configuration from its table (Fig. 8), and sweeps the thresholds for the frontiers (Figs. 9, 10) | `result/runtime_estimation/summary_csq14f29*.{json,md}`, `result/runtime_estimation/<circuit>/threshold_sweep_*.json` |
| `ablation` | Gap-shift maps (Fig. 2a), mask-construction strategies (Table 3), the mask-size sweep (Fig. 6), the contraction ablation with PyMatching and micro-blossom (Fig. 7), control-parameter sensitivity | `result/gap_sensitivity/`, `result/mask_ablation/`, `result/mb_characterization/`, `result/runtime_estimation/control_sensitivity.*` |
| `figures` | Every figure and table of section 1 | `result/figures/` |

The workspace mirrors the layout of `experiments/`:

```
reproduce/full/
├── circuits/<circuit>/     as data/circuits/: circuit, DEMs, detector scores, masks, control_system/
├── result/                 as result/: mask_campaign/, mb_characterization/, runtime_estimation/, gap_sensitivity/,
│                           mask_ablation/, figures/; synthesis/ and mb_synthesis/ are copied in
├── gap_tables/<circuit>/   the gap tables
├── traces/<circuit>/       the attempt traces
├── mb/                     micro-blossom working files and latency caches
└── logs/                   one log per stage
```

A stage skips
any output that is already in the workspace, so an interrupted run resumes
where it stopped; running a single `--stage` requires the outputs of the
earlier stages to be there. The run needs about 70 GB under the output
directory, many cores (the paper used 32 workers), and the micro-blossom
toolchain container for the `masks` stage and the masked-syndrome part of
`ablation`. Parallel characterization (`--workers N`) keeps one
micro-blossom checkout per worker next to the main one, each several GB once
built; the paper's 32-worker pool took about 190 GB.

Two kinds of stored result are copied into the workspace rather than
recomputed, and the run prints when it does so: the FPGA synthesis tables
(`result/synthesis/`, `result/mb_synthesis/`), which need Vivado, and, when
the container is missing, the decoder characterizations. Everything else is
rebuilt from the circuits up. A result is never reused when its inputs have
changed: an estimator result whose recorded inputs differ from the current
files is rerun, and a gap table sampled with a different mask stops the run
with a message instead of being extended. Estimator result files also record
the worker count, because the trace is split across workers; a result
produced with a different count is statistically equivalent and is reused.

The paper's `data/circuits/` and `result/` stay as they are, so the
workspace can be compared with them file by file.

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
| Shot traces, gap tables, decoder runs, latency caches | `<output dir>/` | no |
| Reproduction workspaces, one per level | `<output dir>/reproduce/` | no |

The output directory defaults to `out/` in the repository and is set by
`setup_local.sh` or the `MAGICFIRM_OUT` environment variable (see
[`lib/README.md`](lib/README.md)).
