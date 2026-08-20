#!/usr/bin/env python3
"""Check Google's TabFM (Tabular Foundation Model) on your own CSV file.

TabFM is a zero-shot foundation model for tabular data: instead of training a
model on your dataset, it reads your training rows as *context* (in-context
learning) and predicts labels for new rows in a single forward pass.

This script:
  1. Loads a CSV file and a target column you want to predict.
  2. Auto-detects the task (classification vs. regression).
  3. Splits the data into a context ("train") set and a held-out test set.
  4. Runs TabFM zero-shot and reports metrics on the held-out rows.
  5. Compares against two classical baselines (dummy + random forest) so you
     can judge whether TabFM is actually adding value on YOUR data.

Usage:
    python check_tabfm.py --csv your_data.csv                 # list columns
    python check_tabfm.py --csv your_data.csv --target price  # run the check

See README.md for setup instructions and TabFM's limits (10 classes max,
500 features, non-commercial pretrained weights).
"""

from __future__ import annotations

import argparse
import sys
import time

import numpy as np
import pandas as pd

# TabFM's hard architectural limit for classification.
MAX_CLASSES = 10
# Heuristic: numeric targets with few unique integer values are likely labels.
CLASSIFICATION_CARDINALITY_GUESS = 10


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser(
      description="Evaluate TabFM zero-shot on a CSV file.",
      formatter_class=argparse.ArgumentDefaultsHelpFormatter,
  )
  parser.add_argument("--csv", required=True, help="Path to the CSV file.")
  parser.add_argument(
      "--target",
      help="Name of the column to predict. Omit to list available columns.",
  )
  parser.add_argument(
      "--task",
      choices=["auto", "classification", "regression"],
      default="auto",
      help="Prediction task. 'auto' infers it from the target column.",
  )
  parser.add_argument(
      "--drop",
      default="",
      help="Comma-separated columns to exclude (e.g. row IDs: --drop id,name).",
  )
  parser.add_argument(
      "--sep",
      default=None,
      help="CSV delimiter. Auto-detected when omitted.",
  )
  parser.add_argument(
      "--test-size",
      type=float,
      default=0.2,
      help="Fraction of rows held out for evaluation.",
  )
  parser.add_argument(
      "--max-rows",
      type=int,
      default=2000,
      help="Cap on context (training) rows for speed; 0 disables the cap. "
      "TabFM reads training rows as context, so more rows = slower inference.",
  )
  parser.add_argument(
      "--n-estimators",
      type=int,
      default=8,
      help="TabFM ensemble members. 8 is a fast CPU-friendly setting; the "
      "library default is 32 (slower, slightly better).",
  )
  parser.add_argument(
      "--ensemble",
      action="store_true",
      help="Use the heavier TabFM .ensemble() preset (feature crosses, SVD "
      "features, NNLS blending). Slower but strongest results.",
  )
  parser.add_argument(
      "--device",
      default=None,
      help="Torch device ('cpu' or 'cuda'). Auto-detected when omitted.",
  )
  parser.add_argument(
      "--skip-baselines",
      action="store_true",
      help="Skip the dummy and random-forest baseline comparison.",
  )
  parser.add_argument(
      "--output",
      help="Optional path to write per-row test predictions as CSV.",
  )
  parser.add_argument("--seed", type=int, default=42, help="Random seed.")
  return parser.parse_args()


def load_csv(path: str, sep: str | None) -> pd.DataFrame:
  read_kwargs = {"sep": sep} if sep else {"sep": None, "engine": "python"}
  try:
    df = pd.read_csv(path, **read_kwargs)
  except Exception as exc:  # noqa: BLE001 - surface a friendly message
    sys.exit(f"error: could not read '{path}': {exc}")
  if df.empty:
    sys.exit(f"error: '{path}' contains no rows.")
  return df


def describe_columns(df: pd.DataFrame) -> None:
  print(f"\nThe file has {len(df)} rows and {len(df.columns)} columns:\n")
  header = f"  {'column':<30} {'dtype':<12} {'unique':>7} {'missing':>8}  task if used as target"
  print(header)
  print("  " + "-" * (len(header) - 2))
  for col in df.columns:
    series = df[col]
    task = infer_task(series)
    print(
        f"  {col:<30} {str(series.dtype):<12} {series.nunique():>7}"
        f" {int(series.isna().sum()):>8}  {task}"
    )
  print(
      "\nRe-run with --target <column> to evaluate TabFM predicting that"
      " column."
  )


