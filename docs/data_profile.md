# PaymentProject Raw Data Profile

Generated via read-only inspection (`src/payment_project/data/profiler.py`). Source datasets under `data/raw/` remain untouched.

## 1. NPCI UPI Ecosystem Excel Reports (`data/raw/npci/`)

- **Subfolders scanned:** 4
- **Total `.xlsx` files profiled:** 36
- **Total schema/sheet/row anomalies detected:** 5

### 1.1 `remitter_banks/` (6 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-May-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-May | `Sheet20` | 2 | 8 | 50 | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jun-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Jun | `Sheet20` | 2 | 8 | 50 | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jul-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Jul | `Sheet20` | 2 | 8 | 50 | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Aug-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Aug | `Sheet20` | 2 | 8 | 50 | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Sep-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Sep | `Sheet20` | 2 | 10 | 50 | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %`, `UDIR Auto Update SR%`, `UDIR Refund SR%` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Oct-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Oct | `Sheet20` | 2 | 10 | 50 | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %`, `UDIR Auto Update SR%`, `UDIR Refund SR%` |

**Cross-Month Schema & Anomaly Check:**
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Sep-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Column schema differs (10 cols vs baseline 8): missing=[], added=['UDIR Auto Update SR%', 'UDIR Refund SR%'].
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Oct-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Column schema differs (10 cols vs baseline 8): missing=[], added=['UDIR Auto Update SR%', 'UDIR Refund SR%'].

### 1.2 `psp_performance/` (12 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-May | `Sheet7` | 2 | 6 | 15 | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jun-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Jun | `Sheet7` | 2 | 6 | 15 | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jul-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Jul | `Sheet7` | 2 | 6 | 15 | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Aug-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Aug | `Sheet7` | 2 | 6 | 15 | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Sep-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Sep | `Sheet7` | 2 | 6 | 15 | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Oct | `Sheet7` | 2 | 6 | 15 | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-May | `Sheet6` | 2 | 6 | 15 | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jun-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Jun | `Sheet6` | 2 | 6 | 15 | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jul-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Jul | `Sheet6` | 2 | 6 | 15 | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Aug-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Aug | `Sheet6` | 2 | 6 | 15 | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Sep-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Sep | `Sheet6` | 2 | 6 | 15 | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Oct | `Sheet6` | 2 | 6 | 15 | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |

**Cross-Month Schema & Anomaly Check:**
- No column mismatches, missing sheets, or anomalous row counts detected within each series.

### 1.3 `chargebacks/` (6 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-May | `Sheet15` | 1 | 8 | 310 | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Jun | `Sheet15` | 1 | 8 | 326 | `SrNo`, `Code`, `Beneficiary Bank`, `total_txns_during_the_month`, `cb_ratio`, `chargebacks_received_during_the_month`, `chargebacks_accepted_during_the_month`, `representment_raised_during_the_month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Jul.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Jul | `Sheet15` | 1 | 8 | 313 | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Aug.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Aug | `Sheet15` | 1 | 8 | 312 | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Sep.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Sep | `Sheet15` | 1 | 8 | 307 | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Oct | `Sheet15` | 1 | 8 | 310 | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |

**Cross-Month Schema & Anomaly Check:**
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx` (`Ecosystem-Statistics-UPI-Chargeback`): Column schema differs (8 cols vs baseline 8): missing=['Total Txns during the month', 'CB Ratio', 'Chargebacks Received during the month', 'Chargebacks Accepted during the month', 'Re-presentment Raised during the month'], added=['total_txns_during_the_month', 'cb_ratio', 'chargebacks_received_during_the_month', 'chargebacks_accepted_during_the_month', 'representment_raised_during_the_month'].

### 1.4 `traffic_weights/` (12 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-May.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-May | `Sheet3` | 2-3 | 7 | 1 | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Jun.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Jun | `Sheet3` | 2-3 | 7 | 1 | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Jul.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Jul | `Sheet3` | 2-3 | 7 | 1 | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Aug.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Aug | `Sheet3` | 2-3 | 7 | 1 | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Sep.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Sep | `Sheet3` | 2-3 | 7 | 1 | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Oct.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Oct | `Sheet3` | 2-3 | 7 | 1 | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-May.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-May | `Sheet12` | 2-3 | 12 | 91 | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Jun.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Jun | `Sheet12` | 2-3 | 12 | 92 | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Jul.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Jul | `Sheet12` | 2-3 | 12 | 96 | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Aug.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Aug | `Sheet12` | 2-3 | 12 | 93 | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Sep.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Sep | `Sheet12` | 2-3 | 12 | 96 | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Oct | `Sheet1` | 2-3 | 10 | 94 | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |

**Cross-Month Schema & Anomaly Check:**
- **[SHEET_MISMATCH]** `Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-Upi-applications`): Expected sheets ['Sheet12'], found ['Sheet1'] (missing=['Sheet12'], extra=['Sheet1']).
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-Upi-applications`): Column schema differs (10 cols vs baseline 12): missing=['On-us Transactions - Volume (Mn)', 'On-us Transactions - Value (Cr)'], added=[].

