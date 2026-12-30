# Q1 COD/RTO Gatekeeper Evaluation Report (`cod_rto_lgbm_v1`)

## 1. Chronological Split & Base RTO Rates
- **Train Rows:** `14,266` (`693` RTOs)
- **Validation Rows:** `3,057` (`160` RTOs, **5.23%** base RTO rate)
- **Test Rows:** `3,057` (`145` RTOs, **4.74%** base RTO rate)
- **Calibrated `FORCE_PREPAID_ONLY` Threshold (Val @ 5.0% FPR target):** `0.055067` (ONNX parity max abs diff: `9.72e-08`)

## 2. Model vs. Non-ML Heuristic Baseline
_Non-ML baseline: lagged customer 90d RTO rate with city-tier prior & train base-rate fallback._

| Split | System | PR-AUC | ROC-AUC | Recall @ Target FPR | Actual FPR | Precision | Brier |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Val | Heuristic Baseline | 0.059168 | 0.501266 | 1.8750% | 1.6224% | 6.0000% | 0.061713 |
| Val | LightGBM -> ONNX | 0.057716 | 0.523523 | 5.0000% | 4.6945% | 5.5556% | 0.049597 |
| Test | Heuristic Baseline | 0.049797 | 0.498307 | 0.6897% | 1.0302% | 3.2258% | 0.054910 |
| Test | LightGBM -> ONNX | 0.062796 | 0.590734 | 6.2069% | 4.0522% | 7.0866% | 0.045094 |

- **Test PR-AUC Lift vs. Heuristic:** `+0.012999`
- **Test Recall @ Target FPR Lift vs. Heuristic:** `+5.5172%`
- **Test Confusion Matrix (Threshold `0.055067`):** `TP=9`, `FP=118`, `FN=136`, `TN=2794`

## 3. Transparent INR Unit-Economics Analysis (Test Split)
Assumptions documented explicitly for merchant P&L sensitivity:
- Reverse-logistics & lockup cost per prevented RTO: `INR 180.00`
- Good-buyer prepaid conversion drop-off (`fp_abandonment_rate`): `35.0%`
- Contribution margin rate (`gross_margin_rate`): `20.0%`
- Average order value among flagged good buyers (FP): `INR 5,208.40`

| Metric | Value |
| :--- | ---: |
| Orders Flagged (`TP + FP`) | 127 (9 TP / 118 FP) |
| Reverse-Logistics Cost Saved (`TP x INR 180`) | INR 1,620.00 |
| False-Positive Prepaid Margin Friction | INR 43,021.37 |
| **Net Test P&L Impact** | **INR -41,401.37** |
| **Break-Even Precision Required** | **66.95%** |

> **Engineering Takeaway:** Because the single-marketplace public dataset exhibits modest behavioral lift (Test ROC-AUC `0.5907`, Precision `7.09%` vs. break-even `66.95%`), hard `FORCE_PREPAID_ONLY` cutoffs are reserved for extreme repeat-RTO/cancellation offenders (Layer 1 guardrails) and verified merchant telemetry pipelines, rather than aggressive checkout blocking on weak signals.