def infer_task(target: pd.Series) -> str:
  """Guesses classification vs. regression from the target column."""
  if pd.api.types.is_bool_dtype(target):
    return "classification"
  if not pd.api.types.is_numeric_dtype(target):
    # Strings, categories, datetimes, ... anything non-numeric.
    return "classification"
  values = target.dropna()
  if values.empty:
    return "regression"
  is_integer_like = bool(np.all(np.mod(values.to_numpy(), 1) == 0))
  if is_integer_like and values.nunique() <= CLASSIFICATION_CARDINALITY_GUESS:
    return "classification"
  return "regression"


def make_split(
    X: pd.DataFrame,
    y: pd.Series,
    task: str,
    test_size: float,
    seed: int,
):
  from sklearn.model_selection import train_test_split

  stratify = y if task == "classification" else None
  try:
    return train_test_split(
        X, y, test_size=test_size, random_state=seed, stratify=stratify
    )
  except ValueError:
    # Stratification fails when a class has < 2 members; fall back.
    return train_test_split(X, y, test_size=test_size, random_state=seed)


def classification_metrics(y_true, y_pred, proba, classes) -> dict:
  from sklearn.metrics import accuracy_score, log_loss, roc_auc_score

  metrics = {"accuracy": accuracy_score(y_true, y_pred)}
  if proba is not None:
    try:
      metrics["log_loss"] = log_loss(y_true, proba, labels=classes)
    except ValueError:
      pass
    try:
      if len(classes) == 2:
        pos_idx = list(classes).index(classes[1])
        metrics["roc_auc"] = roc_auc_score(
            (np.asarray(y_true) == classes[1]).astype(int), proba[:, pos_idx]
        )
      else:
        metrics["roc_auc_ovr"] = roc_auc_score(
            y_true, proba, multi_class="ovr", labels=classes
        )
    except ValueError:
      pass  # e.g. a class missing from the test split
  return metrics


def regression_metrics(y_true, y_pred) -> dict:
  from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

  return {
      "rmse": float(np.sqrt(mean_squared_error(y_true, y_pred))),
      "mae": mean_absolute_error(y_true, y_pred),
      "r2": r2_score(y_true, y_pred),
  }


def print_metrics(name: str, metrics: dict, seconds: float | None) -> None:
  parts = [f"{key}={value:.4f}" for key, value in metrics.items()]
  timing = f"  ({seconds:.1f}s)" if seconds is not None else ""
  print(f"  {name:<24} {'  '.join(parts)}{timing}")


def run_baselines(task, X_train, y_train, X_test, y_test, classes, seed):
  """Classical references: a no-skill dummy and a tuned-free random forest."""
  from sklearn.compose import ColumnTransformer
  from sklearn.dummy import DummyClassifier, DummyRegressor
  from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
  from sklearn.impute import SimpleImputer
  from sklearn.pipeline import Pipeline
  from sklearn.preprocessing import OrdinalEncoder

  numeric_cols = X_train.select_dtypes(include=[np.number]).columns.tolist()
  other_cols = [c for c in X_train.columns if c not in numeric_cols]
  preprocess = ColumnTransformer(
      [
          ("num", SimpleImputer(strategy="median"), numeric_cols),
          (
              "cat",
              Pipeline(
                  [
                      (
                          "encode",
                          OrdinalEncoder(
                              handle_unknown="use_encoded_value",
                              unknown_value=-1,
                              encoded_missing_value=-1,
                          ),
                      ),
                  ]
              ),
              other_cols,
          ),
      ]
  )

  if task == "classification":
    models = {
        "dummy (most frequent)": DummyClassifier(strategy="most_frequent"),
        "random forest": Pipeline(
            [
                ("prep", preprocess),
                (
                    "rf",
                    RandomForestClassifier(n_estimators=300, random_state=seed),
                ),
            ]
        ),
    }
  else:
    models = {
        "dummy (mean)": DummyRegressor(strategy="mean"),
        "random forest": Pipeline(
            [
                ("prep", preprocess),
                (
                    "rf",
                    RandomForestRegressor(n_estimators=300, random_state=seed),
                ),
            ]
        ),
    }

  for name, model in models.items():
    start = time.time()
    model.fit(X_train, y_train)
    y_pred = model.predict(X_test)
    if task == "classification":
      proba = model.predict_proba(X_test) if hasattr(model, "predict_proba") else None
      metrics = classification_metrics(y_test, y_pred, proba, classes)
    else:
      metrics = regression_metrics(y_test, y_pred)
    print_metrics(name, metrics, time.time() - start)


