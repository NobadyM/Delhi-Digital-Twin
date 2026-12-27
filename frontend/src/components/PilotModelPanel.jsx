import { useEffect, useMemo, useState } from "react";
import { Activity, BrainCircuit, ShieldCheck } from "lucide-react";
import { scorePilot } from "../services/api";

function readNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

function getPollutants(pollutants = {}) {
  return {
    "PM2.5": readNumber(pollutants["PM2.5"] ?? pollutants.PM2_5),
    PM10: readNumber(pollutants.PM10),
    NO2: readNumber(pollutants.NO2),
    CO: readNumber(pollutants.CO),
    OZONE: readNumber(pollutants.OZONE ?? pollutants.O3),
  };
}

function StationResult({ station }) {
  const { result, error, missing, loading } = station;
  const svm = result?.one_class_svm;
  const lstm = result?.lstm_autoencoder;

  const score = Number(svm?.decision_score);
  const threshold = Number(svm?.threshold);

  return (
    <article className="pilot-result-card" aria-label={station.name}>
      <div className="pilot-result-label">{station.name}</div>

      {missing?.length > 0 ? (
        <p className="pilot-message">
          Missing values: {missing.join(", ")}
        </p>
      ) : loading ? (
        <p className="pilot-message">Scoring station...</p>
      ) : error ? (
        <p className="pilot-message pilot-message-warning">
          Scoring unavailable: {error}
        </p>
      ) : result ? (
        <>
          <strong className={svm?.flagged ? "pilot-flagged" : "pilot-clear"}>
            {svm?.flagged ? "Screening signal" : "Not flagged"}
          </strong>

          <span className="pilot-result-detail">
            SVM score: {Number.isFinite(score) ? score.toFixed(4) : "N/A"}
            {" · "}
            Threshold: {Number.isFinite(threshold) ? threshold.toFixed(4) : "N/A"}
          </span>

          <div className="pilot-result-detail">
            LSTM: {lstm?.scored
              ? (lstm.flagged ? "Screening signal" : "Not flagged")
              : "Awaiting 24 hours"}
          </div>

          {!lstm?.scored && (
            <span className="pilot-result-detail">
              {lstm?.reason || "A complete 24-hour sequence is required."}
            </span>
          )}
        </>
      ) : (
        <p className="pilot-message">Waiting for station data.</p>
      )}

      <span className="pilot-result-detail">
        Data freshness: {station.freshness || "Unknown"}
      </span>
    </article>
  );
}

export default function PilotModelPanel({ locations = [] }) {
  const stationInputs = useMemo(() => {
    return locations.map((location) => {
      const values = getPollutants(location.pollutants || {});
      const missing = Object.entries(values)
        .filter(([, value]) => value === null)
        .map(([key]) => key);

      return {
        name: location.name,
        values,
        missing,
        freshness: location.freshness_status || "Unknown",
      };
    });
  }, [locations]);

  const [scoredState, setScoredState] = useState({
    key: null,
    items: [],
  });

  const inputKey = JSON.stringify(stationInputs);

  useEffect(() => {
    let cancelled = false;

    const scoreStations = async () => {
      const scored = await Promise.all(
        stationInputs.map(async (station) => {
          if (station.missing.length) {
            return {
              ...station,
              result: null,
              error: null,
              loading: false,
            };
          }

          try {
            const result = await scorePilot(station.values);
            return {
              ...station,
              result,
              error: null,
              loading: false,
            };
          } catch (err) {
            return {
              ...station,
              result: null,
              error: err.message || "Pilot scoring unavailable",
              loading: false,
            };
          }
        })
      );

      if (!cancelled) {
        setScoredState({ key: inputKey, items: scored });
      }
    };

    Promise.resolve().then(scoreStations);

    return () => {
      cancelled = true;
    };
  }, [stationInputs, inputKey]);

  const isScoring = scoredState.key !== inputKey;

  const results = isScoring
    ? stationInputs.map((station) => ({
        ...station,
        result: null,
        error: null,
        loading: station.missing.length === 0,
      }))
    : scoredState.items;
  const flaggedCount = results.filter(
    (station) => station.result?.one_class_svm?.flagged === true
  ).length;

  const successfulCount = results.filter(
    (station) => station.result !== null
  ).length;

  return (
    <section className="pilot-panel" aria-labelledby="pilot-panel-title">
      <div className="pilot-panel-heading">
        <div className="pilot-panel-title-wrap">
          <div className="pilot-panel-icon">
            <BrainCircuit size={19} />
          </div>
          <div>
            <h2 id="pilot-panel-title">Experimental ML Pilot</h2>
            <p>Station-wise live scoring · CPCB-trained pilot models</p>
          </div>
        </div>

        <span className="pilot-mode-badge">
          <Activity size={12} /> SHADOW MODE
        </span>
      </div>

      <div className="pilot-results-grid">
        {results.map((station) => (
          <StationResult key={station.name} station={station} />
        ))}
      </div>

      <div className="pilot-result-detail">
        {successfulCount} of {stationInputs.length} stations scored
        {" · "}
        {flaggedCount} SVM screening signals
        {isScoring ? " · Scoring..." : ""}
      </div>

      <div className="pilot-panel-footnote">
        <ShieldCheck size={14} />
        <span>
          Experimental screening only. Does not create alerts or change
          production anomaly status. LSTM requires 24 consecutive hourly
          observations per station.
        </span>
      </div>
    </section>
  );
}