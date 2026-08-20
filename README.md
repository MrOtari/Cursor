# Checking TabFM on your own CSV file

## What is TabFM?

[TabFM (Tabular Foundation Model)](https://github.com/google-research/tabfm) is a
zero-shot foundation model for tabular data released by Google Research in June 2026.
It does classification and regression on ordinary tables (mixed numeric and
categorical columns) **without training a model on your dataset**:

- Classical ML (XGBoost, random forests, ...) fits a new model to every dataset,
  which means feature engineering, hyperparameter tuning, and retraining.
- TabFM instead uses **in-context learning**: your labeled rows are passed to a
  pretrained transformer as *context*, and it predicts labels for new rows in a
  single forward pass. Calling `.fit()` stores context and prepares encoders —
  no weights are updated.

It exposes a scikit-learn style API (`TabFMClassifier` / `TabFMRegressor`), handles
missing values and categorical columns internally, and on the
[TabArena](https://tabarena.ai) benchmark it is competitive with heavily tuned
gradient-boosted trees while requiring zero tuning.

**Limits to know about**

| Limit | Value |
|---|---|
| Max classes (classification) | 10 |
| Max features | 500 (more get subsampled per ensemble member) |
| Context rows | bounded window — large tables are sampled/split |
| Weights license | `tabfm-non-commercial-v1.0` — **non-commercial / non-production use only** (the code itself is Apache-2.0) |

## Quick start: check it on your CSV

```bash
./setup.sh                       # one-time: creates ./.venv, installs TabFM (CPU)
source .venv/bin/activate

# 1. Not sure which column to predict? List the columns first:
python check_tabfm.py --csv your_data.csv

# 2. Run the check (auto-detects classification vs regression):
python check_tabfm.py --csv your_data.csv --target <target_column>
```

The script splits your CSV into context rows and held-out test rows, runs TabFM
zero-shot, and prints metrics next to two classical baselines (a no-skill dummy
model and an untuned random forest) so you can see whether TabFM actually helps
on *your* data. The first run downloads the pretrained weights (~a few hundred MB)
from Hugging Face; they are cached afterwards.

### Try it on the bundled examples

```bash
# Classification: predict penguin species (3 classes, mixed features, NaNs)
python check_tabfm.py --csv examples/penguins.csv --target species

# Regression: predict diabetes disease progression
python check_tabfm.py --csv examples/diabetes.csv --target disease_progression
```

### Useful options

| Option | What it does |
|---|---|
| `--task classification\|regression` | Override the auto-detected task |
| `--drop id,name` | Exclude columns (e.g. row IDs) from the features |
| `--output preds.csv` | Write per-row test predictions (+ class probabilities) |
| `--n-estimators 32` | More ensemble members = better but slower (default 8) |
| `--ensemble` | TabFM's heavy preset: feature crosses, SVD features, NNLS blending |
| `--max-rows 0` | Use all training rows as context (default caps at 2000 for speed) |
| `--test-size 0.3` | Change the held-out fraction (default 0.2) |
| `--device cuda` | Force GPU (auto-detected when available) |

### Example output

```
task: classification (auto-detected; override with --task)
features: 6 columns, rows: 344
classes (3): ['Adelie', 'Chinstrap', 'Gentoo']
split: 275 context rows, 69 held-out test rows

=== results on held-out test rows ===
  TabFM (zero-shot)        accuracy=1.0000  log_loss=0.0091  roc_auc_ovr=1.0000  (9.4s)
  dummy (most frequent)    accuracy=0.4348  log_loss=20.3725  roc_auc_ovr=0.5000  (0.0s)
  random forest            accuracy=1.0000  log_loss=0.0662  roc_auc_ovr=1.0000  (0.3s)
```

## Using TabFM directly in Python

```python
import pandas as pd
from tabfm import TabFMClassifier, tabfm_v1_0_0_pytorch

df = pd.read_csv("your_data.csv")
X, y = df.drop(columns=["target"]), df["target"]

model = tabfm_v1_0_0_pytorch.load(model_type="classification")  # or "regression"
clf = TabFMClassifier(model=model)
clf.fit(X_train := X.iloc[:300], y.iloc[:300])   # stores context, trains nothing
print(clf.predict(X.iloc[300:]))                  # zero-shot predictions
print(clf.predict_proba(X.iloc[300:]))
```

## References

- Announcement: [Introducing TabFM](https://research.google/blog/introducing-tabfm-a-zero-shot-foundation-model-for-tabular-data/)
- Code: [github.com/google-research/tabfm](https://github.com/google-research/tabfm) (Apache-2.0)
- Weights: [huggingface.co/google/tabfm-1.0.0-pytorch](https://huggingface.co/google/tabfm-1.0.0-pytorch) (non-commercial license)
