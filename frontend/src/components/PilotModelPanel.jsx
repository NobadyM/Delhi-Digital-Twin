import { useEffect, useMemo, useState } from "react";
import { Activity, BrainCircuit, ShieldCheck } from "lucide-react";
import { scorePilot } from "../services/api";

function readNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

export default function PilotModelPanel({ pollutants = {} }) {
  const values = useMemo(() => ({
    "PM2.5": readNumber(pollutants["PM2.5"] ?? pollutants.PM2_5),
    PM10: readNumber(pollutants.PM10),
    NO2: readNumber(pollutants.NO2),
    CO: readNumber(pollutants.CO),
    OZONE: readNumber(pollutants.OZONE ?? pollutants.O3),
  }), [pollutants]);

  const missing = Object.entries(values).filter(([, value]) => value === null).map(([key]) => key);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setResult(null);
    setError(null);
    if (missing.length) return undefined;

    setLoading(true);
    scorePilot(values)
      .then((data) => { if (!cancelled) setResult(data); })
      .catch((err) => { if (!cancelled) setError(err.message || "Pilot scoring unavailable"); })
      .finally(() => { if (!cancelled) setLoading(false); });

    return () => { cancelled = true; };
  }, [values, missing.length]);

  const svm = result?.one_class_svm;
  const lstm = result?.lstm_autoencoder;

  return (
    <section className="pilot-panel" aria-labelledby="pilot-panel-title">
      <div className="pilot-panel-heading">
        <div className="pilot-panel-title-wrap">
          <div className="pilot-panel-icon"><BrainCircuit size={19} /></div>
          <div>
            <h2 id="pilot-panel-title">Experimental ML Pilot</h2>
            <p>Live pollutant snapshot · CPCB-trained pilot models</p>
          </div>
        </div>
        <span className="pilot-mode-badge"><Activity size={12} /> SHADOW MODE</span>
      </div>

      {missing.length > 0 ? (
        <p className="pilot-message">Scoring unavailable: missing pollutant values ({missing.join(", ")}).</p>
      ) : loading ? (
        <p className="pilot-message">Scoring current pollutant snapshot…</p>
      ) : error ? (
        <p className="pilot-message pilot-message-warning">Pilot API unavailable: {error}</p>
      ) : result ? (
        <div className="pilot-results-grid">
          <div className="pilot-result-card">
            <span className="pilot-result-label">ONE-CLASS SVM</span>
            <strong className={svm?.flagged ? "pilot-flagged" : "pilot-clear"}>
              {svm?.flagged ? "Screening signal" : "Not flagged"}
            </strong>
            <span className="pilot-result-detail">
              Score {Number(svm?.decision_score).toFixed(4)} · Threshold {Number(svm?.threshold).toFixed(4)}
            </span>
          </div>
          <div className="pilot-result-card">
            <span className="pilot-result-label">LSTM AUTOENCODER</span>
            <strong>{lstm?.scored ? (lstm?.flagged ? "Screening signal" : "Not flagged") : "Awaiting 24 hours"}</strong>
            <span className="pilot-result-detail">
              {lstm?.scored ? "24-hour sequence evaluated" : (lstm?.reason || "A complete hourly sequence is required")}
            </span>
          </div>
        </div>
      ) : (
        <p className="pilot-message">Waiting for a complete live pollutant snapshot.</p>
      )}

      <div className="pilot-panel-footnote">
        <ShieldCheck size={14} />
        <span>Experimental screening only. Does not create alerts or change production anomaly status.</span>
      </div>
    </section>
  );
}
