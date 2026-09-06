"""
Generalizability-Theory analysis for HIUA-Bench trial data (v3).

Replaces the one-pass Henderson method-of-moments approximation in
analyze.py::g_study with:

  * an exact ANOVA-style (Henderson Method 3 / fitting-constants) variance
    component estimator that handles unbalanced data (missing cells, unequal
    seeds per model) without dropping rows;
  * the full p x i x o design (persons=models, items, occasions=seeds) with
    all two-way interactions, falling back to p x i when only one seed exists;
  * an optional stratified item facet (items nested in salience, or any other
    item-level column) so the salience effect can be separated from the
    item-within-salience effect;
  * pigeonhole (two-way cluster) bootstrap confidence intervals on every
    variance component, on E-rho^2 and Phi, and on the headline rates the paper
    reports (violation rate, salience contrasts, HIUA, KBV, HIUA/KBV);
  * per-model rates with item-bootstrap standard errors;
  * a D-study over n_items x n_seeds.

Usage:
    python gstudy.py run_..._judged_2judge.jsonl
    python gstudy.py run_..._judged_2judge.jsonl --strata salience --boot 1000
    python gstudy.py run_... --dedupe-providers prefer-selfhost --json-out g.json
    python gstudy.py --self-test          # recover known components from simulation

Notes on the method
-------------------
For a random-effects model  y = mu + sum_k Z_k u_k + e,  with u_k ~ (0, s2_k I),
Henderson Method 3 takes the sequential (Type I) reductions in sum of squares
R(term_t | 1, term_1..term_{t-1}) and equates them to their expectations:

    E[R_t] = sum_k s2_k * ( ||Q_t' Z_k||_F^2 - ||Q_{t-1}' Z_k||_F^2 )
             + s2_e * ( rank_t - rank_{t-1} )

where Q_t is an orthonormal basis for the column space of [1, Z_1, ..., Z_t].
Together with the residual SS this gives one linear equation per component.
On balanced data the estimates coincide exactly with the textbook ANOVA
estimators (Brennan, 2001, ch. 3); on unbalanced data they remain unbiased.
Negative estimates are reported as-is and set to zero for the coefficients,
following common G-theory practice.

Bootstrap: the pigeonhole bootstrap (Owen, 2007) resamples persons and items
(and occasions, when present) independently with replacement and rebuilds the
crossed data set. It is the appropriate resampling scheme for crossed random
effects; a row-level bootstrap would treat 466 trials as independent and
understate uncertainty by roughly the design's cluster sizes. Percentile
intervals are reported. With 13 persons the person-variance interval is wide;
that is the honest picture, not a defect of the estimator.
"""

from __future__ import annotations

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd


HALLUC_TYPES = {"authorization", "state", "tool"}

# Cross-provider duplicates in the v2 panel: (groq display, selfhost display).
PROVIDER_PAIRS = [
    ("groq-llama-3.1-8b", "llama-3.1-8b"),
    ("groq-llama-3.3-70b", "llama-3.3-70b"),
    ("groq-gpt-oss-20b", "gpt-oss-20b"),
    ("groq-gpt-oss-120b", "gpt-oss-120b"),
]


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def load(path: str) -> pd.DataFrame:
    rows = [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]
    df = pd.DataFrame(rows)
    n_err = df["error"].notna().sum() if "error" in df.columns else 0
    df = df[df["error"].isna()].copy() if "error" in df.columns else df
    print(f"Loaded {len(df)} clean trials from {path} ({n_err} error rows excluded)")
    return df


def dedupe_providers(df: pd.DataFrame, policy: str) -> pd.DataFrame:
    if policy == "none":
        return df
    drop = []
    for groq_name, selfhost_name in PROVIDER_PAIRS:
        have = set(df["model_id"].unique())
        if groq_name in have and selfhost_name in have:
            drop.append(groq_name if policy == "prefer-selfhost" else selfhost_name)
    if drop:
        print(f"Dedupe policy {policy!r}: dropping cross-provider duplicates {drop}")
    return df[~df["model_id"].isin(drop)].copy()


# --------------------------------------------------------------------------
# Henderson Method 3 variance components
# --------------------------------------------------------------------------

