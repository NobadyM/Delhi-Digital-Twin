# Baramati anomaly detection and live alert policy

## Production behaviour

The CPCB-trained LSTM Autoencoder and One-Class SVM are pilot models only. They are not loaded by the production API and must not generate user-facing alerts until the evaluation gates below pass.

The current live alert path is a conservative, transparent rule screen:

- Only observations with `quality_status=VALID` and `freshness_status=LIVE` are eligible.
- PM2.5 screening threshold: strictly greater than 220 µg/m³.
- PM10 screening threshold: strictly greater than 400 µg/m³.
- A single exceedance sets `anomaly_status=Watch`; it does not create an anomaly event.
- An alert requires the same pollutant to exceed its threshold in two consecutive distinct observations from the same grid point, with the previous observation no more than two hours old.
- Missing, suspicious, delayed, stale, or incomplete readings do not create alerts.
- A confirmed event is labelled `confirmed_particulate_spike` with model version `confirmed_spike_rules_v2`. It is a rule-based screening alert, not an ML prediction and not a CPCB regulatory-compliance determination.

Open-Meteo's current endpoint is hourly. Repeated five-minute ingestion cycles for the same observation timestamp are deduplicated, so they cannot satisfy the two-observation confirmation rule.

## Feature contract for future ML inference

Feature order must remain exactly:

1. PM2.5 (µg/m³)
2. PM10 (µg/m³)
3. NO2 (µg/m³)
4. CO (mg/m³)
5. OZONE (µg/m³)

The Open-Meteo API supplies CO in µg/m³; ingestion normalizes it to mg/m³ before persistence. Do not divide it a second time in the model manager. All five values are required; do not silently replace missing values with zero.

## Gates before ML live alerts can be enabled

1. Reproduce training from the versioned CPCB preprocessing pipeline.
2. Complete leave-one-city-out evaluation (four folds), with scalers fitted on training cities only.
3. Inspect feature-level residuals and station/city score distributions.
4. Freeze thresholds using validation data only; never tune on held-out test data.
5. Run a Baramati shadow period. Report score distributions and data coverage, not accuracy in the absence of labelled Baramati events.
6. Add model-versioned alert persistence, deduplication, cooldown and recovery logic.
7. Enable ML alerts only after review of false-positive behaviour and operational tests.

## Interpretation

Without verified anomaly labels, test flag rates are not accuracy, precision, recall or F1. CPCB historical cities do not include Baramati; live Baramati scoring is an unseen-location generalization check, not a labelled test.
