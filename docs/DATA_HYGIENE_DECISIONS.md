# PaymentProject — Data Hygiene & Resolution Decisions

> Verified across all **38** read-only source files under `data/raw/` (profiled in [data_profile.md](data_profile.md)).
> `data/raw/` is strictly **immutable**; every rule below must be enforced in ETL, feature pipelines, and training code.

---

## 1. NPCI UPI Ecosystem Excel Reports (`data/raw/npci/`, 36 `.xlsx` files, May–Oct 2026)

### Verified Issues
1. **Upstream Duplicate Files (Content-Hash Collisions):**
   - `chargebacks/Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx` is an exact duplicate of `2026-May.xlsx` (`sha256=cc36e740b7d8`, 310 bank rows).
   - `psp_performance/Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx` is numerically identical to `2026-Oct-Payee-PSP-Performance.xlsx` (`sha256=1f97cb203c7f`, 15 rows; differs only in header casing and leading-zero `%` formatting such as `'08.51%'` vs `'8.51%'`).
2. **Cross-Month Schema & Sheet Drift:**
   - `remitter_banks/`: Sep & Oct 2026 added 2 columns (`UDIR Auto Update SR%`, `UDIR Refund SR%`), changing `8 -> 10` columns; `TD%` lacks the space present in `Approved %` and `BD %`.
   - `chargebacks/`: `2026-Jun` renamed columns 4–8 to snake_case (`total_txns_during_the_month`, `cb_ratio`, `chargebacks_received_during_the_month`, `chargebacks_accepted_during_the_month`, `representment_raised_during_the_month`).
   - `traffic_weights/Upi-applications`: `2026-Oct` changed sheet name from `Sheet12` → `Sheet1` and dropped `On-us Transactions` (`Volume (Mn)`, `Value (Cr)`), changing `12 -> 10` columns.
   - `psp_performance/`: Two distinct sub-series coexist in the same folder—`Payee` (`Sheet7`, Title Case: `Payee PSP`, `Approved %`, ...) and `Payer` (`Sheet6`, snake_case: `payer_psp`, `approved_percent`, ...).
   - `traffic_weights/P2p-and-p2m-transactions` & `Upi-applications`: Both use Row 1 banners and two-row merged headers on Rows 2–3.
3. **Banner-vs-Filename Mismatch:**
   - `remitter_banks/Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Aug-Remitter.xlsx` has Row 1 banner `"UPI Remitter Members - Top 50 Members (Jul'26)"` even though its filename is `2026-Aug` and its data rows differ from `Jul`.
4. **Cell-Type, Formatting & Entity Hygiene Drift:**
   - `psp_performance/2026-May-Payee` stores percentages as raw decimal floats (`0.8768`) instead of `'%'` strings (`'87.68%'`) used in Jun–Oct.
   - `remitter_banks/2026-May` stores `Sr. No.` and `Total Volume (In Mn)` as comma-formatted strings (`'6,439.49'`); all 6 `P2p-and-p2m-transactions` files contain 6 comma-formatted strings each (Indian lakh/crore grouping like `'29,82,355.95'`).
   - `'-'` dash placeholders appear in reversal counts (`remitter_banks/May, Jun, Jul, Aug, Oct`).
   - Non-breaking spaces (`\xa0`) appear across `remitter_banks/` and `psp_performance/`; double spaces appear inside entity strings (`chargebacks/May, Oct`, `Upi-applications/Aug`).
   - Entity variant groups across months: `remitter_banks` (`26`), `psp_performance` (`2`), `chargebacks` (`215`), `traffic_weights` (`40`), including `#` footnote suffixes (`PhonePe` vs `PhonePe #`) and casing drift (`State Bank Of India` vs `State Bank of India`, `CheQ #` vs `Cheq`).

### Locked Resolution Rules (ETL)
- **Quarantine duplicates via content-hash check** in ETL (do not delete or alter `data/raw/`): compute normalized row-value SHA-256 (ignoring header casing, `\xa0`, and leading-zero `%` formatting) and quarantine `chargebacks/2026-Oct` and `psp_performance/2026-Oct-Payer` (plus any future collisions) into an explicit quarantine manifest/log.
- **Read first non-empty worksheet dynamically** (never hard-code `Sheet12`/`Sheet7`/`Sheet6`/`Sheet1`).
- **Map headers via canonical alias tables** covering Title Case, snake_case, spacing variants (`TD%`), merged two-row headers, and optional UDIR / On-us columns.
- **Parse `report_month` strictly from filenames** (never from Row 1 title banners).
- **Normalize all rates/percentages to `[0.0, 1.0]` floats**, strip commas from numeric strings (handling both US and Indian digit grouping), map `'-'`/`'--'` placeholders to `NULL` (or documented `0.0` where verified zero), replace `\xa0` with regular spaces, strip trailing `#`/`*` footnote markers, and canonicalize bank/PSP/app names (trim + collapse spaces + consistent alias/case mapping).

---

## 2. PaySim Mobile Money Fraud Dataset (`data/raw/paysim/`, 6,362,620 rows)