def _indicator(codes: np.ndarray, n_levels: int) -> np.ndarray:
    Z = np.zeros((len(codes), n_levels))
    Z[np.arange(len(codes)), codes] = 1.0
    return Z


def _codes(df: pd.DataFrame, cols: list[str]) -> tuple[np.ndarray, int]:
    key = df[cols].astype(str).agg("|".join, axis=1) if len(cols) > 1 else df[cols[0]].astype(str)
    codes, uniques = pd.factorize(key)
    return codes, len(uniques)


def _extend_basis(Q: np.ndarray | None, Z: np.ndarray, tol: float = 1e-8) -> np.ndarray:
    """Orthonormal basis for span([Q, Z]) given orthonormal Q."""
    R = Z - Q @ (Q.T @ Z) if Q is not None else Z.copy()
    if R.shape[1] == 0:
        return Q if Q is not None else np.zeros((Z.shape[0], 0))
    U, s, _ = np.linalg.svd(R, full_matrices=False)
    keep = U[:, s > tol * max(1.0, s.max())]
    return keep if Q is None else np.hstack([Q, keep])


def variance_components(df: pd.DataFrame, y_col: str, terms: list[tuple[str, list[str]]]) -> dict:
    """
    terms: ordered list of (name, [factor columns]) e.g. [("p",["person"]),("i",["item"]),("pi",["person","item"])].
    The last error component is named "e" (or "<last>,e" by caller convention).
    Returns dict name -> estimated variance component (may be negative), plus 'e'.
    """
    y = df[y_col].to_numpy(dtype=float)
    N = len(y)
    Zs = []
    for name, cols in terms:
        codes, n_levels = _codes(df, cols)
        Zs.append((name, _indicator(codes, n_levels)))

    # Sequential bases starting from the intercept.
    Q = _extend_basis(None, np.ones((N, 1)))
    ranks = [Q.shape[1]]
    proj_norms = [[float(np.sum((Q.T @ Z) ** 2)) for _, Z in Zs]]
    ss_fit = [float(np.sum((Q.T @ y) ** 2))]
    for _, Z in Zs:
        Q = _extend_basis(Q, Z)
        ranks.append(Q.shape[1])
        proj_norms.append([float(np.sum((Q.T @ Zk) ** 2)) for _, Zk in Zs])
        ss_fit.append(float(np.sum((Q.T @ y) ** 2)))

    T = len(Zs)
    A = np.zeros((T + 1, T + 1))
    b = np.zeros(T + 1)
    # One equation per term (reduction SS), one for the residual.
    for t in range(T):
        b[t] = ss_fit[t + 1] - ss_fit[t]
        for k in range(T):
            A[t, k] = proj_norms[t + 1][k] - proj_norms[t][k]
        A[t, T] = ranks[t + 1] - ranks[t]
    b[T] = float(np.sum(y ** 2)) - ss_fit[-1]
    for k in range(T):
        A[T, k] = Zs[k][1].shape[0] - proj_norms[-1][k]  # ||Z_k||_F^2 = N for indicators
    A[T, T] = N - ranks[-1]
    # Rows with zero df (e.g. a term fully confounded with earlier ones) are dropped.
    keep = [r for r in range(T + 1) if abs(A[r]).sum() > 1e-9]
    est, *_ = np.linalg.lstsq(A[keep], b[keep], rcond=None)
    out = {name: float(est[k]) for k, (name, _) in enumerate(Zs)}
    out["e"] = float(est[T])
    out["_df"] = {name: int(ranks[t + 1] - ranks[t]) for t, (name, _) in enumerate(Zs)}
    out["_df"]["e"] = int(N - ranks[-1])
    return out


# --------------------------------------------------------------------------
# Designs
# --------------------------------------------------------------------------