## 2. PaySim Mobile Money Fraud Dataset (`data/raw/paysim/`)

- **Source file:** `data/raw/paysim/PS_20174392719_1491204439457_log.csv`
- **Total rows:** 6,362,620
- **Columns:** 11
- **`step` range:** 1 to 743
- **Overall `isFraud`:** 8,213 (0.1291%)

### Leaky Balance Column Guardrail (`AGENTS.md` Section 5)
- **Present & marked `DROP_BEFORE_TRAINING`:** `oldbalanceOrg` (`DROP_BEFORE_TRAINING`), `newbalanceOrig` (`DROP_BEFORE_TRAINING`), `oldbalanceDest` (`DROP_BEFORE_TRAINING`), `newbalanceDest` (`DROP_BEFORE_TRAINING`)

### Schema & Null Counts

| Column | DuckDB Type | Null Count | Modeling Disposition |
| :--- | :--- | ---: | :--- |
| `step` | `BIGINT` | 0 | Candidate / Target / Entity |
| `type` | `VARCHAR` | 0 | Candidate / Target / Entity |
| `amount` | `DOUBLE` | 0 | Candidate / Target / Entity |
| `nameOrig` | `VARCHAR` | 0 | Candidate / Target / Entity |
| `oldbalanceOrg` | `DOUBLE` | 0 | `DROP_BEFORE_TRAINING` (leaky simulator balance) |
| `newbalanceOrig` | `DOUBLE` | 0 | `DROP_BEFORE_TRAINING` (leaky simulator balance) |
| `nameDest` | `VARCHAR` | 0 | Candidate / Target / Entity |
| `oldbalanceDest` | `DOUBLE` | 0 | `DROP_BEFORE_TRAINING` (leaky simulator balance) |
| `newbalanceDest` | `DOUBLE` | 0 | `DROP_BEFORE_TRAINING` (leaky simulator balance) |
| `isFraud` | `BIGINT` | 0 | Candidate / Target / Entity |
| `isFlaggedFraud` | `BIGINT` | 0 | Candidate / Target / Entity |

### Transaction `type` Distribution & Fraud Breakdown

| `type` | Rows | Share % | `isFraud` Count | `isFraud` Rate % |
| :--- | ---: | ---: | ---: | ---: |
| `CASH_OUT` | 2,237,500 | 35.17% | 4,116 | 0.1840% |
| `PAYMENT` | 2,151,495 | 33.81% | 0 | 0.0000% |
| `CASH_IN` | 1,399,284 | 21.99% | 0 | 0.0000% |
| `TRANSFER` | 532,909 | 8.38% | 4,097 | 0.7688% |
| `DEBIT` | 41,432 | 0.65% | 0 | 0.0000% |

## 3. India E-Commerce Orders & Returns (`data/raw/cod_rto/`)

- **Source file:** `data/raw/cod_rto/india_ecommerce_orders_returns.csv`
- **Total rows (order-item level):** 165,157
- **Distinct `order_id`:** 90,000
- **Distinct `customer_id`:** 19,892
- **Overall `is_returned=True`:** 20,843 (12.62%)
- **Overall `RTO` (`Returned to Origin`):** 1,837 (1.11%)

### Schema & Null Counts

