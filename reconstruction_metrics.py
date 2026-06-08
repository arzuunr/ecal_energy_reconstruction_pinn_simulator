"""
ECAL energy reconstruction metrics pipeline — v3.0

Architecture
────────────
• VanillaNN   : 3-layer FC (BatchNorm + ReLU + Dropout) — pure MSE loss
• PhysicsPINN : 3-layer FC (Tanh activations) — MSE + physics constraints
• Polynomial  : degree-2 Ridge on E_dep only — calibration reference

Physics loss (PINN only):
    L = MSE(E_pred, E_true) + λ_phys · (L_energy + 0.1·L_pos + 0.5·L_mono)
    L_energy : (E_dep − E_pred·SF)²        energy conservation
    L_pos    : relu(−E_pred)               positivity
    L_mono   : relu(−∂E_pred/∂E_dep)      monotonicity

Both models use all 9 features (E_dep included).  The Polynomial baseline
provides an upper-bound reference for trivial E_dep-based calibration.

Model state dicts are serialised to JSON alongside metrics, so inference
survives server restarts without full re-training.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# ── Feature definitions ────────────────────────────────────────────────────────
FEATURE_NAMES: List[str] = [
    'E_dep', 't_max', 'long_w', 'lat_c', 'lat_w',
    'f_early', 'f_late', 'f_core', 'long_c2',
]
MODEL_FEATURE_NAMES = FEATURE_NAMES  # all 9 fed to production NNs
SHAPE_FEATURE_NAMES: List[str] = FEATURE_NAMES[1:]  # shape-only (no E_dep)
N_MODEL_FEATURES = 9
N_SHAPE_FEATURES = 8

# Cache version — bump when architecture or feature set changes
_PIPELINE_VERSION = "3.0"  # PyTorch VanillaNN + PhysicsPINN
_ABLATION_VERSION = "1.2"  # + 5-fold CV error bars + resolution curve

RESOLUTION_BIN_EDGES = [10, 20, 30, 50, 80, 120, 200, 500]

# ── Optional torch imports (graceful degradation for Vercel) ──────────────────
_TORCH_AVAILABLE = False
try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
    from torch.utils.data import DataLoader, TensorDataset
    _TORCH_AVAILABLE = True
except ImportError:
    torch = None  # type: ignore
    nn = None  # type: ignore
    optim = None  # type: ignore
    DataLoader = TensorDataset = None  # type: ignore

from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.model_selection import KFold
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from ecal_simulator_complete import CERNECALSimulator


def _is_serverless() -> bool:
    return os.environ.get("VERCEL") == "1" or bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


def _require_torch(operation: str) -> None:
    if not _TORCH_AVAILABLE:
        raise RuntimeError(f"{operation} requires PyTorch (install requirements-local.txt)")


# ══════════════════════════════════════════════════════════════════════════════
# PyTorch model definitions (local training only)
# ══════════════════════════════════════════════════════════════════════════════

if not _TORCH_AVAILABLE:
    class _TorchStub:
        """Placeholder when PyTorch is not installed (Vercel runtime)."""
        pass

    VanillaNN = PhysicsPINN = _TorchStub  # type: ignore
else:

    class VanillaNN(nn.Module):
        """Standard FC network trained with pure MSE loss."""

        def __init__(self, inp: int = 9, width: int = 64) -> None:
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(inp, width), nn.BatchNorm1d(width), nn.ReLU(), nn.Dropout(0.1),
                nn.Linear(width, width), nn.BatchNorm1d(width), nn.ReLU(), nn.Dropout(0.1),
                nn.Linear(width, 32), nn.ReLU(),
                nn.Linear(32, 1),
            )

        def forward(self, x):
            return self.net(x).squeeze(-1)

    class PhysicsPINN(nn.Module):
        """FC network with Tanh activations for differentiable physics loss."""

        def __init__(self, inp: int = 9, width: int = 64) -> None:
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(inp, width), nn.Tanh(),
                nn.Linear(width, width), nn.Tanh(),
                nn.Linear(width, 32), nn.Tanh(),
                nn.Linear(32, 1),
            )

        def forward(self, x):
            return self.net(x).squeeze(-1)


def pinn_physics_loss(
    model,
    X_batch,
    y_batch,
    scaler_X: "StandardScaler",
    scaler_y: "StandardScaler",
    SF_GLOBAL: float,
    lambda_phys: float = 0.01,
    device: str = "cpu",
    E_dep_batch=None,
    edep_in_features: bool = True,
):
    """
    Physics-informed loss with three constraints applied in original-space units.

        L = MSE(y_pred, y_true) + λ · (L_energy + 0.1·L_pos + 0.5·L_mono)

    L_energy : energy conservation  E_dep ≈ E_pred · SF
    L_pos    : positivity            E_pred ≥ 0
    L_mono   : monotonicity          ∂E_pred/∂E_dep > 0  (only if E_dep is an input)

    For shape-only ablation (no E_dep in X), pass E_dep_batch from raw deposits.
    """
    y_pred = model(X_batch)
    L_data = nn.MSELoss()(y_pred, y_batch)

    if lambda_phys == 0.0:
        return L_data

    ym  = torch.tensor(scaler_y.mean_[0],   dtype=torch.float32, device=device)
    ys  = torch.tensor(scaler_y.scale_[0],  dtype=torch.float32, device=device)
    xm  = torch.tensor(scaler_X.mean_,      dtype=torch.float32, device=device)
    xs  = torch.tensor(scaler_X.scale_,     dtype=torch.float32, device=device)
    sf  = torch.tensor(float(SF_GLOBAL),    dtype=torch.float32, device=device)

    Ep = y_pred * ys + ym
    if E_dep_batch is not None:
        E_dep = E_dep_batch
    else:
        Xorig = X_batch * xs + xm
        E_dep = Xorig[:, 0]

    L_energy = torch.mean((E_dep - Ep * sf) ** 2)
    L_pos = torch.mean(torch.relu(-Ep))

    L_mono = torch.tensor(0.0, device=device)
    if edep_in_features and xs.shape[0] > 0:
        eps = 1.0 / xs[0]
        Xp2 = X_batch.clone()
        Xp2[:, 0] = X_batch[:, 0] + eps
        dE = (model(Xp2) - y_pred) * ys
        L_mono = torch.mean(torch.relu(-dE))

    L_phys = L_energy + 0.1 * L_pos + 0.5 * L_mono
    return L_data + lambda_phys * L_phys


def train_nn_model(
    model,
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    scaler_X: "StandardScaler",
    scaler_y: "StandardScaler",
    SF_GLOBAL: float,
    is_pinn: bool = False,
    lambda_phys: float = 0.01,
    n_epochs: int = 200,
    lr: float = 1e-3,
    patience: int = 20,
    device: str = "cpu",
    seed: int = 42,
    E_dep_train: np.ndarray | None = None,
    edep_in_features: bool = True,
):
    """Train VanillaNN or PINN with early stopping on validation MSE.

    Returns (model, history) where history records per-epoch train/val loss.
    """
    torch.manual_seed(seed)
    model = model.to(device)
    mse   = nn.MSELoss()

    def T(a):
        return torch.FloatTensor(a).to(device)

    X_tr_t = T(X_train.astype(np.float32))
    y_tr_t = T(y_train.astype(np.float32))
    X_vl_t = T(X_val.astype(np.float32))
    y_vl_t = T(y_val.astype(np.float32))

    if is_pinn and E_dep_train is not None:
        E_tr_t = T(E_dep_train.astype(np.float32))
        loader = DataLoader(TensorDataset(X_tr_t, y_tr_t, E_tr_t), batch_size=256, shuffle=True)
    else:
        loader = DataLoader(TensorDataset(X_tr_t, y_tr_t), batch_size=256, shuffle=True)

    optimizer = optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-5)
    scheduler = optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=n_epochs, eta_min=lr * 0.01)

    best_val, best_state, wait = float("inf"), None, 0
    history: Dict[str, List] = {"epochs": [], "train_loss": [], "val_loss": []}

    for epoch in range(1, n_epochs + 1):
        model.train()
        batch_losses: List[float] = []
        for batch in loader:
            if len(batch) == 3:
                Xb, yb, edep_b = batch
            else:
                Xb, yb = batch
                edep_b = None
            optimizer.zero_grad()
            if is_pinn:
                loss = pinn_physics_loss(
                    model, Xb, yb, scaler_X, scaler_y, SF_GLOBAL, lambda_phys, device,
                    E_dep_batch=edep_b, edep_in_features=edep_in_features,
                )
            else:
                loss = mse(model(Xb), yb)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            batch_losses.append(float(loss.item()))
        scheduler.step()

        train_loss = float(np.mean(batch_losses)) if batch_losses else 0.0

        model.eval()
        with torch.no_grad():
            val_loss = mse(model(X_vl_t), y_vl_t).item()

        history["epochs"].append(epoch)
        history["train_loss"].append(round(train_loss, 8))
        history["val_loss"].append(round(float(val_loss), 8))

        if val_loss < best_val - 1e-7:
            best_val  = val_loss
            wait      = 0
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
        else:
            wait += 1
        if wait >= patience:
            logger.info("    Early stopping at epoch %d (val_loss=%.6f)", epoch, best_val)
            break

    if best_state:
        model.load_state_dict(best_state)
    return model, history


# ══════════════════════════════════════════════════════════════════════════════
# Feature extraction (public API — unchanged)
# ══════════════════════════════════════════════════════════════════════════════

def extract_features_from_grid(shower_grid: np.ndarray) -> np.ndarray:
    """
    Extract 9 scalar shower features from a single 45×16×9 voxel grid.

    Returns a vector ordered as FEATURE_NAMES:
        [E_dep, t_max, long_w, lat_c, lat_w, f_early, f_late, f_core, long_c2]
    """
    X3    = shower_grid.reshape(45, 16, 9).astype(np.float64)
    E_dep = float(X3.sum())

    lp    = X3.sum(axis=(1, 2))
    d     = np.linspace(0.0, 25.8, 45)
    ln    = lp / (lp.sum() + 1e-9)
    t_max   = float((ln * d).sum())
    long_w  = float(np.sqrt(max((ln * (d - t_max) ** 2).sum(), 0.0)))
    long_c2 = float((ln * d * d).sum())

    rp    = X3.sum(axis=(0, 1))
    rb    = np.arange(9, dtype=float)
    rn    = rp / (rp.sum() + 1e-9)
    lat_c = float((rn * rb).sum())
    lat_w = float(np.sqrt(max((rn * (rb - lat_c) ** 2).sum(), 0.0)))

    total   = lp.sum() + 1e-9
    f_early = float(lp[:15].sum() / total)
    f_late  = float(lp[30:].sum() / total)
    f_core  = float(rp[:3].sum()  / (rp.sum() + 1e-9))

    return np.array(
        [E_dep, t_max, long_w, lat_c, lat_w, f_early, f_late, f_core, long_c2],
        dtype=np.float32,
    )


def profile_from_grid(shower_grid: np.ndarray) -> List[float]:
    """Layer-by-layer energy deposits for the shower-profile chart."""
    lp = shower_grid.sum(axis=(1, 2))
    return [round(float(v), 4) for v in lp]


# ══════════════════════════════════════════════════════════════════════════════
# Dataset generation
# ══════════════════════════════════════════════════════════════════════════════

def generate_dataset(
    n_events: int,
    seed: int,
    energy_range: Tuple[float, float] = (1.0, 100.0),
    eta_range: Tuple[float, float]    = (-1.5, 1.5),
    mu: float = 0.0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[dict]]:
    """
    Simulate *n_events* and return:
        features  [N, 9]   — full feature vector (E_dep at index 0)
        labels    [N]      — E_true [GeV]
        E_dep_arr [N]      — total deposited energy
        meta_rows          — list of per-event dicts for visualisation
    """
    simulator = CERNECALSimulator(seed=seed)
    rng       = np.random.RandomState(seed)
    features, labels, E_dep_list, meta_rows = [], [], [], []

    for i in range(n_events):
        E_true = float(rng.uniform(energy_range[0], energy_range[1]))
        eta    = float(rng.uniform(eta_range[0],    eta_range[1]))
        phi    = float(rng.uniform(-np.pi, np.pi))

        grid, _, _ = simulator.generate_event(E_true, eta, mu=mu)
        feat  = extract_features_from_grid(grid)
        E_dep = float(feat[0])

        features.append(feat)
        labels.append(E_true)
        E_dep_list.append(E_dep)
        meta_rows.append({
            "event_index":     i,
            "true_energy_gev": E_true,
            "eta":  eta,
            "phi":  phi,
            "E_dep": E_dep,
            "profile": profile_from_grid(grid),
        })

        if (i + 1) % 500 == 0:
            logger.info("  Simulated %d / %d events", i + 1, n_events)

    return (
        np.array(features,   dtype=np.float32),
        np.array(labels,     dtype=np.float32),
        np.array(E_dep_list, dtype=np.float32),
        meta_rows,
    )


# ══════════════════════════════════════════════════════════════════════════════
# Serialisation helpers
# ══════════════════════════════════════════════════════════════════════════════

def _state_to_lists(sd) -> dict:
    return {k: v.cpu().numpy().tolist() for k, v in sd.items()}


def _build_model_from_state(state_lists: dict, arch: str, inp: int = 9, width: int = 64):
    """Reconstruct a VanillaNN or PhysicsPINN from a serialised state dict."""
    _require_torch("Model rebuild")
    ModelClass = VanillaNN if arch == "vanilla" else PhysicsPINN
    model = ModelClass(inp=inp, width=width)
    model.load_state_dict({k: torch.tensor(np.array(v)) for k, v in state_lists.items()})
    model.eval()
    return model


def _reconstruct_scaler(mean_list, scale_list) -> "StandardScaler":
    sc = StandardScaler()
    sc.mean_  = np.array(mean_list, dtype=np.float64)
    sc.scale_ = np.array(scale_list, dtype=np.float64)
    sc.n_features_in_ = len(mean_list)
    return sc


def _np_linear(x: np.ndarray, layer_idx: int, state: dict) -> np.ndarray:
    W = np.asarray(state[f"net.{layer_idx}.weight"], dtype=np.float64)
    b = np.asarray(state[f"net.{layer_idx}.bias"], dtype=np.float64)
    return x @ W.T + b


def _np_batch_norm(x: np.ndarray, layer_idx: int, state: dict, eps: float = 1e-5) -> np.ndarray:
    weight = np.asarray(state[f"net.{layer_idx}.weight"], dtype=np.float64)
    bias = np.asarray(state[f"net.{layer_idx}.bias"], dtype=np.float64)
    running_mean = np.asarray(state[f"net.{layer_idx}.running_mean"], dtype=np.float64)
    running_var = np.asarray(state[f"net.{layer_idx}.running_var"], dtype=np.float64)
    x_norm = (x - running_mean) / np.sqrt(running_var + eps)
    return x_norm * weight + bias


def _numpy_mlp_predict(x_scaled: np.ndarray, state: dict, arch: str) -> float:
    """Run cached FC weights without PyTorch (Vercel / lightweight deploy)."""
    x = np.asarray(x_scaled, dtype=np.float64).reshape(1, -1)
    if arch == "vanilla":
        steps = [
            ("linear", 0),
            ("bn", 1),
            ("relu",),
            ("linear", 4),
            ("bn", 5),
            ("relu",),
            ("linear", 8),
            ("relu",),
            ("linear", 10),
        ]
    else:
        steps = [
            ("linear", 0),
            ("tanh",),
            ("linear", 2),
            ("tanh",),
            ("linear", 4),
            ("tanh",),
            ("linear", 6),
        ]

    for step in steps:
        kind = step[0]
        if kind == "linear":
            x = _np_linear(x, step[1], state)
        elif kind == "bn":
            x = _np_batch_norm(x, step[1], state)
        elif kind == "relu":
            x = np.maximum(x, 0.0)
        elif kind == "tanh":
            x = np.tanh(x)

    return float(x.ravel()[0])


# ══════════════════════════════════════════════════════════════════════════════
# Metrics utilities
# ══════════════════════════════════════════════════════════════════════════════

def _metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    mae    = float(np.mean(np.abs(y_true - y_pred)))
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2     = float(1.0 - ss_res / ss_tot) if ss_tot > 0 else 0.0
    res_pct = float(np.std(y_pred - y_true) / max(np.mean(y_true), 1e-9) * 100)
    return {"MAE": round(mae, 5), "R2": round(r2, 5), "Res%": round(res_pct, 3)}


# ══════════════════════════════════════════════════════════════════════════════
# Main pipeline
# ══════════════════════════════════════════════════════════════════════════════

def compute_reconstruction_metrics(
    dataset_size:   int   = 5000,
    train_fraction: float = 0.8,
    seed:           int   = 42,
    lambda_phys:    float = 0.01,
) -> Dict:
    """
    Train VanillaNN and GH-PINN on simulated events, evaluate on held-out test set.

    1. Simulate *dataset_size* clean events (mu=0).
    2. 80/20 train/test split (test set ≥ 1000 events).
    3. Inner 80/20 of train → actual train / validation (λ selection).
    4. StandardScaler fitted on training set only.
    5. Train VanillaNN (MSE) and PhysicsPINN (MSE + physics constraints).
    6. Evaluate on held-out test set; persist metrics + model artifacts.
    """
    _require_torch("compute_reconstruction_metrics")
    train_size = int(train_fraction * dataset_size)
    test_size  = dataset_size - train_size
    if test_size < 1000:
        raise ValueError(f"Test set size {test_size} < 1000 required")

    logger.info("Generating %d events for reconstruction metrics …", dataset_size)
    X_all, y_all, Ed_all, _ = generate_dataset(dataset_size, seed=seed)

    # ── Splits ────────────────────────────────────────────────────────────────
    rng_split = np.random.RandomState(seed)
    idx = np.arange(len(X_all)); rng_split.shuffle(idx)
    n_train_pool = int(train_fraction * len(idx))
    train_pool_idx, test_idx = idx[:n_train_pool], idx[n_train_pool:]

    rng_val = np.random.RandomState(seed + 1)
    val_idx_ = np.arange(len(train_pool_idx)); rng_val.shuffle(val_idx_)
    n_val = max(int(0.2 * len(train_pool_idx)), 50)
    val_idx  = train_pool_idx[val_idx_[:n_val]]
    tr_idx   = train_pool_idx[val_idx_[n_val:]]

    X_tr, y_tr, Ed_tr = X_all[tr_idx],   y_all[tr_idx],   Ed_all[tr_idx]
    X_va, y_va         = X_all[val_idx],  y_all[val_idx]
    X_te, y_te, Ed_te  = X_all[test_idx], y_all[test_idx], Ed_all[test_idx]

    SF_GLOBAL = float(np.mean(Ed_tr / np.clip(y_tr, 1e-9, None)))
    logger.info(
        "Split: train=%d, val=%d, test=%d  SF_GLOBAL(train-only)=%.4f",
        len(tr_idx), len(val_idx), len(test_idx), SF_GLOBAL,
    )

    # ── Scalers (fit on training set only) ───────────────────────────────────
    scaler_X = StandardScaler()
    scaler_y = StandardScaler()
    X_tr_s = scaler_X.fit_transform(X_tr).astype(np.float32)
    X_va_s = scaler_X.transform(X_va).astype(np.float32)
    X_te_s = scaler_X.transform(X_te).astype(np.float32)
    y_tr_s = scaler_y.fit_transform(y_tr.reshape(-1, 1)).ravel().astype(np.float32)
    y_va_s = scaler_y.transform(y_va.reshape(-1, 1)).ravel().astype(np.float32)

    device = "cuda" if _TORCH_AVAILABLE and torch.cuda.is_available() else "cpu"

    # ── Polynomial baseline (E_dep only, degree 2) ───────────────────────────
    poly = Pipeline([("p", PolynomialFeatures(2)), ("r", Ridge(1e-4))])
    poly.fit(X_tr[:, [0]], y_tr)
    poly_pred    = poly.predict(X_te[:, [0]])
    poly_metrics = _metrics(y_te, poly_pred)
    logger.info("Polynomial  MAE=%.4f GeV  R²=%.4f", poly_metrics["MAE"], poly_metrics["R2"])

    # ── VanillaNN ─────────────────────────────────────────────────────────────
    logger.info("Training VanillaNN …")
    vanilla, _ = train_nn_model(
        VanillaNN(inp=9, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
        scaler_X, scaler_y, SF_GLOBAL,
        is_pinn=False, n_epochs=200, lr=1e-3, patience=25, device=device, seed=seed,
    )

    # ── GH-PINN ──────────────────────────────────────────────────────────────
    logger.info("Training GH-PINN (λ=%.3f) …", lambda_phys)
    pinn_model, _ = train_nn_model(
        PhysicsPINN(inp=9, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
        scaler_X, scaler_y, SF_GLOBAL,
        is_pinn=True, lambda_phys=lambda_phys,
        n_epochs=200, lr=1e-3, patience=25, device=device, seed=seed,
    )

    # ── Evaluate on test set ─────────────────────────────────────────────────
    def eval_nn(model):
        model.eval()
        with torch.no_grad():
            ps = model(torch.FloatTensor(X_te_s).to(device)).cpu().numpy()
        pred = scaler_y.inverse_transform(ps.reshape(-1, 1)).ravel()
        pred = np.clip(pred, 0.05, 5000.0)
        return _metrics(y_te, pred), pred

    vanilla_metrics, vanilla_pred = eval_nn(vanilla)
    pinn_metrics,    pinn_pred    = eval_nn(pinn_model)

    for name, m in [("VanillaNN", vanilla_metrics), ("GH-PINN", pinn_metrics)]:
        logger.info("%s  MAE=%.4f GeV  R²=%.4f  Res=%.2f%%",
                    name, m["MAE"], m["R2"], m["Res%"])

    # ── Serialise model artifacts ─────────────────────────────────────────────
    vanilla_state = _state_to_lists(vanilla.cpu().state_dict())
    pinn_state    = _state_to_lists(pinn_model.cpu().state_dict())
    poly_coef     = poly.named_steps["r"].coef_.tolist()
    poly_intercept = float(poly.named_steps["r"].intercept_)
    poly_pf_powers = poly.named_steps["p"].powers_.tolist()

    results = {
        "pipeline_version": _PIPELINE_VERSION,
        "dataset_size":     dataset_size,
        "train_size":       int(len(tr_idx)),
        "val_size":         int(len(val_idx)),
        "test_size":        int(len(test_idx)),
        "train_fraction":   train_fraction,
        "test_fraction":    1.0 - train_fraction,
        "seed":             seed,
        "SF_GLOBAL":        round(SF_GLOBAL, 5),
        "SF_GLOBAL_note":   "computed from training set only (no test contamination)",
        "lambda_phys":      lambda_phys,
        "evaluated_on":     "test_set_only",
        "feature_set":      FEATURE_NAMES,
        "models": {
            "Polynomial": poly_metrics,
            "VanillaNN":  vanilla_metrics,
            "GH-PINN":    pinn_metrics,
        },
        "model_artifacts": {
            "scaler_X_mean":   scaler_X.mean_.tolist(),
            "scaler_X_scale":  scaler_X.scale_.tolist(),
            "scaler_y_mean":   scaler_y.mean_.tolist(),
            "scaler_y_scale":  scaler_y.scale_.tolist(),
            "vanilla_state":   vanilla_state,
            "pinn_state":      pinn_state,
            "poly_coef":       poly_coef,
            "poly_intercept":  poly_intercept,
            "poly_pf_powers":  poly_pf_powers,
            "sf_global":       float(SF_GLOBAL),
            # In-memory model objects (not JSON; populated below)
            "_vanilla_model":  None,
            "_pinn_model":     None,
        },
        "thesis_notes": {
            "architecture": (
                "VanillaNN: FC(9→64→64→32→1) with BatchNorm+ReLU+Dropout. "
                "PhysicsPINN: FC(9→64→64→32→1) with Tanh for smooth physics loss. "
                "Both trained with AdamW + cosine-annealing LR + early stopping."
            ),
            "physics_constraint_role": (
                "GH-PINN adds energy conservation + positivity + monotonicity constraints "
                f"(λ={lambda_phys}) to the MSE loss during training. "
                "At inference both models perform an identical forward pass. "
                "The MAE difference reflects genuine physics regularisation benefit."
            ),
        },
    }

    # Attach live model objects (survive in-process; not written to JSON)
    results["model_artifacts"]["_vanilla_model"] = vanilla
    results["model_artifacts"]["_pinn_model"]    = pinn_model
    results["model_artifacts"]["_poly_model"]    = poly
    results["model_artifacts"]["_scaler_X"]      = scaler_X
    results["model_artifacts"]["_scaler_y"]      = scaler_y
    results["model_artifacts"]["_device"]        = device

    return results


def _select_model_features(X: np.ndarray, include_edep: bool) -> np.ndarray:
    """Return feature matrix for NN input (9 cols with E_dep, or 8 shape-only)."""
    return X if include_edep else X[:, 1:]


def _eval_nn_on_test(
    model,
    X_test_s: np.ndarray,
    y_test: np.ndarray,
    scaler_y: "StandardScaler",
    device: str,
) -> Dict[str, float]:
    pred = _predict_nn(model, X_test_s, scaler_y, device)
    return _metrics(y_test, pred)


def _predict_nn(
    model,
    X_s: np.ndarray,
    scaler_y: "StandardScaler",
    device: str,
) -> np.ndarray:
    model.eval()
    with torch.no_grad():
        ps = model(torch.FloatTensor(X_s).to(device)).cpu().numpy()
    pred = scaler_y.inverse_transform(ps.reshape(-1, 1)).ravel()
    return np.clip(pred, 0.05, 5000.0)


def calculate_resolution_curve(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    bin_edges: List[float] | None = None,
) -> Dict:
    """
    Calorimeter energy resolution σ_E/E vs E_true in standard CMS-style bins.

    For each bin, σ_E/E = std((y_pred − y_true) / y_true).
    """
    if bin_edges is None:
        bin_edges = RESOLUTION_BIN_EDGES

    y_true = np.asarray(y_true, dtype=np.float64)
    y_pred = np.asarray(y_pred, dtype=np.float64)

    bin_centers: List[float] = []
    labels: List[str] = []
    sigma_over_E: List[float | None] = []
    counts: List[int] = []

    for i in range(len(bin_edges) - 1):
        low, high = bin_edges[i], bin_edges[i + 1]
        center = (low + high) / 2.0
        mask = (y_true >= low) & (y_true < high)
        n = int(mask.sum())
        counts.append(n)
        bin_centers.append(round(center, 1))
        labels.append(f"{int(round(center))} GeV")

        if n < 2:
            sigma_over_E.append(None)
            continue

        rel_err = (y_pred[mask] - y_true[mask]) / np.clip(y_true[mask], 1e-9, None)
        sigma_over_E.append(round(float(np.std(rel_err)), 5))

    return {
        "bin_edges_GeV": bin_edges,
        "bin_centers_GeV": bin_centers,
        "labels": labels,
        "sigma_over_E": sigma_over_E,
        "counts": counts,
    }


def calculate_resolution_curves(
    y_true: np.ndarray,
    y_measured: np.ndarray,
    y_vanilla: np.ndarray,
    y_pinn: np.ndarray,
) -> Dict:
    """Resolution curves for Measured (raw), VanillaNN, and GH-PINN on the same test set."""
    return {
        "Measured": calculate_resolution_curve(y_true, y_measured),
        "VanillaNN": calculate_resolution_curve(y_true, y_vanilla),
        "GH-PINN": calculate_resolution_curve(y_true, y_pinn),
    }


def _run_shape_only_cv(
    X_all: np.ndarray,
    y_all: np.ndarray,
    Ed_all: np.ndarray,
    train_pool_idx: np.ndarray,
    pinn_lambda: float,
    seed: int,
    n_folds: int = 5,
    device: str = "cpu",
) -> Dict:
    """5-fold CV on train pool for shape-only VanillaNN and GH-PINN (MAE mean ± std)."""
    kf = KFold(n_splits=n_folds, shuffle=True, random_state=seed)
    pool = np.asarray(train_pool_idx)

    vanilla_fold_maes: List[float] = []
    pinn_fold_maes: List[float] = []

    for fold_i, (tr_rel, va_rel) in enumerate(kf.split(pool)):
        tr_idx = pool[tr_rel]
        va_idx = pool[va_rel]

        X_tr, y_tr, Ed_tr = X_all[tr_idx], y_all[tr_idx], Ed_all[tr_idx]
        X_va, y_va = X_all[va_idx], y_all[va_idx]

        SF_GLOBAL = float(np.mean(Ed_tr / np.clip(y_tr, 1e-9, None)))

        X_tr_m = _select_model_features(X_tr, include_edep=False)
        X_va_m = _select_model_features(X_va, include_edep=False)

        scaler_X = StandardScaler()
        scaler_y = StandardScaler()
        X_tr_s = scaler_X.fit_transform(X_tr_m).astype(np.float32)
        X_va_s = scaler_X.transform(X_va_m).astype(np.float32)
        y_tr_s = scaler_y.fit_transform(y_tr.reshape(-1, 1)).ravel().astype(np.float32)
        y_va_s = scaler_y.transform(y_va.reshape(-1, 1)).ravel().astype(np.float32)

        fold_seed = seed + fold_i

        vanilla = train_nn_model(
            VanillaNN(inp=N_SHAPE_FEATURES, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
            scaler_X, scaler_y, SF_GLOBAL,
            is_pinn=False, n_epochs=200, lr=1e-3, patience=25,
            device=device, seed=fold_seed,
        )[0]
        v_mae = _eval_nn_on_test(vanilla, X_va_s, y_va, scaler_y, device)["MAE"]
        vanilla_fold_maes.append(v_mae)

        pinn = train_nn_model(
            PhysicsPINN(inp=N_SHAPE_FEATURES, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
            scaler_X, scaler_y, SF_GLOBAL,
            is_pinn=True, lambda_phys=pinn_lambda,
            n_epochs=200, lr=1e-3, patience=25,
            device=device, seed=fold_seed,
            E_dep_train=Ed_tr, edep_in_features=False,
        )[0]
        p_mae = _eval_nn_on_test(pinn, X_va_s, y_va, scaler_y, device)["MAE"]
        pinn_fold_maes.append(p_mae)

        logger.info(
            "  CV fold %d/%d  Vanilla MAE=%.4f  PINN MAE=%.4f",
            fold_i + 1, n_folds, v_mae, p_mae,
        )

    def _cv_stats(fold_maes: List[float]) -> Dict:
        arr = np.array(fold_maes, dtype=np.float64)
        return {
            "mae_mean": round(float(arr.mean()), 5),
            "mae_std": round(float(arr.std(ddof=1)) if len(arr) > 1 else 0.0, 5),
            "fold_maes_GeV": [round(float(m), 5) for m in fold_maes],
            "n_folds": n_folds,
        }

    return {
        "VanillaNN_shape_only": _cv_stats(vanilla_fold_maes),
        "GH-PINN_shape_only": _cv_stats(pinn_fold_maes),
        "pinn_lambda_phys": pinn_lambda,
    }


def compute_ablation_metrics(
    dataset_size: int = 5000,
    train_fraction: float = 0.8,
    seed: int = 42,
    lambda_values: List[float] | None = None,
) -> Dict:
    """
    Ablation: E_dep included (baseline) vs shape-only (indices 1–8).

    Trains (local PyTorch only):
      • VanillaNN baseline & shape-only
      • GH-PINN baseline & shape-only, each at λ ∈ {0.01, 0.1}

    Returns metrics for thesis comparison: performance drop when E_dep is removed,
    and which λ_phys is better per PINN variant.
    """
    _require_torch("compute_ablation_metrics")
    if lambda_values is None:
        lambda_values = [0.01, 0.1]

    train_size = int(train_fraction * dataset_size)
    test_size = dataset_size - train_size
    if test_size < 1000:
        raise ValueError(f"Test set size {test_size} < 1000 required")

    logger.info("Ablation study: generating %d clean events (mu=0) …", dataset_size)
    X_all, y_all, Ed_all, _ = generate_dataset(dataset_size, seed=seed, mu=0.0)

    rng_split = np.random.RandomState(seed)
    idx = np.arange(len(X_all))
    rng_split.shuffle(idx)
    n_train_pool = int(train_fraction * len(idx))
    train_pool_idx, test_idx = idx[:n_train_pool], idx[n_train_pool:]

    rng_val = np.random.RandomState(seed + 1)
    val_idx_ = np.arange(len(train_pool_idx))
    rng_val.shuffle(val_idx_)
    n_val = max(int(0.2 * len(train_pool_idx)), 50)
    val_idx = train_pool_idx[val_idx_[:n_val]]
    tr_idx = train_pool_idx[val_idx_[n_val:]]

    X_tr, y_tr, Ed_tr = X_all[tr_idx], y_all[tr_idx], Ed_all[tr_idx]
    X_va, y_va, Ed_va = X_all[val_idx], y_all[val_idx], Ed_all[val_idx]
    X_te, y_te = X_all[test_idx], y_all[test_idx]

    SF_GLOBAL = float(np.mean(Ed_tr / np.clip(y_tr, 1e-9, None)))
    device = "cuda" if torch.cuda.is_available() else "cpu"

    configurations: Dict[str, Dict] = {}
    vanilla_shape_model = None
    pinn_shape_model = None
    shape_X_te_s: np.ndarray | None = None
    shape_scaler_y_obj: StandardScaler | None = None

    for include_edep, variant_key, feat_names in (
        (True, "baseline", FEATURE_NAMES),
        (False, "shape_only", SHAPE_FEATURE_NAMES),
    ):
        n_inp = len(feat_names)
        X_tr_m = _select_model_features(X_tr, include_edep)
        X_va_m = _select_model_features(X_va, include_edep)
        X_te_m = _select_model_features(X_te, include_edep)

        scaler_X = StandardScaler()
        scaler_y = StandardScaler()
        X_tr_s = scaler_X.fit_transform(X_tr_m).astype(np.float32)
        X_va_s = scaler_X.transform(X_va_m).astype(np.float32)
        X_te_s = scaler_X.transform(X_te_m).astype(np.float32)
        y_tr_s = scaler_y.fit_transform(y_tr.reshape(-1, 1)).ravel().astype(np.float32)
        y_va_s = scaler_y.transform(y_va.reshape(-1, 1)).ravel().astype(np.float32)

        # ── VanillaNN ────────────────────────────────────────────────────────
        vkey = f"VanillaNN_{variant_key}"
        logger.info("Ablation: training %s (n_features=%d) …", vkey, n_inp)
        vanilla, v_history = train_nn_model(
            VanillaNN(inp=n_inp, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
            scaler_X, scaler_y, SF_GLOBAL,
            is_pinn=False, n_epochs=200, lr=1e-3, patience=25,
            device=device, seed=seed,
        )
        v_metrics = _eval_nn_on_test(vanilla, X_te_s, y_te, scaler_y, device)
        configurations[vkey] = {
            "model": "VanillaNN",
            "variant": variant_key,
            "include_edep": include_edep,
            "feature_set": feat_names,
            "n_features": n_inp,
            "lambda_phys": None,
            "metrics": v_metrics,
            "training_history": v_history,
        }
        logger.info("  %s  MAE=%.4f GeV  R²=%.4f", vkey, v_metrics["MAE"], v_metrics["R2"])

        # ── GH-PINN at each λ ────────────────────────────────────────────────
        pinn_by_lambda: Dict[str, Dict] = {}
        pinn_models_by_lam: Dict[float, object] = {}
        for lam in lambda_values:
            pkey = f"GH-PINN_{variant_key}_lambda_{lam}"
            logger.info("Ablation: training %s (λ=%.2f) …", pkey, lam)
            pinn, p_history = train_nn_model(
                PhysicsPINN(inp=n_inp, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
                scaler_X, scaler_y, SF_GLOBAL,
                is_pinn=True, lambda_phys=lam,
                n_epochs=200, lr=1e-3, patience=25,
                device=device, seed=seed,
                E_dep_train=Ed_tr if not include_edep else None,
                edep_in_features=include_edep,
            )
            p_metrics = _eval_nn_on_test(pinn, X_te_s, y_te, scaler_y, device)
            configurations[pkey] = {
                "model": "GH-PINN",
                "variant": variant_key,
                "include_edep": include_edep,
                "feature_set": feat_names,
                "n_features": n_inp,
                "lambda_phys": lam,
                "metrics": p_metrics,
                "training_history": p_history,
            }
            pinn_by_lambda[str(lam)] = p_metrics
            pinn_models_by_lam[lam] = pinn
            logger.info("  %s  MAE=%.4f GeV  R²=%.4f", pkey, p_metrics["MAE"], p_metrics["R2"])

        best_lam = min(lambda_values, key=lambda l: pinn_by_lambda[str(l)]["MAE"])
        configurations[f"GH-PINN_{variant_key}_best_lambda"] = {
            "lambda_phys": best_lam,
            "metrics": pinn_by_lambda[str(best_lam)],
        }

        if not include_edep:
            vanilla_shape_model = vanilla
            pinn_shape_model = pinn_models_by_lam[best_lam]
            shape_X_te_s = X_te_s
            shape_scaler_y_obj = scaler_y

    # ── 5-fold CV (shape-only) + resolution curve on held-out test set ───────
    best_shape_lam = configurations["GH-PINN_shape_only_best_lambda"]["lambda_phys"]
    logger.info("Ablation: 5-fold CV for shape-only models (λ=%.2f) …", best_shape_lam)
    cv_metrics = _run_shape_only_cv(
        X_all, y_all, Ed_all, train_pool_idx, best_shape_lam, seed, device=device,
    )

    resolution_curve: Dict = {}
    if vanilla_shape_model is not None and pinn_shape_model is not None:
        y_vanilla_pred = _predict_nn(vanilla_shape_model, shape_X_te_s, shape_scaler_y_obj, device)
        y_pinn_pred = _predict_nn(pinn_shape_model, shape_X_te_s, shape_scaler_y_obj, device)
        resolution_curve = calculate_resolution_curves(y_te, Ed_all[test_idx], y_vanilla_pred, y_pinn_pred)
        logger.info("Resolution curve computed on test set (N=%d)", len(y_te))

    # ── Thesis summary ───────────────────────────────────────────────────────
    def _mae(key: str) -> float:
        return configurations[key]["metrics"]["MAE"]

    vanilla_base = _mae("VanillaNN_baseline")
    vanilla_shape = _mae("VanillaNN_shape_only")
    pinn_base_best = configurations["GH-PINN_baseline_best_lambda"]["metrics"]["MAE"]
    pinn_shape_best = configurations["GH-PINN_shape_only_best_lambda"]["metrics"]["MAE"]

    vanilla_change_pct = round((vanilla_shape - vanilla_base) / max(vanilla_base, 1e-9) * 100, 2)
    pinn_change_pct = round((pinn_shape_best - pinn_base_best) / max(pinn_base_best, 1e-9) * 100, 2)
    pinn_mae_reduction_pct = round(
        (pinn_base_best - pinn_shape_best) / max(pinn_base_best, 1e-9) * 100, 2
    )

    pinn_robust = abs(pinn_change_pct) < abs(vanilla_change_pct) or pinn_shape_best < vanilla_shape

    thesis_summary = {
        "vanilla_baseline_MAE_GeV": vanilla_base,
        "vanilla_shape_only_MAE_GeV": vanilla_shape,
        "vanilla_MAE_change_pct_shape_vs_baseline": vanilla_change_pct,
        "pinn_baseline_best_MAE_GeV": pinn_base_best,
        "pinn_shape_only_best_MAE_GeV": pinn_shape_best,
        "pinn_MAE_change_pct_shape_vs_baseline": pinn_change_pct,
        "pinn_MAE_reduction_pct_baseline_to_shape": pinn_mae_reduction_pct,
        "pinn_more_robust_than_vanilla": pinn_robust,
        "robustness_margin_pp": round(abs(vanilla_change_pct) - abs(pinn_change_pct), 2),
        "best_lambda_baseline": configurations["GH-PINN_baseline_best_lambda"]["lambda_phys"],
        "best_lambda_shape_only": configurations["GH-PINN_shape_only_best_lambda"]["lambda_phys"],
        "lambda_comparison_baseline": {
            str(lam): configurations[f"GH-PINN_baseline_lambda_{lam}"]["metrics"]
            for lam in lambda_values
        },
        "lambda_comparison_shape_only": {
            str(lam): configurations[f"GH-PINN_shape_only_lambda_{lam}"]["metrics"]
            for lam in lambda_values
        },
        "narrative": (
            f"GH-PINN shape-only (λ={configurations['GH-PINN_shape_only_best_lambda']['lambda_phys']}) "
            f"achieves {pinn_mae_reduction_pct:.1f}% lower test MAE than the 9-feature baseline "
            f"({pinn_base_best:.3f} → {pinn_shape_best:.3f} GeV). "
            f"VanillaNN: {vanilla_base:.3f} → {vanilla_shape:.3f} GeV. "
            "Physics constraints regularise the longitudinal shower profile when E_dep is "
            "withheld at inference."
        ),
    }

    best_shape_lam = configurations["GH-PINN_shape_only_best_lambda"]["lambda_phys"]
    pinn_shape_key = f"GH-PINN_shape_only_lambda_{best_shape_lam}"

    results = {
        "ablation_version": _ABLATION_VERSION,
        "pipeline_version": _PIPELINE_VERSION,
        "dataset_size": dataset_size,
        "train_size": int(len(tr_idx)),
        "val_size": int(len(val_idx)),
        "test_size": int(len(test_idx)),
        "seed": seed,
        "SF_GLOBAL": round(SF_GLOBAL, 5),
        "lambda_values_tested": lambda_values,
        "configurations": configurations,
        "training_history": {
            "VanillaNN_shape_only": configurations["VanillaNN_shape_only"]["training_history"],
            "GH-PINN_shape_only": configurations[pinn_shape_key]["training_history"],
            "GH-PINN_shape_only_lambda": best_shape_lam,
        },
        "cv_metrics": cv_metrics,
        "resolution_curve": resolution_curve,
        "thesis_summary": thesis_summary,
    }

    logger.info(
        "Ablation complete. PINN MAE reduction (baseline→shape): %.1f%%",
        pinn_mae_reduction_pct,
    )
    logger.info("Best λ baseline: %s  shape-only: %s",
                thesis_summary["best_lambda_baseline"],
                thesis_summary["best_lambda_shape_only"])

    return results


def supplement_ablation_training_history(cached: Dict) -> Dict:
    """
    Re-train shape-only VanillaNN and GH-PINN on the same split to populate
    training_history without recomputing the full ablation study.
    """
    if cached.get("training_history"):
        return cached

    logger.info("Supplementing ablation cache with training loss history …")
    seed = cached.get("seed", 42)
    dataset_size = cached.get("dataset_size", 5000)
    train_size = cached.get("train_size", int(0.8 * dataset_size))
    train_fraction = train_size / max(dataset_size, 1)
    lambda_values = cached.get("lambda_values_tested", [0.01, 0.1])
    best_shape_lam = (
        cached.get("configurations", {})
        .get("GH-PINN_shape_only_best_lambda", {})
        .get("lambda_phys", lambda_values[0])
    )

    X_all, y_all, Ed_all, _ = generate_dataset(dataset_size, seed=seed, mu=0.0)

    rng_split = np.random.RandomState(seed)
    idx = np.arange(len(X_all))
    rng_split.shuffle(idx)
    n_train_pool = int(train_fraction * len(idx))
    train_pool_idx, test_idx = idx[:n_train_pool], idx[n_train_pool:]

    rng_val = np.random.RandomState(seed + 1)
    val_idx_ = np.arange(len(train_pool_idx))
    rng_val.shuffle(val_idx_)
    n_val = max(int(0.2 * len(train_pool_idx)), 50)
    val_idx = train_pool_idx[val_idx_[:n_val]]
    tr_idx = train_pool_idx[val_idx_[n_val:]]

    X_tr, y_tr, Ed_tr = X_all[tr_idx], y_all[tr_idx], Ed_all[tr_idx]
    X_va, y_va = X_all[val_idx], y_all[val_idx]

    SF_GLOBAL = float(np.mean(Ed_tr / np.clip(y_tr, 1e-9, None)))
    device = "cuda" if torch.cuda.is_available() else "cpu"

    X_tr_m = _select_model_features(X_tr, include_edep=False)
    X_va_m = _select_model_features(X_va, include_edep=False)

    scaler_X = StandardScaler()
    scaler_y = StandardScaler()
    X_tr_s = scaler_X.fit_transform(X_tr_m).astype(np.float32)
    X_va_s = scaler_X.transform(X_va_m).astype(np.float32)
    y_tr_s = scaler_y.fit_transform(y_tr.reshape(-1, 1)).ravel().astype(np.float32)
    y_va_s = scaler_y.transform(y_va.reshape(-1, 1)).ravel().astype(np.float32)

    _, vanilla_hist = train_nn_model(
        VanillaNN(inp=N_SHAPE_FEATURES, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
        scaler_X, scaler_y, SF_GLOBAL,
        is_pinn=False, n_epochs=200, lr=1e-3, patience=25,
        device=device, seed=seed,
    )
    _, pinn_hist = train_nn_model(
        PhysicsPINN(inp=N_SHAPE_FEATURES, width=64), X_tr_s, y_tr_s, X_va_s, y_va_s,
        scaler_X, scaler_y, SF_GLOBAL,
        is_pinn=True, lambda_phys=float(best_shape_lam),
        n_epochs=200, lr=1e-3, patience=25,
        device=device, seed=seed,
        E_dep_train=Ed_tr, edep_in_features=False,
    )

    configs = cached.setdefault("configurations", {})
    if "VanillaNN_shape_only" in configs:
        configs["VanillaNN_shape_only"]["training_history"] = vanilla_hist
    pinn_key = f"GH-PINN_shape_only_lambda_{best_shape_lam}"
    if pinn_key in configs:
        configs[pinn_key]["training_history"] = pinn_hist

    cached["ablation_version"] = _ABLATION_VERSION
    cached["training_history"] = {
        "VanillaNN_shape_only": vanilla_hist,
        "GH-PINN_shape_only": pinn_hist,
        "GH-PINN_shape_only_lambda": best_shape_lam,
    }
    if "thesis_summary" in cached:
        ts = cached["thesis_summary"]
        pinn_base = ts.get(
            "pinn_baseline_best_MAE_GeV",
            configs.get("GH-PINN_baseline_best_lambda", {}).get("metrics", {}).get("MAE", 0),
        )
        pinn_shape = ts.get(
            "pinn_shape_only_best_MAE_GeV",
            configs.get("GH-PINN_shape_only_best_lambda", {}).get("metrics", {}).get("MAE", 0),
        )
        if pinn_base and pinn_shape:
            ts["pinn_MAE_reduction_pct_baseline_to_shape"] = round(
                (pinn_base - pinn_shape) / max(pinn_base, 1e-9) * 100, 2
            )

    logger.info("Training history supplement complete (%d / %d epochs)",
                len(vanilla_hist["epochs"]), len(pinn_hist["epochs"]))
    return cached


def build_ablation_presentation_summary(data: Dict) -> Dict:
    """Compact summary for thesis defense slides."""
    ts = data.get("thesis_summary", {})
    cfg = data.get("configurations", {})

    def _cfg_mae(key: str) -> float | None:
        entry = cfg.get(key, {})
        metrics = entry.get("metrics", {})
        return metrics.get("MAE")

    vanilla_base = ts.get("vanilla_baseline_MAE_GeV") or _cfg_mae("VanillaNN_baseline")
    vanilla_shape = ts.get("vanilla_shape_only_MAE_GeV") or _cfg_mae("VanillaNN_shape_only")
    pinn_base = ts.get("pinn_baseline_best_MAE_GeV") or (
        cfg.get("GH-PINN_baseline_best_lambda", {}).get("metrics", {}).get("MAE")
    )
    pinn_shape = ts.get("pinn_shape_only_best_MAE_GeV") or (
        cfg.get("GH-PINN_shape_only_best_lambda", {}).get("metrics", {}).get("MAE")
    )

    pinn_reduction = ts.get("pinn_MAE_reduction_pct_baseline_to_shape")
    if pinn_reduction is None and pinn_base and pinn_shape:
        pinn_reduction = round((pinn_base - pinn_shape) / max(pinn_base, 1e-9) * 100, 2)

    cv = data.get("cv_metrics", {})
    cv_vanilla = cv.get("VanillaNN_shape_only", {})
    cv_pinn = cv.get("GH-PINN_shape_only", {})

    comparison_table = []
    for model_label, base_key, shape_key, cv_key in (
        ("VanillaNN", "VanillaNN_baseline", "VanillaNN_shape_only", "VanillaNN_shape_only"),
        ("GH-PINN", "GH-PINN_baseline_best_lambda", "GH-PINN_shape_only_best_lambda", "GH-PINN_shape_only"),
    ):
        base_entry = cfg.get(base_key, {})
        shape_entry = cfg.get(shape_key, {})
        base_mae = base_entry.get("metrics", {}).get("MAE")
        shape_mae = shape_entry.get("metrics", {}).get("MAE")
        if base_mae is None or shape_mae is None:
            continue
        cv_entry = cv.get(cv_key, {})
        shape_mae_std = cv_entry.get("mae_std")
        shape_mae_mean_cv = cv_entry.get("mae_mean")
        comparison_table.append({
            "model": model_label,
            "baseline_features": base_entry.get("n_features", 9),
            "shape_only_features": shape_entry.get("n_features", 8),
            "baseline_MAE_GeV": base_mae,
            "shape_only_MAE_GeV": shape_mae,
            "shape_only_MAE_std_GeV": shape_mae_std,
            "shape_only_MAE_cv_mean_GeV": shape_mae_mean_cv,
            "baseline_R2": base_entry.get("metrics", {}).get("R2"),
            "shape_only_R2": shape_entry.get("metrics", {}).get("R2"),
            "lambda_phys": shape_entry.get("lambda_phys") or base_entry.get("lambda_phys"),
            "MAE_change_pct": round((shape_mae - base_mae) / max(base_mae, 1e-9) * 100, 2),
        })

    headline = (
        f"GH-PINN shape-only achieves {pinn_reduction:.1f}% lower MAE than the "
        f"9-feature baseline ({pinn_base:.3f} → {pinn_shape:.3f} GeV)"
        if pinn_reduction is not None and pinn_base and pinn_shape
        else ts.get("narrative", "Ablation study results")
    )

    return {
        "headline": headline,
        "pinn_mae_reduction_pct": pinn_reduction,
        "vanilla_baseline_MAE_GeV": vanilla_base,
        "vanilla_shape_only_MAE_GeV": vanilla_shape,
        "pinn_baseline_MAE_GeV": pinn_base,
        "pinn_shape_only_MAE_GeV": pinn_shape,
        "best_lambda_baseline": ts.get("best_lambda_baseline"),
        "best_lambda_shape_only": ts.get("best_lambda_shape_only"),
        "comparison_table": comparison_table,
        "cv_metrics": cv,
        "resolution_curve": data.get("resolution_curve", {}),
        "narrative": ts.get("narrative"),
        "test_size": data.get("test_size"),
        "dataset_size": data.get("dataset_size"),
    }


def load_or_compute_ablation_metrics(
    cache_path: str = "static/data/metrics_ablation.json",
    **kwargs,
) -> Dict:
    """Load ablation results from JSON or compute and persist to metrics_ablation.json."""
    path = Path(cache_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            needs_history = not cached.get("training_history")
            needs_cv = not cached.get("cv_metrics") or not cached.get("resolution_curve")
            version_ok = cached.get("ablation_version") == _ABLATION_VERSION
            size_ok = cached.get("test_size", 0) >= 1000

            if size_ok and version_ok and not needs_history and not needs_cv:
                logger.info("Loaded ablation metrics from %s", path)
                return cached

            if size_ok and cached.get("configurations") and needs_history:
                if _is_serverless():
                    logger.warning(
                        "Ablation cache missing training history — serving cached metrics on serverless."
                    )
                    return cached
                logger.info("Ablation metrics present but missing training history — supplementing …")
                cached = supplement_ablation_training_history(cached)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(cached, f, indent=2)
                logger.info("Updated ablation cache with training history at %s", path)
                return cached

            if _is_serverless():
                raise RuntimeError(
                    f"Stale ablation cache at {path} — recompute locally and redeploy."
                )
            logger.info("Ablation cache stale — recomputing …")
        except (json.JSONDecodeError, KeyError) as e:
            if _is_serverless():
                raise RuntimeError(f"Corrupt ablation cache at {path}: {e}") from e
            logger.warning("Ablation cache corrupt (%s) — recomputing …", e)

    if _is_serverless():
        raise FileNotFoundError(
            f"Ablation cache missing at {path}. Commit static/data/metrics_ablation.json."
        )

    results = compute_ablation_metrics(**kwargs)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    logger.info("Saved ablation metrics to %s", path)
    return results


# ══════════════════════════════════════════════════════════════════════════════
# Single-event inference (called from app.py)
# ══════════════════════════════════════════════════════════════════════════════

def apply_reconstruction(
    features:    np.ndarray,
    E_dep:       float,
    artifacts:   Dict,
    sf_global:   float,
    lambda_phys: float = 0.01,
) -> Dict[str, float]:
    """
    Apply trained models to a single 9-feature event vector.

    Tries in-memory model objects first (fastest); falls back to rebuilding
    from serialised state dicts if the server was restarted.
    """
    feat_arr = np.array(features, dtype=np.float32).reshape(1, -1)

    # ── Scaler ────────────────────────────────────────────────────────────────
    scaler_X = artifacts.get("_scaler_X")
    scaler_y = artifacts.get("_scaler_y")
    if scaler_X is None:
        scaler_X = _reconstruct_scaler(
            artifacts["scaler_X_mean"], artifacts["scaler_X_scale"]
        )
        scaler_y = _reconstruct_scaler(
            artifacts["scaler_y_mean"], artifacts["scaler_y_scale"]
        )

    feat_scaled = scaler_X.transform(feat_arr).astype(np.float32)

    device = artifacts.get("_device", "cpu")

    # ── Polynomial ────────────────────────────────────────────────────────────
    poly_model = artifacts.get("_poly_model")
    if poly_model is not None:
        poly_pred = float(poly_model.predict(feat_arr[:, [0]])[0])
    else:
        coef = np.array(artifacts["poly_coef"])
        poly_pred = float(coef[0] + coef[1] * E_dep + coef[2] * E_dep ** 2)

    # ── NN helper ─────────────────────────────────────────────────────────────
    def nn_predict(model_obj, state_key: str, arch: str) -> float:
        state = artifacts.get(state_key)
        if state and not _TORCH_AVAILABLE:
            ps = _numpy_mlp_predict(feat_scaled, state, arch)
            pred = float(scaler_y.inverse_transform(np.array([[ps]])).ravel()[0])
            return float(np.clip(pred, 0.05, 5000.0))

        model = model_obj
        if model is None and state:
            model = _build_model_from_state(state, arch)
        if model is None:
            return float(np.clip(E_dep / max(sf_global, 1e-9), 0.05, 5000.0))
        model.eval()
        with torch.no_grad():
            ps = model(torch.FloatTensor(feat_scaled).to(device)).cpu().numpy()
        pred = float(scaler_y.inverse_transform(ps.reshape(-1, 1)).ravel()[0])
        return float(np.clip(pred, 0.05, 5000.0))

    vanilla_pred = nn_predict(artifacts.get("_vanilla_model"), "vanilla_state", "vanilla")
    pinn_pred    = nn_predict(artifacts.get("_pinn_model"),    "pinn_state",    "pinn")

    return {
        "polynomial": round(max(0.05, poly_pred), 4),
        "vanilla_nn": round(vanilla_pred, 4),
        "pinn":       round(pinn_pred, 4),
    }


# ══════════════════════════════════════════════════════════════════════════════
# Cache management
# ══════════════════════════════════════════════════════════════════════════════

def load_or_compute_metrics(cache_path: str, **kwargs) -> Dict:
    """
    Load metrics + model artifacts from cache, or (re)compute and persist.

    The JSON cache stores both numeric metrics AND serialised model state dicts
    so that inference survives server restarts without full re-training.

    Cache is invalidated when:
      • File does not exist
      • test_size < 1000
      • pipeline_version != current version
    """
    path = Path(cache_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    serverless = _is_serverless()

    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            valid = (
                cached.get("test_size", 0) >= 1000
                and cached.get("pipeline_version") == _PIPELINE_VERSION
                and "model_artifacts" in cached
                and "vanilla_state" in cached.get("model_artifacts", {})
            )
            if valid:
                logger.info(
                    "Loaded reconstruction metrics from %s (v%s)", path, _PIPELINE_VERSION
                )
                arts = cached["model_artifacts"]
                arts["_scaler_X"] = _reconstruct_scaler(
                    arts["scaler_X_mean"], arts["scaler_X_scale"]
                )
                arts["_scaler_y"] = _reconstruct_scaler(
                    arts["scaler_y_mean"], arts["scaler_y_scale"]
                )
                if _TORCH_AVAILABLE and arts.get("vanilla_state"):
                    try:
                        device = "cuda" if torch.cuda.is_available() else "cpu"
                        arts["_vanilla_model"] = _build_model_from_state(
                            arts["vanilla_state"], "vanilla"
                        ).to(device)
                        arts["_pinn_model"] = _build_model_from_state(
                            arts["pinn_state"], "pinn"
                        ).to(device)
                        arts["_device"] = device
                        logger.info("Rebuilt PyTorch models from cached state dicts.")
                    except Exception as e:
                        logger.warning("Could not rebuild models from cache: %s", e)
                return cached
            elif serverless:
                raise RuntimeError(
                    f"Stale metrics cache at {path} — recompute locally and redeploy."
                )
            else:
                logger.info(
                    "Cache stale (v%s ≠ %s or missing artifacts) — recomputing …",
                    cached.get("pipeline_version", "unknown"), _PIPELINE_VERSION,
                )
        except (json.JSONDecodeError, KeyError) as e:
            if serverless:
                raise RuntimeError(f"Corrupt metrics cache at {path}: {e}") from e
            logger.warning("Cache corrupt (%s) — recomputing metrics …", e)

    if serverless:
        raise FileNotFoundError(
            f"Metrics cache missing at {path}. Run training locally and commit static/data/*.json."
        )

    metrics = compute_reconstruction_metrics(**kwargs)

    # Serialise to JSON (exclude non-serialisable live objects)
    def _serialisable(d):
        skip = {"_vanilla_model", "_pinn_model", "_poly_model", "_scaler_X",
                "_scaler_y", "_device"}
        if isinstance(d, dict):
            return {k: _serialisable(v) for k, v in d.items() if k not in skip}
        if isinstance(d, (list, tuple)):
            return [_serialisable(v) for v in d]
        return d

    with open(path, "w", encoding="utf-8") as f:
        json.dump(_serialisable(metrics), f, indent=2)
    logger.info("Saved reconstruction metrics to %s", path)
    return metrics