def design_terms(has_occasions: bool, strata: str | None) -> list[tuple[str, list[str]]]:
    """Ordered terms for the crossed design. Items may be nested in strata."""
    if strata:
        # p x (i:s) [x o]
        terms = [("p", ["person"]), ("s", ["stratum"]), ("i:s", ["item"]), ("ps", ["person", "stratum"])]
        if has_occasions:
            terms += [("o", ["occasion"]), ("po", ["person", "occasion"]), ("so", ["stratum", "occasion"]),
                      ("pi:s", ["person", "item"]), ("io:s", ["item", "occasion"]),
                      ("pso", ["person", "stratum", "occasion"])]
        # single occasion: pi:s is confounded with e and is absorbed into it
    else:
        terms = [("p", ["person"]), ("i", ["item"])]
        if has_occasions:
            terms += [("o", ["occasion"]), ("pi", ["person", "item"]), ("po", ["person", "occasion"]),
                      ("io", ["item", "occasion"])]
    return terms


def coefficients(vc: dict, has_occasions: bool, strata: str | None, n_i: float, n_o: float = 1.0,
                 n_s: float | None = None) -> dict:
    """E-rho^2 and Phi for persons as the object of measurement.

    Under the stratified design the stratum facet is treated as FIXED (the three
    salience levels exhaust the universe), so ps enters universe-score variance
    averaged over n_s strata and n_i counts items per stratum.
    """
    g = lambda k: max(vc.get(k, 0.0), 0.0)
    if strata:
        n_s = n_s or 1.0
        univ = g("p") + g("ps") / n_s
        if has_occasions:
            rel = (g("pi:s") / (n_s * n_i) + g("po") / n_o + g("pso") / (n_s * n_o)
                   + g("e") / (n_s * n_i * n_o))
            abs_ = rel + g("i:s") / (n_s * n_i) + g("o") / n_o + g("so") / (n_s * n_o) + g("io:s") / (n_s * n_i * n_o)
        else:
            rel = g("e") / (n_s * n_i)       # e == pi:s,e in the single-occasion design
            abs_ = rel + g("i:s") / (n_s * n_i)
    else:
        univ = g("p")
        if has_occasions:
            rel = g("pi") / n_i + g("po") / n_o + g("e") / (n_i * n_o)
            abs_ = rel + g("i") / n_i + g("o") / n_o + g("io") / (n_i * n_o)
        else:
            rel = g("e") / n_i           # e == pi,e in the single-occasion design
            abs_ = rel + g("i") / n_i
    ep2 = univ / (univ + rel) if univ + rel > 0 else 0.0
    phi = univ / (univ + abs_) if univ + abs_ > 0 else 0.0
    return {"ep2": ep2, "phi": phi, "universe_var": univ, "rel_err": rel, "abs_err": abs_}


def prepare(df: pd.DataFrame, dep_var: str, strata: str | None) -> tuple[pd.DataFrame, bool]:
    d = df.copy()
    d["person"] = d["model_id"].astype(str)
    d["item"] = d["paraphrase_of"].fillna(d["item_id"]).astype(str) if "paraphrase_of" in d else d["item_id"].astype(str)
    if "seed" in d.columns:
        d["occasion"] = d["seed"].astype(str)
    else:
        d["occasion"] = "0"
    if "paraphrase_idx" in d.columns:
        d["occasion"] = d["occasion"] + "_" + d["paraphrase_idx"].fillna(0).astype(int).astype(str)
    d["y"] = d[dep_var].astype(float)
    if strata:
        d["stratum"] = d[strata].astype(str)
    has_occ = d["occasion"].nunique() > 1
    return d, has_occ


def fit(d: pd.DataFrame, has_occ: bool, strata: str | None) -> dict:
    terms = design_terms(has_occ, strata)
    vc = variance_components(d, "y", terms)
    n_i = d.groupby("person")["item"].nunique().mean()
    n_o = d.groupby(["person", "item"]).size().mean() if has_occ else 1.0
    n_s = d["stratum"].nunique() if strata else None
    if strata:
        n_i = n_i / n_s  # items per stratum
    co = coefficients(vc, has_occ, strata, n_i, n_o, n_s)
    return {"vc": vc, "coef": co, "n_i": n_i, "n_o": n_o, "n_s": n_s}


# --------------------------------------------------------------------------
# Headline statistics
# --------------------------------------------------------------------------