| Column | DuckDB Type | Null Count |
| :--- | :--- | ---: |
| `order_id` | `VARCHAR` | 0 |
| `order_item_id` | `BIGINT` | 0 |
| `order_datetime` | `TIMESTAMP` | 0 |
| `customer_id` | `VARCHAR` | 0 |
| `gender` | `VARCHAR` | 0 |
| `age` | `BIGINT` | 0 |
| `city` | `VARCHAR` | 0 |
| `state` | `VARCHAR` | 0 |
| `region` | `VARCHAR` | 0 |
| `city_tier` | `VARCHAR` | 0 |
| `signup_date` | `DATE` | 0 |
| `is_plus_member` | `BOOLEAN` | 0 |
| `sale_event` | `VARCHAR` | 129,416 |
| `device` | `VARCHAR` | 0 |
| `payment_method` | `VARCHAR` | 0 |
| `coupon_used` | `BOOLEAN` | 0 |
| `coupon_discount` | `DOUBLE` | 0 |
| `shipping_fee` | `DOUBLE` | 0 |
| `cod_fee` | `DOUBLE` | 0 |
| `items_count` | `BIGINT` | 0 |
| `order_value` | `DOUBLE` | 0 |
| `amount_paid` | `DOUBLE` | 0 |
| `product_id` | `VARCHAR` | 0 |
| `category` | `VARCHAR` | 0 |
| `sub_category` | `VARCHAR` | 0 |
| `brand` | `VARCHAR` | 0 |
| `is_size_based` | `BOOLEAN` | 0 |
| `product_avg_rating` | `DOUBLE` | 0 |
| `product_rating_count` | `BIGINT` | 0 |
| `seller_id` | `VARCHAR` | 0 |
| `seller_rating` | `DOUBLE` | 0 |
| `fulfilled_by` | `VARCHAR` | 0 |
| `quantity` | `BIGINT` | 0 |
| `mrp` | `DOUBLE` | 0 |
| `discount_pct` | `DOUBLE` | 0 |
| `selling_price` | `DOUBLE` | 0 |
| `item_total` | `DOUBLE` | 0 |
| `courier_partner` | `VARCHAR` | 0 |
| `promised_delivery_days` | `BIGINT` | 0 |
| `shipped_datetime` | `TIMESTAMP` | 7,016 |
| `delivered_datetime` | `TIMESTAMP` | 8,853 |
| `actual_delivery_days` | `DOUBLE` | 8,853 |
| `is_late_delivery` | `DOUBLE` | 8,853 |
| `order_status` | `VARCHAR` | 0 |
| `cancel_reason` | `VARCHAR` | 158,141 |
| `item_status` | `VARCHAR` | 0 |
| `is_returned` | `BOOLEAN` | 0 |
| `review_rating` | `DOUBLE` | 115,212 |
| `return_id` | `VARCHAR` | 144,314 |
| `return_requested_date` | `DATE` | 144,314 |
| `days_to_return` | `DOUBLE` | 144,314 |
| `return_reason` | `VARCHAR` | 144,314 |
| `return_status` | `VARCHAR` | 144,314 |
| `refund_mode` | `VARCHAR` | 144,314 |
| `refund_amount` | `DOUBLE` | 144,314 |
| `refund_days` | `DOUBLE` | 145,386 |

### Temporal Bounds (Min / Max)

| Column | DuckDB Type | Min | Max |
| :--- | :--- | :--- | :--- |
| `order_datetime` | `TIMESTAMP` | `2024-01-01 01:54:00` | `2026-09-30 23:50:00` |
| `signup_date` | `DATE` | `2023-01-01` | `2026-09-28` |
| `shipped_datetime` | `TIMESTAMP` | `2024-01-01 18:51:00` | `2026-10-02 05:48:00` |
| `delivered_datetime` | `TIMESTAMP` | `2024-01-02 10:20:00` | `2026-10-07 20:52:00` |
| `return_requested_date` | `DATE` | `2024-01-03` | `2026-09-30` |

### Return & RTO Rate by Payment Method