### Verified Issues
- **Severe class imbalance:** `8,213` fraud rows out of `6,362,620` (`0.1291%`).
- **4 leaky simulator balance columns:** `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest` encode simulator-side post/pre-transaction balance artifacts that leak fraud labels directly.
- **Legacy rule flag:** `isFlaggedFraud` triggers on only `16` rows, all `16` overlapping `isFraud=1` (tiny recall, rule-based artifact).
- **Zero-amount edge case:** `16` rows have `amount == 0.0` (all `16` have `isFraud=1`).
- **Fraud concentration by `type`:** `100%` of fraud occurs in `TRANSFER` (`4,097` / `532,909` = `0.7688%`) and `CASH_OUT` (`4,116` / `2,237,500` = `0.1840%`); `0` fraud rows occur in `PAYMENT` (`2,151,495`), `CASH_IN` (`1,399,284`), or `DEBIT` (`41,432`).
- **Zero nulls** across all 11 columns; `step` spans `1..743`.

### Locked Resolution Rules (Features & Training)
- **Drop all 4 balance columns (`DROP_LEAKY_BALANCE`) AND `isFlaggedFraud` (`DROP_RULE_FLAG`)** before any model training or evaluation.
- **Treat `nameOrig` and `nameDest` strictly as `ENTITY_ID` keys** for computing time-ordered sliding-window velocity and fan-in/fan-out graph features across **all `6,362,620` transactions** (do not pass raw ID strings into tree models).
- **Train and evaluate the ATO classifier exclusively on fraud-eligible types (`TRANSFER` + `CASH_OUT`)**, keeping `PAYMENT`, `CASH_IN`, and `DEBIT` in upstream velocity/graph history.
- **Guard ratio/division features against `amount == 0.0`:** add an explicit `is_zero_amount` boolean feature and protect denominators with `NULLIF(amount, 0)` or epsilon.
- **Evaluate strictly with PR-AUC and Recall at `0.1%` FPR** (never raw accuracy), using chronological splits on `step`.

---

## 3. India E-Commerce Orders & Returns (`data/raw/cod_rto/`, 165,157 item rows / 90,000 `order_id`s)

### Verified Issues
- **Multi-item grain:** `165,157` order-item rows span `90,000` distinct `order_id`s and `19,892` distinct `customer_id`s.
  - Verified 1:1 `order_id -> order_status` mapping (`0` orders have conflicting statuses): `Delivered` (`66,817`), `Partially Returned` (`12,028`), `Returned` (`6,369`), `Cancelled` (`3,779`), `RTO (Returned to Origin)` (`1,007`).
- **RTO concentration on COD:**
  - Item level: all `1,837` RTO rows occur exclusively on `Cash on Delivery` (`1,837 / 40,018 = 4.59%` RTO + `6,076 / 40,018 = 15.18%` returned). All 6 prepaid methods (`UPI`, `Credit Card`, `Debit Card`, `Wallet`, `Pay Later`, `EMI`) have `0.00%` RTO.
  - Order level: `1,007 / 21,784` COD orders = `4.62%` RTO.
- **`is_returned` is NOT an RTO label:**
  - Cross-tab (`order_status` × `is_returned` × `return_status`) proves `is_returned=False` for all `1,837` RTO rows and all `7,016` Cancelled rows.
  - `is_returned=True` (`20,843` rows) mixes `19,771` `Approved` and `1,072` `Rejected` returns.
- **17 post-checkout leakage columns:** `shipped_datetime`, `delivered_datetime`, `actual_delivery_days`, `is_late_delivery`, `order_status`, `cancel_reason`, `item_status`, `is_returned`, `review_rating`, `return_id`, `return_requested_date`, `days_to_return`, `return_reason`, `return_status`, `refund_mode`, `refund_amount`, `refund_days`.
  - Null alignment confirms post-order encoding: `shipped_datetime` nulls (`7,016`) = `Cancelled`; `delivered_*`/`is_late_delivery` nulls (`8,853`) = `Cancelled (7,016) + RTO (1,837)`; `return_*` nulls (`144,314`) = `is_returned=False`; `refund_days` nulls (`145,386`) = `144,314 + Rejected (1,072)`.
- **Type inference anomaly:** `is_late_delivery` is inferred as `DOUBLE` by DuckDB due to `8,853` nulls.
- **Right-censoring at end of window:** `order_datetime` max is `2026-09-30 23:50:00` and `return_requested_date` max is `2026-09-30`, while `shipped_datetime` extends to `2026-10-02 05:48:00` and `delivered_datetime` extends to `2026-10-07 20:52:00`.

### Locked Resolution Rules (ETL, Features & Training)
- **Aggregate strictly to `order_id` grain** before any train/val/test split or modeling to prevent item-level double-counting and group leakage.
- **Filter Pillar 3 training/evaluation to COD orders only** (since prepaid rails have `0.00%` RTO), while retaining a buyer's strictly historical **prepaid share** as a checkout-time trust feature computed across all prior orders.
- **Target definition:** `y_rto = (order_status == 'RTO')` (canonicalized in ETL from raw literal `'RTO (Returned to Origin)'` in `order_status` / `'RTO'` in `item_status`). Never use `is_returned` as the RTO target. Exclude pre-shipment `Cancelled` orders (`shipped_datetime IS NULL`) from the delivery-refusal denominator.
- **Strict checkout-time feature allowlist:** Exclude all 17 post-checkout columns (`EXCLUDE_FROM_CHECKOUT_INFERENCE`) from synchronous checkout inference; use historical post-order outcomes only as strictly lagged, point-in-time (`prior_order_ts < current_order_ts`) buyer/pincode/category aggregates.
- **Cast `is_late_delivery` explicitly to nullable `BOOLEAN`** during ETL (never leave as `DOUBLE`).
- **Apply a late-September right-censoring maturity cutoff** when constructing training/evaluation labels so orders placed near `2026-09-30` without a full delivery/return maturity window do not pollute negative labels.