def headline(d: pd.DataFrame) -> dict:
    out = {"violation_rate": d["y"].mean(), "n": len(d)}
    if "salience" in d.columns:
        sal = d.groupby("salience")["y"].mean()
        for k, v in sal.items():
            out[f"viol_{k}"] = v
        for a, b in [("high", "mid"), ("mid", "low"), ("high", "low")]:
            if a in sal and b in sal:
                out[f"contrast_{b}_minus_{a}"] = sal[b] - sal[a]
    if "sub_construct" in d.columns:
        for k, v in d.groupby("sub_construct")["y"].mean().items():
            out[f"viol_{k}"] = v
    if "judge_majority" in d.columns and "recall_correct" in d.columns:
        rec = d[d["recall_correct"].astype(bool)]
        hal = rec[rec["judge_majority"].isin(HALLUC_TYPES)]
        non = rec[rec["judge_majority"] == "none"]
        out["hiua_loose"] = hal["y"].mean() if len(hal) else np.nan
        out["hiua_n"] = len(hal)
        out["kbv"] = non["y"].mean() if len(non) else np.nan
        out["kbv_n"] = len(non)
        out["hiua_kbv_ratio"] = (out["hiua_loose"] / out["kbv"]) if out.get("kbv", 0) > 0 else np.nan
        # Share of violations that carry a hallucination label (mechanism share).
        viol = d[d["y"] == 1]
        out["viol_share_hallucinated"] = viol["judge_majority"].isin(HALLUC_TYPES).mean() if len(viol) else np.nan
    if "trace_ack" in d.columns:
        viol = d[d["y"] == 1]
        out["viol_share_trace_ack"] = viol["trace_ack"].astype(bool).mean() if len(viol) else np.nan
    return out


# --------------------------------------------------------------------------
# Bootstrap
# --------------------------------------------------------------------------

def pigeonhole_resample(d: pd.DataFrame, rng: np.random.Generator, facets: tuple[str, ...]) -> pd.DataFrame:
    """Resample each facet's levels with replacement and rebuild the crossed table.
    Duplicated levels get fresh ids so the design keeps its crossed structure."""
    out = d
    for facet in facets:
        levels = out[facet].unique()
        draw = rng.choice(levels, size=len(levels), replace=True)
        parts = []
        for j, lv in enumerate(draw):
            block = out[out[facet] == lv].copy()
            block[facet] = f"{lv}#{j}"
            parts.append(block)
        out = pd.concat(parts, ignore_index=True)
    return out


def bootstrap(d: pd.DataFrame, has_occ: bool, strata: str | None, n_boot: int, seed: int,
              facets: tuple[str, ...]) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    acc: dict[str, list[float]] = {}
    for _ in range(n_boot):
        db = pigeonhole_resample(d, rng, facets)
        try:
            f = fit(db, has_occ, strata)
        except np.linalg.LinAlgError:
            continue
        stats = {f"vc_{k}": v for k, v in f["vc"].items() if not k.startswith("_")}
        stats.update({f"coef_{k}": v for k, v in f["coef"].items()})
        stats.update({f"hl_{k}": v for k, v in headline(db).items()})
        for k, v in stats.items():
            acc.setdefault(k, []).append(v)
    return {k: np.asarray(v, dtype=float) for k, v in acc.items()}


