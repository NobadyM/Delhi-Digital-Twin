"""Train CPCB One-Class SVM and LSTM-AE pilot models.

Usage:
  python scripts/train_cpcb_models.py --workbook path/to/workbook.xlsx
Artifacts are experimental only; this script never writes to the production model path.
"""
import argparse, json, random
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

FEATURES = ["PM2.5", "PM10", "NO2", "CO", "OZONE"]
SEQ_LEN = 24
SEED = 42


class LSTMAutoencoder(nn.Module):
    def __init__(self, hidden=32):
        super().__init__()
        self.encoder = nn.LSTM(len(FEATURES), hidden, batch_first=True)
        self.decoder = nn.LSTM(hidden, hidden, batch_first=True)
        self.output = nn.Linear(hidden, len(FEATURES))

    def forward(self, x):
        _, (hidden, _) = self.encoder(x)
        repeated = hidden[-1].unsqueeze(1).repeat(1, x.size(1), 1)
        decoded, _ = self.decoder(repeated)
        return self.output(decoded)


def build_sequences(frame, scaler):
    """Never bridge a station boundary or missing hourly timestamp."""
    windows = []
    for _, group in frame.groupby(["City", "Station"], sort=False):
        group = group.sort_values("timestamp").reset_index(drop=True)
        run_id = group.timestamp.diff().ne(pd.Timedelta(hours=1)).cumsum()
        for _, run in group.groupby(run_id, sort=False):
            values = scaler.transform(run[FEATURES].to_numpy(dtype=np.float32))
            if len(values) >= SEQ_LEN:
                view = np.lib.stride_tricks.sliding_window_view(
                    values, window_shape=SEQ_LEN, axis=0
                ).transpose(0, 2, 1)
                windows.append(view.astype(np.float32, copy=False))
    if not windows:
        return np.empty((0, SEQ_LEN, len(FEATURES)), dtype=np.float32)
    return np.concatenate(windows)


def temporal_split(frame, train=.70, validation=.15):
    result = {"train": [], "validation": [], "test": []}
    for _, group in frame.groupby(["City", "Station"], sort=False):
        group = group.sort_values("timestamp").reset_index(drop=True)
        a, b = int(len(group)*train), int(len(group)*(train+validation))
        if a < SEQ_LEN or b-a < SEQ_LEN or len(group)-b < SEQ_LEN:
            continue
        result["train"].append(group.iloc[:a])
        result["validation"].append(group.iloc[a:b])
        result["test"].append(group.iloc[b:])
    return {key: pd.concat(value, ignore_index=True) for key, value in result.items()}


def fit_ae(train_x, validation_x, epochs):
    torch.manual_seed(SEED)
    model = LSTMAutoencoder()
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    loss_fn = nn.MSELoss()
    loader = DataLoader(TensorDataset(torch.from_numpy(train_x)), batch_size=256, shuffle=True)
    for _ in range(epochs):
        model.train()
        for (batch,) in loader:
            optimizer.zero_grad()
            loss = loss_fn(model(batch), batch)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
    return model, score_ae(model, validation_x)


def score_ae(model, values):
    model.eval()
    scores = []
    with torch.no_grad():
        for start in range(0, len(values), 512):
            batch = torch.from_numpy(values[start:start+512])
            scores.extend(torch.mean((model(batch)-batch)**2, dim=(1,2)).numpy())
    return np.asarray(scores, dtype=float)


def split_train_validation(frame):
    train_parts, val_parts = [], []
    for _, group in frame.groupby(["City", "Station"], sort=False):
        group = group.sort_values("timestamp").reset_index(drop=True)
        cut = int(len(group)*.85)
        if cut >= SEQ_LEN and len(group)-cut >= SEQ_LEN:
            train_parts.append(group.iloc[:cut])
            val_parts.append(group.iloc[cut:])
    if not train_parts or not val_parts:
        raise RuntimeError("Insufficient station history for leave-one-city-out training/validation")
    return pd.concat(train_parts, ignore_index=True), pd.concat(val_parts, ignore_index=True)