def main() -> None:
  args = parse_args()

  df = load_csv(args.csv, args.sep)

  if not args.target:
    describe_columns(df)
    return

  if args.target not in df.columns:
    print(f"error: target column '{args.target}' not found in the CSV.")
    describe_columns(df)
    sys.exit(1)

  drop_cols = [c.strip() for c in args.drop.split(",") if c.strip()]
  missing_drops = [c for c in drop_cols if c not in df.columns]
  if missing_drops:
    sys.exit(f"error: --drop column(s) not found: {', '.join(missing_drops)}")

  # Rows without a target value can't be used for supervised evaluation.
  n_before = len(df)
  df = df.dropna(subset=[args.target]).reset_index(drop=True)
  if len(df) < n_before:
    print(f"note: dropped {n_before - len(df)} rows with missing target.")
  if len(df) < 10:
    sys.exit("error: need at least 10 rows with a target value.")

  y = df[args.target]
  X = df.drop(columns=[args.target] + drop_cols)
  if X.shape[1] == 0:
    sys.exit("error: no feature columns left after dropping the target.")

  task = args.task if args.task != "auto" else infer_task(y)
  print(f"\ntask: {task}" + (" (auto-detected; override with --task)" if args.task == "auto" else ""))
  print(f"features: {X.shape[1]} columns, rows: {len(df)}")

  if task == "classification":
    n_classes = y.nunique()
    if n_classes > MAX_CLASSES:
      sys.exit(
          f"error: target has {n_classes} classes but TabFM supports at most"
          f" {MAX_CLASSES}. If this is actually a numeric target, re-run with"
          " --task regression."
      )
    print(f"classes ({n_classes}): {sorted(map(str, y.unique()))}")
  if X.shape[1] > 500:
    print(
        "note: more than 500 feature columns; TabFM will subsample features"
        " per ensemble member (max_num_features=500)."
    )

  X_train, X_test, y_train, y_test = make_split(
      X, y, task, args.test_size, args.seed
  )

  if args.max_rows and len(X_train) > args.max_rows:
    print(
        f"note: sampling {args.max_rows} of {len(X_train)} training rows as"
        " TabFM context for speed (use --max-rows 0 to disable)."
    )
    sampled = X_train.sample(n=args.max_rows, random_state=args.seed).index
    X_train, y_train = X_train.loc[sampled], y_train.loc[sampled]

  print(f"split: {len(X_train)} context rows, {len(X_test)} held-out test rows")

  # Import torch/tabfm late so --help and column listing stay instant.
  import torch
  from tabfm import TabFMClassifier, TabFMRegressor, tabfm_v1_0_0_pytorch

  device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
  model_type = "classification" if task == "classification" else "regression"
  print(f"\nloading TabFM v1.0.0 {model_type} weights (device={device})...")
  print("(first run downloads ~weights from Hugging Face; cached afterwards)")
  start = time.time()
  model = tabfm_v1_0_0_pytorch.load(model_type=model_type, device=device)
  print(f"model ready in {time.time() - start:.1f}s")

  estimator_cls = TabFMClassifier if task == "classification" else TabFMRegressor
  if args.ensemble:
    estimator = estimator_cls.ensemble(
        model, n_estimators=args.n_estimators, random_state=args.seed
    )
  else:
    estimator = estimator_cls(
        model, n_estimators=args.n_estimators, random_state=args.seed
    )

  print(
      f"\nrunning TabFM zero-shot (n_estimators={args.n_estimators},"
      f" ensemble_preset={args.ensemble})..."
  )
  start = time.time()
  estimator.fit(X_train, y_train)  # stores context; no weight updates happen
  y_pred = estimator.predict(X_test)
  proba = estimator.predict_proba(X_test) if task == "classification" else None
  tabfm_seconds = time.time() - start

  classes = list(estimator.classes_) if task == "classification" else None
  print("\n=== results on held-out test rows ===")
  if task == "classification":
    tabfm_metrics = classification_metrics(y_test, y_pred, proba, classes)
  else:
    tabfm_metrics = regression_metrics(y_test, y_pred)
  print_metrics("TabFM (zero-shot)", tabfm_metrics, tabfm_seconds)

  if not args.skip_baselines:
    run_baselines(task, X_train, y_train, X_test, y_test, classes, args.seed)

  if args.output:
    out = X_test.copy()
    out[f"{args.target}__true"] = y_test.values
    out[f"{args.target}__tabfm_pred"] = y_pred
    if proba is not None:
      for idx, cls in enumerate(classes):
        out[f"proba__{cls}"] = proba[:, idx]
    out.to_csv(args.output, index=False)
    print(f"\nwrote per-row predictions to {args.output}")

  print(
      "\nreminder: the pretrained TabFM weights are licensed for"
      " non-commercial, non-production use only (tabfm-non-commercial-v1.0)."
  )


if __name__ == "__main__":
  main()