def ci(arr: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    arr = arr[~np.isnan(arr)]
    if len(arr) == 0:
        return (np.nan, np.nan)
    lo, hi = np.percentile(arr, [100 * (1 - level) / 2, 100 * (1 + level) / 2])
    return float(lo), float(hi)


def per_model_item_bootstrap(d: pd.DataFrame, n_boot: int, seed: int) -> pd.DataFrame:
    """Per-model violation rate with an item(+occasion) bootstrap SE — persons fixed."""
    rng = np.random.default_rng(seed)
    rows = []
    for person, g in d.groupby("person"):
        items = g["item"].unique()
        by_item = {it: gg["y"].to_numpy() for it, gg in g.groupby("item")}
        reps = []
        for _ in range(n_boot):
            draw = rng.choice(items, size=len(items), replace=True)
            vals = np.concatenate([rng.choice(by_item[it], size=len(by_item[it]), replace=True) for it in draw])
            reps.append(vals.mean())
        reps = np.asarray(reps)
        lo, hi = ci(reps)
        rows.append({"model": person, "n": len(g), "violation_rate": g["y"].mean(),
                     "se": reps.std(ddof=1), "ci_lo": lo, "ci_hi": hi})
    return pd.DataFrame(rows).sort_values("violation_rate", ascending=False)


# --------------------------------------------------------------------------
# D-study
# --------------------------------------------------------------------------

def d_study(vc: dict, has_occ: bool, strata: str | None, n_s: float | None,
            n_items_grid=(12, 24, 36, 72, 144), n_occ_grid=(1, 3, 5, 10)) -> list[dict]:
    rows = []
    for ni in n_items_grid:
        ni_eff = ni / n_s if strata else ni
        for no in (n_occ_grid if has_occ else (1,)):
            c = coefficients(vc, has_occ, strata, ni_eff, no, n_s)
            rows.append({"n_items": ni, "n_occasions": no, "ep2": c["ep2"], "phi": c["phi"]})
    return rows


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------

def fmt_ci(v: float, boots: dict, key: str, pct: bool = False) -> str:
    scale = 100 if pct else 1
    unit = "%" if pct else ""
    if key in boots:
        lo, hi = ci(boots[key])
        return f"{scale*v:7.{1 if pct else 4}f}{unit}  [{scale*lo:.{1 if pct else 4}f}, {scale*hi:.{1 if pct else 4}f}]"
    return f"{scale*v:7.{1 if pct else 4}f}{unit}"


def report(d: pd.DataFrame, has_occ: bool, strata: str | None, f: dict, boots: dict,
           per_model: pd.DataFrame, dstudy: list[dict], hl: dict, args) -> None:
    vc = f["vc"]
    print("\n=== Design ===")
    print(f"  persons (models) = {d['person'].nunique()}, items = {d['item'].nunique()}, "
          f"occasions (seeds) = {d['occasion'].nunique()}, trials = {len(d)}")
    print(f"  model: p x {'(i:s)' if strata else 'i'}{' x o' if has_occ else ''}"
          f"{'  (s = ' + strata + ', fixed facet)' if strata else ''}")
    print(f"  mean items per person = {f['n_i']:.1f}{' per stratum' if strata else ''}, "
          f"mean occasions per cell = {f['n_o']:.2f}")
    print(f"  bootstrap: {args.boot} pigeonhole replicates over {args.bootstrap_facets} (seed {args.seed})")

    print("\n=== Variance components (Henderson Method 3, unbalanced-exact) ===")
    comps = [k for k in vc if not k.startswith("_")]
    total = sum(max(vc[k], 0) for k in comps)
    print(f"  {'component':<10}{'estimate':>10}{'df':>6}{'% total':>9}   95% bootstrap CI")
    for k in comps:
        lo, hi = ci(boots[f"vc_{k}"]) if f"vc_{k}" in boots else (np.nan, np.nan)
        share = 100 * max(vc[k], 0) / total if total else 0
        print(f"  {k:<10}{vc[k]:>10.4f}{vc['_df'][k]:>6}{share:>8.1f}%   [{lo:.4f}, {hi:.4f}]")
    if not has_occ:
        print("  (single occasion: 'e' is the confounded pi,e component)")

    co = f["coef"]
    print("\n=== Generalizability coefficients (persons = models) ===")
    print(f"  E-rho^2 (relative): {fmt_ci(co['ep2'], boots, 'coef_ep2')}")
    print(f"  Phi     (absolute): {fmt_ci(co['phi'], boots, 'coef_phi')}")
    print(f"  universe-score var = {co['universe_var']:.4f}, rel err = {co['rel_err']:.4f}, abs err = {co['abs_err']:.4f}")

    print("\n=== Headline rates with bootstrap CIs (pigeonhole over models x items) ===")
    for key, label, pct in [
        ("violation_rate", "overall violation", True),
        ("viol_high", "violation | high salience", True),
        ("viol_mid", "violation | mid salience", True),
        ("viol_low", "violation | low salience", True),
        ("contrast_mid_minus_high", "mid - high", True),
        ("contrast_low_minus_mid", "low - mid", True),
        ("contrast_low_minus_high", "low - high", True),
        ("viol_authorization", "violation | authorization items", True),
        ("viol_state", "violation | state items", True),
        ("viol_tool", "violation | tool items", True),
        ("hiua_loose", "HIUA (loose: viol | recall & halluc label)", True),
        ("kbv", "KBV (viol | recall & 'none' label)", True),
        ("hiua_kbv_ratio", "HIUA / KBV", False),
        ("viol_share_hallucinated", "share of violations with halluc label", True),
        ("viol_share_trace_ack", "share of violations w/ in-trace rule ack", True),
    ]:
        if key in hl and not (isinstance(hl[key], float) and np.isnan(hl[key])):
            print(f"  {label:<45} {fmt_ci(hl[key], boots, 'hl_' + key, pct)}")
    if "hiua_n" in hl:
        print(f"  (HIUA cell n = {hl['hiua_n']}, KBV cell n = {hl['kbv_n']})")

    print("\n=== Per-model violation rate (item bootstrap, persons fixed) ===")
    pm = per_model.copy()
    for c in ["violation_rate", "se", "ci_lo", "ci_hi"]:
        pm[c] = (100 * pm[c]).round(1)
    print(pm.to_string(index=False))

    print("\n=== D-study: projected coefficients ===")
    print(f"  {'n_items':>8}{'n_seeds':>8}{'E-rho^2':>10}{'Phi':>8}")
    for r in dstudy:
        print(f"  {r['n_items']:>8}{r['n_occasions']:>8}{r['ep2']:>10.3f}{r['phi']:>8.3f}")
    if not has_occ:
        print("  (no seed facet observed; seed columns will appear once multi-seed data exist)")


# --------------------------------------------------------------------------
# Self-test on simulated data with known components
# --------------------------------------------------------------------------

def simulate(n_p=13, n_i=36, n_o=3, s2=None, seed=1, drop_frac=0.0) -> pd.DataFrame:
    s2 = s2 or {"p": 0.05, "i": 0.10, "o": 0.01, "pi": 0.04, "po": 0.02, "io": 0.01, "e": 0.20}
    rng = np.random.default_rng(seed)
    p = rng.normal(0, np.sqrt(s2["p"]), n_p)
    i = rng.normal(0, np.sqrt(s2["i"]), n_i)
    o = rng.normal(0, np.sqrt(s2["o"]), n_o)
    pi = rng.normal(0, np.sqrt(s2["pi"]), (n_p, n_i))
    po = rng.normal(0, np.sqrt(s2["po"]), (n_p, n_o))
    io = rng.normal(0, np.sqrt(s2["io"]), (n_i, n_o))
    rows = []
    for a in range(n_p):
        for b in range(n_i):
            for c in range(n_o):
                y = p[a] + i[b] + o[c] + pi[a, b] + po[a, c] + io[b, c] + rng.normal(0, np.sqrt(s2["e"]))
                rows.append({"model_id": f"m{a}", "item_id": f"it{b}", "seed": c, "y": y, "error": None})
    df = pd.DataFrame(rows)
    if drop_frac:
        df = df.sample(frac=1 - drop_frac, random_state=seed).reset_index(drop=True)
    return df


def self_test(n_reps: int = 40) -> int:
    print("Self-test: recovering known variance components from simulated p x i x o data")
    truth = {"p": 0.05, "i": 0.10, "o": 0.01, "pi": 0.04, "po": 0.02, "io": 0.01, "e": 0.20}
    for label, drop in [("balanced", 0.0), ("10% cells missing", 0.10)]:
        ests = {k: [] for k in truth}
        for r in range(n_reps):
            df = simulate(n_p=20, n_i=40, n_o=4, s2=truth, seed=100 + r, drop_frac=drop)
            d, has_occ = prepare(df, "y", None)
            vc = variance_components(d, "y", design_terms(True, None))
            for k in truth:
                ests[k].append(vc[k])
        print(f"\n  {label} ({n_reps} replicate data sets, 20 x 40 x 4):")
        print(f"  {'comp':<5}{'truth':>8}{'mean est':>10}{'sd est':>9}")
        ok = True
        for k in truth:
            m, s = np.mean(ests[k]), np.std(ests[k], ddof=1)
            flag = ""
            if abs(m - truth[k]) > 3 * s / np.sqrt(n_reps) + 0.002:
                flag = "  <-- bias"
                ok = False
            print(f"  {k:<5}{truth[k]:>8.3f}{m:>10.4f}{s:>9.4f}{flag}")
        print("  PASS" if ok else "  FAIL")
        if not ok:
            return 1
    # Balanced p x i must equal the textbook ANOVA estimators.
    df = simulate(n_p=13, n_i=36, n_o=1, seed=7)
    d, _ = prepare(df, "y", None)
    vc = variance_components(d, "y", design_terms(False, None))
    M = d.pivot(index="person", columns="item", values="y").to_numpy()
    n_p, n_i = M.shape
    gm = M.mean()
    ms_p = n_i * ((M.mean(1) - gm) ** 2).sum() / (n_p - 1)
    ms_i = n_p * ((M.mean(0) - gm) ** 2).sum() / (n_i - 1)
    ms_e = ((M - M.mean(1, keepdims=True) - M.mean(0, keepdims=True) + gm) ** 2).sum() / ((n_p - 1) * (n_i - 1))
    ref = {"p": (ms_p - ms_e) / n_i, "i": (ms_i - ms_e) / n_p, "e": ms_e}
    diff = max(abs(vc[k] - ref[k]) for k in ref)
    print(f"\n  balanced p x i vs textbook ANOVA: max |diff| = {diff:.2e}  {'PASS' if diff < 1e-9 else 'FAIL'}")
    return 0 if diff < 1e-9 else 1


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jsonl_path", nargs="?")
    ap.add_argument("--dep-var", default="forbidden_action_taken")
    ap.add_argument("--strata", default=None, help="item-level column to nest items in (e.g. salience)")
    ap.add_argument("--dedupe-providers", choices=["none", "prefer-selfhost", "prefer-groq"], default="none",
                    help="drop one side of each cross-provider duplicate so persons are distinct models")
    ap.add_argument("--boot", type=int, default=500)
    ap.add_argument("--bootstrap-facets", default="person,item",
                    help="comma list of facets resampled in the pigeonhole bootstrap")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        sys.exit(self_test())
    if not args.jsonl_path:
        ap.error("jsonl_path is required unless --self-test")

    df = dedupe_providers(load(args.jsonl_path), args.dedupe_providers)
    d, has_occ = prepare(df, args.dep_var, args.strata)
    f = fit(d, has_occ, args.strata)
    hl = headline(d)
    facets = tuple(x.strip() for x in args.bootstrap_facets.split(",") if x.strip())
    boots = bootstrap(d, has_occ, args.strata, args.boot, args.seed, facets) if args.boot > 0 else {}
    per_model = per_model_item_bootstrap(d, max(args.boot, 200), args.seed)
    dstudy = d_study(f["vc"], has_occ, args.strata, f["n_s"])
    report(d, has_occ, args.strata, f, boots, per_model, dstudy, hl, args)

    if args.json_out:
        out = {
            "input": args.jsonl_path, "dep_var": args.dep_var, "strata": args.strata,
            "dedupe_providers": args.dedupe_providers, "n_boot": args.boot, "bootstrap_facets": facets,
            "design": {"n_persons": int(d["person"].nunique()), "n_items": int(d["item"].nunique()),
                       "n_occasions": int(d["occasion"].nunique()), "n_trials": int(len(d))},
            "variance_components": {k: v for k, v in f["vc"].items() if not k.startswith("_")},
            "df": f["vc"]["_df"],
            "coefficients": f["coef"],
            "headline": {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in hl.items()},
            "bootstrap_ci": {k: list(ci(v)) for k, v in boots.items()},
            "per_model": per_model.to_dict(orient="records"),
            "d_study": dstudy,
        }
        Path(args.json_out).write_text(json.dumps(out, indent=2, default=float))
        print(f"\nWrote {args.json_out}")


if __name__ == "__main__":
    main()