def fit_ocsvm(frame, max_samples):
    """Fit RBF One-Class SVM on a deterministic training-only sample for bounded runtime."""
    sample = frame[FEATURES]
    if len(sample) > max_samples:
        sample = sample.sample(n=max_samples, random_state=SEED)
    pipeline = Pipeline([
        ("scaler", StandardScaler()),
        ("model", OneClassSVM(kernel="rbf", gamma="scale", nu=.01, cache_size=1024))
    ]).fit(sample)
    return pipeline, int(len(sample))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workbook", required=True)
    parser.add_argument("--output-dir", default="artifacts/baramati_cpcb_pilot")
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--ocsvm-max-train-samples", type=int, default=8000,
                        help="Deterministic cap for RBF One-Class SVM training rows")
    args = parser.parse_args()
    if args.epochs < 1 or args.ocsvm_max_train_samples < 100:
        parser.error("--epochs must be positive and --ocsvm-max-train-samples at least 100")
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    torch.set_num_threads(4)

    raw = pd.read_excel(args.workbook, sheet_name="Hourly_Model_Input", parse_dates=["timestamp"])
    required = FEATURES + ["City", "Station", "timestamp", "model_features_complete"]
    missing = sorted(set(required)-set(raw.columns))
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    data = raw.loc[raw.model_features_complete.fillna(False)].copy()
    data[FEATURES] = data[FEATURES].apply(pd.to_numeric, errors="coerce")
    data = data.replace([np.inf, -np.inf], np.nan).dropna(subset=required[:-1])
    data = data.loc[(data[FEATURES] >= 0).all(axis=1)].sort_values(["City","Station","timestamp"])
    if data.duplicated(["City", "Station", "timestamp"]).any():
        raise ValueError("Duplicate City/Station/timestamp rows found; resolve duplicates before training")
    if data.empty:
        raise ValueError("No complete, valid hourly rows remain after preprocessing")
    parts = temporal_split(data)

    # Final chronological holdout experiment.
    scaler = StandardScaler().fit(parts["train"][FEATURES])
    train_seq = build_sequences(parts["train"], scaler)
    val_seq = build_sequences(parts["validation"], scaler)
    test_seq = build_sequences(parts["test"], scaler)
    if min(map(len, (train_seq, val_seq, test_seq))) == 0:
        raise RuntimeError("Insufficient uninterrupted 24-hour sequences in a split")

    ocsvm, ocsvm_train_rows = fit_ocsvm(parts["train"], args.ocsvm_max_train_samples)
    oc_val = ocsvm.decision_function(parts["validation"][FEATURES]).ravel()
    oc_test = ocsvm.decision_function(parts["test"][FEATURES]).ravel()
    oc_threshold = float(np.quantile(oc_val, .01))

    ae, ae_val = fit_ae(train_seq, val_seq, args.epochs)
    ae_test = score_ae(ae, test_seq)
    ae_threshold = float(np.quantile(ae_val, .99))

    # Leave-one-city-out transfer diagnostic. The held-out city is never fitted.
    city_folds = {}
    for city in sorted(data.City.unique()):
        source, target = data[data.City != city], data[data.City == city]
        fold_train, fold_val = split_train_validation(source)
        fold_scaler = StandardScaler().fit(fold_train[FEATURES])
        fold_ocsvm, fold_ocsvm_train_rows = fit_ocsvm(fold_train, args.ocsvm_max_train_samples)
        oc_val_scores = fold_ocsvm.decision_function(fold_val[FEATURES]).ravel()
        oc_target_scores = fold_ocsvm.decision_function(target[FEATURES]).ravel()
        fold_ae, fold_ae_val = fit_ae(
            build_sequences(fold_train, fold_scaler),
            build_sequences(fold_val, fold_scaler),
            max(3, args.epochs//2)
        )
        target_ae = score_ae(fold_ae, build_sequences(target, fold_scaler))
        city_folds[city] = {
            "heldout_rows": int(len(target)),
            "ocsvm_training_rows": fold_ocsvm_train_rows,
            "ocsvm_flagged_fraction": float(np.mean(oc_target_scores < np.quantile(oc_val_scores,.01))),
            "lstm_ae_flagged_fraction": float(np.mean(target_ae > np.quantile(fold_ae_val,.99))),
            "lstm_ae_windows": int(len(target_ae))
        }

    output = Path(args.output_dir); output.mkdir(parents=True, exist_ok=True)
    joblib.dump(ocsvm, output/"one_class_svm_pipeline.joblib")
    torch.save({
        "state_dict": ae.state_dict(), "features": FEATURES, "sequence_length": SEQ_LEN,
        "hidden_size": 32, "scaler_mean": scaler.mean_.tolist(),
        "scaler_scale": scaler.scale_.tolist(), "threshold": ae_threshold
    }, output/"lstm_autoencoder.pt")
    report = {
        "features": FEATURES, "sequence_length_hours": SEQ_LEN,
        "source_hourly_rows": int(len(raw)), "complete_rows": int(len(data)),
        "cities": sorted(data.City.unique().tolist()), "stations": int(data.Station.nunique()),
        "time_range": [str(data.timestamp.min()), str(data.timestamp.max())],
        "split_rows": {key:int(len(value)) for key,value in parts.items()},
        "sequence_counts": {"train":len(train_seq),"validation":len(val_seq),"test":len(test_seq)},
        "one_class_svm": {"validation_p01_threshold":oc_threshold,
            "training_rows":ocsvm_train_rows,
            "training_row_cap":args.ocsvm_max_train_samples,
            "test_flagged_fraction":float(np.mean(oc_test < oc_threshold))},
        "lstm_autoencoder": {"epochs":args.epochs,"validation_p99_threshold":ae_threshold,
            "test_flagged_fraction":float(np.mean(ae_test > ae_threshold))},
        "leave_one_city_out": city_folds,
        "evaluation_warning":"Unlabelled flagged fractions are not accuracy, precision, recall or F1.",
        "baramati_warning":"Baramati has no historical ground-truth labels; production alerts remain disabled.",
        "seed":SEED
    }
    (output/"training_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
