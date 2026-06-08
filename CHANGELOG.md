# CHANGELOG — CMS ECAL Simulator

All notable changes to `ecal_simulator_complete.py` are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [2.1.1] — 2026-06-06

### Fixed — Critical Bugs

#### Fix 1 · `energy_resolution_pct` always null
- **Location:** `generate_event()` metadata assembly.
- **Root cause:** `export_json_dataset()` called `metadata.get("energy_resolution_pct")` but
  `generate_event()` never computed the field.
- **Fix:** Added `energy_resolution_pct = round(|E_true − E_measured| / E_true × 100, 3)`
  immediately after `apply_systematics` returns; stored under `metadata["energy_resolution_pct"]`.
- **Physics:** Standard CMS ECAL energy resolution definition (CMS TDR §4.4).

#### Fix 2 · Gaisser-Hillas profile flat near zero in UI
- **Location:** `gaisser_hillas_profile()` and `export_json()`.
- **Root cause:** The exported profile was normalised (sums to 1) but the frontend plotted it
  on a GeV axis without multiplying by E_measured — result appeared flat at ~1/45 ≈ 0.02.
- **Fix 1:** Added `assert abs(profile.sum() − 1.0) < 1e−6` as a hard post-condition.
- **Fix 2:** Added `get_pinn_constraint_profile(E_true)` returning `{depth_x0, energy_fraction_per_layer, t_max, alpha, beta}` tagged explicitly for the UI overlay.
- **Fix 3:** `export_json()` now includes both `pinn_physics_constraint` (full overlay data)
  and `physics_constraint` (λ-physics ablation block).
- **UI note:** Multiply `energy_fraction_per_layer[i]` × E_measured to obtain GeV-axis values
  matching the simulated deposit bars.
- **Reference:** Gaisser & Hillas (1977), Proc. 15th ICRC Plovdiv; CMS TDR eq. (4.3).

#### Fix 3 · Tooltip energy mismatch — ~64 % loss for 65 GeV electron
- **Location:** `apply_systematics()`.
- **Root cause:** Dead-material fraction drawn from `Normal(μ, σ=0.002)` then clipped to
  [0.015, 0.040], but the clip could still produce a combined `leakage + dead_loss + saturation`
  loss exceeding 15 % for moderate energies.
- **Fix:** Added proportional scaling: if `gross_loss > 0.15 × E_true`, all three loss
  components are scaled so the cap is satisfied. `E_measured` is additionally clamped to
  `[E_MIN, E_true × 1.05]` to prevent unphysical > 5 % gain from smearing.
- **Physics justification:** CMS ECAL TDR Table 4.4 reports combined systematics < 5 % in the
  barrel; a 15 % budget accommodates forward/extreme events while remaining physical.

#### Fix 4 · Turkish comments in `export_h5_dataset()`
- Replaced all Turkish inline comments with professional English equivalents.

#### Fix 5 · `validate_energy_range` / `validate_eta_range` missing `@staticmethod`
- **Location:** `ECALConfig` class.
- **Root cause:** Methods lacked `self` but were not decorated, causing a `TypeError` if
  called on an instance.
- **Fix:** Added `@staticmethod` to `validate_energy_range`, `validate_eta_range`, and
  `validate_split`. Both validators are now called from `ECALConfig.validate()`.

#### Fix 6 · Unused `etas_for_split` accumulator
- **Location:** `export_h5_dataset()`.
- **Fix:** Removed list creation and append; added TODO comment for future η-stratification.

---

### Changed — Code Quality

#### Fix 7 · Hardcoded `noise_threshold = 0.001`
- **Location:** `generate_event()`.
- **Fix:** Replaced with `self.cfg.NOISE_THRESHOLD_GEV` (single source of truth).
  Variable hoisted before the layer loop to avoid repeated assignment.

---

### Added — New Features

#### Fix 8 · Ablation study support (λ_physics sweep)
- **Location:** `export_json()`, `export_h5_dataset()`.
- `export_json()` now includes a `"physics_constraint"` block:
  ```json
  {
    "lambda_physics": 1.0,
    "profile": [...],
    "t_max_theory": 8.244
  }
  ```
- `export_h5_dataset()` stores `physics_constraint_profiles` (shape `[N, GRID_Z]`)
  and `t_max_theory` (shape `[N]`) datasets, plus `lambda_physics_placeholder` root attr.
- **Physics:** The Gaisser-Hillas profile is the ground-truth longitudinal shape the PINN
  physics loss should enforce. `λ_physics` scales the relative weight of this constraint
  vs. the data loss during training.

#### Fix 9 · Low-data regime export
- **Location:** New method `generate_low_data_subsets()`.
- Generates HDF5 subsets at multiple sizes (default: `[50, 100, 500, 1000, 5000]`).
- **Determinism guarantee:** The RNG is re-seeded from `self.seed` before each subset,
  so the first *N* events of any larger run are byte-identical to the *N*-event run.
  Enables fair ablation across dataset sizes without distributional shift.

#### Fix 10 · Uncertainty / error bar support
- **Location:** `apply_systematics()` return dict.
- Added four fields for frontend error-bar display:
  - `total_sigma_gev` — CMS resolution σ = √(σ²_stoch + σ²_const + σ²_noise)
  - `sigma_stochastic_gev` — stochastic component S/√E
  - `sigma_constant_gev` — constant term C·E
  - `sigma_noise_gev` — electronics noise N
- Frontend usage: draw error bar as `E_measured ± total_sigma`.

---

### Performance

#### Fix 11 · Large-dataset safeguards
- **Location:** `export_h5_dataset()`.
- Added `n_events > 10 000` logger warning: "Consider using CSV for inspection; use HDF5
  only for model training."
- Added `max_events_web: int = 300` parameter; logs an advisory when `n_events` exceeds it.
- CLI bulk generation up to 50 000 events is supported unchanged.

---

### Data Integrity

#### Fix 12 · Prevent PINN training data leakage
- **Location:** `export_h5_dataset()` HDF5 layout.
- Restructured datasets into explicit groups:
  - `/inputs/shower_grids` — spatial energy-deposition tensors (only legal PINN input).
  - `/labels/energies_true` — ground-truth energies (PINN target only, never input).
  - Root-level `energies_measured` retained for diagnostics/reference.
- Group `attrs['description']` strings explicitly prohibit using `energies_measured` as a
  training feature.
- **Physics principle:** The PINN must learn to reconstruct E_true from the 3D shower
  topology alone, exactly as the real CMS offline reconstruction does.

---

## [2.1.0] — 2026-05-01

- Initial CERN-LHCC-97-033 compliant production release.
- Gaisser-Hillas longitudinal profile, Heitler-Ulam cascade, CMS Run-2 systematics.
- HDF5 / CSV / JSON export with stratified train/test splits.
- argparse CLI: `--n-events`, `--output`, `--test-size`, `--visualizer-subset`, `--save-dir`, `--seed`.