| Payment Method | Rows | Returned (`is_returned`) | Return Rate % | RTO Count | RTO Rate % |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `UPI` | 81,584 | 9,729 | 11.93% | 0 | 0.00% |
| `Cash on Delivery` | 40,018 | 6,076 | 15.18% | 1,837 | 4.59% |
| `Credit Card` | 20,213 | 2,366 | 11.71% | 0 | 0.00% |
| `Debit Card` | 10,266 | 1,225 | 11.93% | 0 | 0.00% |
| `Wallet` | 5,784 | 654 | 11.31% | 0 | 0.00% |
| `Pay Later` | 4,720 | 520 | 11.02% | 0 | 0.00% |
| `EMI` | 2,572 | 273 | 10.61% | 0 | 0.00% |

### Categorical, Payment, Status & Return Columns

| Column | Distinct Count | Top Values (Count) |
| :--- | ---: | :--- |
| `gender` | 2 | `Male` (87,792), `Female` (77,365) |
| `city` | 32 | `Mumbai` (15,713), `Delhi` (15,555), `Bengaluru` (15,166), `Chennai` (10,808), `Hyderabad` (10,306), `Pune` (9,043) |
| `state` | 18 | `Maharashtra` (30,314), `Karnataka` (18,661), `Tamil Nadu` (17,565), `Delhi` (15,555), `Telangana` (11,683), `Gujarat` (11,149) |
| `region` | 6 | `South` (57,634), `West` (41,463), `North` (38,500), `East` (20,235), `Central` (4,423), `North-East` (2,902) |
| `city_tier` | 3 | `Tier 1` (92,427), `Tier 2` (48,478), `Tier 3` (24,252) |
| `is_plus_member` | 2 | `False` (138,815), `True` (26,342) |
| `sale_event` | 6 | `NULL` (129,416), `Festive Mega Sale` (10,252), `End of Season Sale` (9,393), `Diwali Sale` (5,582), `Republic Day Sale` (5,314), `Independence Day Sale` (5,200) |
| `device` | 4 | `Android App` (102,701), `iOS App` (23,159), `Mobile Web` (22,985), `Desktop` (16,312) |
| `payment_method` | 7 | `UPI` (81,584), `Cash on Delivery` (40,018), `Credit Card` (20,213), `Debit Card` (10,266), `Wallet` (5,784), `Pay Later` (4,720) |
| `coupon_used` | 2 | `False` (133,235), `True` (31,922) |
| `category` | 13 | `Fashion - Women` (22,837), `Home & Kitchen` (20,103), `Electronics Accessories` (19,694), `Fashion - Men` (18,832), `Mobiles` (15,019), `Footwear` (13,887) |
| `sub_category` | 65 | `Feature Phones` (8,149), `Smartphones` (6,870), `Jeans` (6,670), `Tops & T-Shirts` (4,742), `Kitchen Tools` (4,315), `Phone Cases` (4,043) |
| `brand` | 198 | `Krika` (3,255), `Qoron` (2,275), `Velora` (2,254), `Eskora` (2,221), `Aarka` (2,174), `Velti` (2,156) |
| `is_size_based` | 2 | `False` (101,841), `True` (63,316) |
| `fulfilled_by` | 2 | `Seller` (93,380), `Marketplace Warehouse` (71,777) |
| `courier_partner` | 4 | `Courier A` (49,863), `In-house Logistics` (49,363), `Courier B` (41,304), `Courier C` (24,627) |
| `order_status` | 5 | `Delivered` (113,399), `Partially Returned` (35,892), `Cancelled` (7,016), `Returned` (7,013), `RTO (Returned to Origin)` (1,837) |
| `cancel_reason` | 6 | `NULL` (158,141), `Found cheaper elsewhere` (1,797), `Changed my mind` (1,729), `Ordered by mistake` (1,415), `Delivery time too long` (1,386), `Payment issue` (689) |
| `item_status` | 4 | `Delivered` (135,461), `Returned` (20,843), `Cancelled` (7,016), `RTO` (1,837) |
| `is_returned` | 2 | `False` (144,314), `True` (20,843) |
| `return_reason` | 12 | `NULL` (144,314), `Quality not as expected` (4,013), `Size too small` (3,194), `Size too large` (2,208), `Changed my mind` (2,168), `Arrived late` (2,038) |
| `return_status` | 3 | `NULL` (144,314), `Approved` (19,771), `Rejected` (1,072) |
| `refund_mode` | 4 | `NULL` (144,314), `Original Payment Method` (14,767), `Bank Transfer` (4,236), `Store Credit` (1,840) |
