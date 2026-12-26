# CPCB historical data and anomaly-model audit

## Dataset inspected

Workbook: `Baramati_CPCB_Cleaned_Model_Data_Formatted.xlsx`
Source: CPCB CAAQM Advance Search Data (15-minute average records).
Coverage: 1 June 2026 to 3 December 2026.
Cities: Chandrapur, Mumbai, Nagpur and Pune.
Stations: 12.
Rows: 213,310 at 15-minute resolution; 53,328 hourly rows.

The model input sheet contains 44,135 complete hourly rows (82.76%) for:
`PM2.5, PM10, NO2, CO, OZONE`.

## Feature units and preprocessing contract

- PM2.5, PM10, NO2 and OZONE: µg/m³.
- CO: mg/m³ in CPCB source.
- Open-Meteo carbon_monoxide is µg/m³ and must always be divided by 1,000 before model scaling.
- Hourly means are retained only when at least 3 of 4 expected 15-minute readings exist for each feature.
- Short-gap interpolation is limited to internal gaps of at most two 15-minute readings within a station; no edge extrapolation.
- Missing feature rows are excluded from model fitting; no zero/median imputation is used for the sequence model.
- Sequence windows are 24 hourly records and must not cross station boundaries, split boundaries or missing-hour gaps.
- Scalers are fit only on the training partition.

## Data quality observations

Hourly complete-feature rates vary materially by station:
- Nagpur stations: approximately 91.26%–95.27%.
- Mumbai stations: approximately 66.19%–91.37%.
- Chandrapur stations: approximately 60.43%–84.95%.
- Pune stations: approximately 55.62%–89.49%.

No duplicate `(City, Station, timestamp)` rows were found in the hourly sheet. Hourly timestamps are continuous in the supplied hourly table, but incomplete feature rows create gaps in the usable model series. The model pipeline must split windows at those gaps.

The workbook retains extreme values. Examples in the complete hourly input reach PM2.5 821.36 µg/m³ and PM10 964.22 µg/m³. These are not automatically removed; station-level source validation and instrument plausibility review are required before deciding whether they are true events or data errors.

## Reproducible training command

From the `backend` directory, install the optional ML dependencies and run:

\`\`\`powershell
pip install -r requirements-ml.txt
python scripts/train_cpcb_models.py --workbook "C:\\path\\to\\Baramati_CPCB_Cleaned_Model_Data_Formatted.xlsx" --output-dir artifacts/baramati_cpcb_pilot
\`\`\`

The script writes experimental artifacts and a JSON report to the selected output directory. It does not write to the production model path.

## Initial model experiment (not production validated)

A chronological per-station split was used: 70% train, 15% validation, 15% test. The selected five-feature input was used for both One-Class SVM and a 24-hour LSTM Autoencoder. Validation-only thresholds were applied to the held-out test partition.

- Complete rows: 44,135.
- Train / validation / test rows: 30,890 / 6,620 / 6,625.
- LSTM sequence counts after breaking at missing-hour gaps: 18,635 / 3,688 / 4,420.
- One-Class SVM test flagged fraction: 10.84%.
- LSTM Autoencoder test flagged fraction: 39.05%.

These fractions are not accuracy, precision, recall or F1. The large held-out flagged fractions are a warning of temporal distribution shift / threshold instability, not evidence of successful anomaly detection.

The training-period median to test-period median changes were approximately:
- PM2.5: +286%.
- PM10: +165%.
- NO2: +97%.
- CO: +45%.
- OZONE: +106%.

Leave-one-city-out exploratory folds also produced very low flagged fractions (roughly 0%–0.53% depending on model/city). Without labelled anomaly ground truth, neither the high temporal-test rates nor low cross-city rates establish detection quality.

## Decision and next gates

1. Do not load either pilot model into production alerts.
2. Investigate seasonal/time drift, station heterogeneity and extreme-value provenance.
3. Tune thresholds using time-aware validation and report score distributions / alert rates by station and month.
4. Run live Baramati shadow inference with no user-facing ML alerts.
5. Review candidate events manually and seek local reference/ground-truth observations where possible.
6. Only then decide whether either model is suitable for a clearly labelled decision-support alert.

Baramati is not represented in the historical training cities. Live Baramati is an unseen-location transfer test, not a labelled accuracy test. Do not claim accuracy/recall without labels.
