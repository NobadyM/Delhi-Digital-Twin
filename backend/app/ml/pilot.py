"""Experimental CPCB pilot inference kept separate from production anomaly alerts."""
import json
import logging
import os
from pathlib import Path
from typing import Optional

import joblib
import numpy as np
import pandas as pd

logger = logging.getLogger("baramati_twin.ml.pilot")
FEATURES = ["PM2.5", "PM10", "NO2", "CO", "OZONE"]
SEQ_LEN = 24
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "baramati_cpcb_pilot"


class LSTMAutoencoder:
    """Build the exact pilot network lazily so PyTorch is optional for API startup."""
    @staticmethod
    def build(hidden_size=32):
        import torch
        from torch import nn

        class Network(nn.Module):
            def __init__(self):
                super().__init__()
                self.encoder = nn.LSTM(len(FEATURES), hidden_size, batch_first=True)
                self.decoder = nn.LSTM(hidden_size, hidden_size, batch_first=True)
                self.output = nn.Linear(hidden_size, len(FEATURES))

            def forward(self, x):
                _, (hidden, _) = self.encoder(x)
                repeated = hidden[-1].unsqueeze(1).repeat(1, x.size(1), 1)
                decoded, _ = self.decoder(repeated)
                return self.output(decoded)

        return Network()


class PilotModelManager:
    def __init__(self):
        self.directory = Path(os.getenv("BARAMATI_PILOT_ARTIFACT_DIR", str(DEFAULT_DIR)))
        self._loaded = False
        self._error = None
        self.ocsvm = None
        self.ae = None
        self.scaler_mean = None
        self.scaler_scale = None
        self.ocsvm_threshold = None
        self.ae_threshold = None

    def load(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            svm_path = self.directory / "one_class_svm_pipeline.joblib"
            report_path = self.directory / "training_report.json"
            if not svm_path.is_file() or not report_path.is_file():
                raise FileNotFoundError(
                    f"Pilot artifacts not found in {self.directory}. "
                    "Copy the three trained artifacts into backend/artifacts/baramati_cpcb_pilot."
                )
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if report.get("features") != FEATURES:
                raise ValueError("Pilot report feature order does not match the API contract")
            self.ocsvm = joblib.load(svm_path)
            self.ocsvm_threshold = float(report["one_class_svm"]["validation_p01_threshold"])
            checkpoint_path = self.directory / "lstm_autoencoder.pt"
            if checkpoint_path.is_file():
                try:
                    import torch
                    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
                    if checkpoint.get("features") != FEATURES or checkpoint.get("sequence_length") != SEQ_LEN:
                        raise ValueError("LSTM checkpoint feature order or sequence length mismatch")
                    self.ae = LSTMAutoencoder.build(int(checkpoint.get("hidden_size", 32)))
                    self.ae.load_state_dict(checkpoint["state_dict"])
                    self.ae.eval()
                    self.scaler_mean = np.asarray(checkpoint["scaler_mean"], dtype=np.float32)
                    self.scaler_scale = np.asarray(checkpoint["scaler_scale"], dtype=np.float32)
                    self.ae_threshold = float(checkpoint["threshold"])
                except ImportError:
                    logger.warning("PyTorch is not installed; LSTM pilot scoring is unavailable")
            logger.info("Experimental CPCB pilot artifacts loaded from %s", self.directory)
        except Exception as exc:
            self._error = str(exc)
            logger.warning("Experimental CPCB pilot unavailable: %s", exc)

    def status(self):
        self.load()
        return {
            "mode": "experimental_shadow_only",
            "ocsvm_loaded": self.ocsvm is not None,
            "lstm_autoencoder_loaded": self.ae is not None,
            "lstm_requires_hours": SEQ_LEN,
            "production_alerts_enabled": False,
            "error": self._error,
        }

    def score(self, pollutants, hourly_window=None):
        self.load()
        if self.ocsvm is None:
            raise RuntimeError(self._error or "One-Class SVM pilot is unavailable")
        row = pd.DataFrame([{key: float(pollutants[key]) for key in FEATURES}], columns=FEATURES)
        if not np.isfinite(row.to_numpy()).all() or (row.to_numpy() < 0).any():
            raise ValueError("Pollutant values must be finite and non-negative")
        raw_score = float(self.ocsvm.decision_function(row)[0])
        result = {
            "mode": "experimental_shadow_only",
            "one_class_svm": {
                "decision_score": raw_score,
                "threshold": self.ocsvm_threshold,
                "flagged": bool(raw_score < self.ocsvm_threshold),
            },
            "lstm_autoencoder": {
                "available": self.ae is not None,
                "scored": False,
                "reason": "Provide exactly 24 consecutive hourly observations." if hourly_window is None else None,
            },
            "production_alerts_enabled": False,
            "interpretation": "Unlabelled pilot anomaly flags are screening signals, not verified pollution events.",
        }
        if hourly_window is not None:
            if len(hourly_window) != SEQ_LEN:
                raise ValueError("hourly_window must contain exactly 24 consecutive hourly observations")
            if self.ae is None:
                result["lstm_autoencoder"]["reason"] = "LSTM pilot artifact or PyTorch is unavailable."
            else:
                values = np.asarray(
                    [[float(item[key]) for key in FEATURES] for item in hourly_window],
                    dtype=np.float32,
                )
                if not np.isfinite(values).all() or (values < 0).any():
                    raise ValueError("All hourly pollutant values must be finite and non-negative")
                import torch
                scaled = (values - self.scaler_mean) / np.where(self.scaler_scale == 0, 1, self.scaler_scale)
                tensor = torch.from_numpy(scaled[None, :, :].astype(np.float32))
                with torch.no_grad():
                    reconstruction = self.ae(tensor)
                    error = float(torch.mean((reconstruction - tensor) ** 2).item())
                result["lstm_autoencoder"] = {
                    "available": True,
                    "scored": True,
                    "reconstruction_error": error,
                    "threshold": self.ae_threshold,
                    "flagged": bool(error > self.ae_threshold),
                }
        return result


pilot_model_manager = PilotModelManager()
