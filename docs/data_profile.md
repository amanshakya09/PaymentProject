# PaymentProject Raw Data Profile

Generated via read-only inspection (`src/payment_project/data/profiler.py`). Source datasets under `data/raw/` remain untouched.

## 1. NPCI UPI Ecosystem Excel Reports (`data/raw/npci/`)

- **Subfolders scanned:** 4
- **Total `.xlsx` files profiled:** 36
- **Total anomalies & hygiene flags detected:** 34

### 1.1 `remitter_banks/` (6 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Hash (12) | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-May-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-May | `Sheet20` | 2 | 8 | 50 | `ec05085e6f8f` | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jun-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Jun | `Sheet20` | 2 | 8 | 50 | `36c1e61345d8` | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jul-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Jul | `Sheet20` | 2 | 8 | 50 | `1c086b20a89b` | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Aug-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Aug | `Sheet20` | 2 | 8 | 50 | `7833991b1874` | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Sep-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Sep | `Sheet20` | 2 | 10 | 50 | `65191cdc2f88` | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %`, `UDIR Auto Update SR%`, `UDIR Refund SR%` |
| `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Oct-Remitter.xlsx` | `Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter` | 2026-Oct | `Sheet20` | 2 | 10 | 50 | `f1786e55e8d6` | `Sr. No.`, `UPI Remitter Banks`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD%`, `Total Debit Reversal Count (In Mn)`, `Debit Reversal Success %`, `UDIR Auto Update SR%`, `UDIR Refund SR%` |

**Cross-Month Schema, Duplicate, Banner & Hygiene Audit:**
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-May-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Formatting hygiene flags: comma_numeric_strings=8, dash_placeholders=2, nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jun-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Formatting hygiene flags: dash_placeholders=2, nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jul-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Formatting hygiene flags: dash_placeholders=2, nbsp_cells=1.
- **[BANNER_MONTH_MISMATCH]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Aug-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Filename indicates 2026-Aug but Row 1 banner says 'Jul'26' (full banner: 'UPI Remitter Members - Top 50 Members (Jul'26)').
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Aug-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Formatting hygiene flags: dash_placeholders=2, nbsp_cells=1.
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Sep-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Column schema differs (10 cols vs baseline 8): missing=[], added=['UDIR Auto Update SR%', 'UDIR Refund SR%'].
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Sep-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Formatting hygiene flags: nbsp_cells=1.
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Oct-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Column schema differs (10 cols vs baseline 8): missing=[], added=['UDIR Auto Update SR%', 'UDIR Refund SR%'].
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Oct-Remitter.xlsx` (`Ecosystem-Statistics-UPI-Top-50-member-performance-Remitter`): Formatting hygiene flags: dash_placeholders=3, nbsp_cells=1.

**Entity Name Variants (26 canonical group(s) with inconsistent spellings):**
- `au small finance bank`: `AU Small Finance Bank`, `AU small Finance Bank`, `Au Small Finance Bank`
- `bandhan bank limited`: `BANDHAN BANK LIMITED`, `Bandhan Bank Limited`
- `bank of baroda`: `Bank Of Baroda`, `Bank of Baroda`
- `bank of india`: `Bank Of India`, `Bank of India`
- `bank of maharashtra`: `Bank Of Maharashtra`, `Bank of Maharashtra`
- `central bank of india`: `Central Bank Of India`, `Central Bank of India`
- `chaitanya godavari grameena bank`: `CHAITANYA GODAVARI GRAMEENA BANK`, `Chaitanya Godavari Grameena Bank`
- `dbs bank india limited`: `DBS Bank India Limited`, `Dbs Bank India Limited`
- `equitas small finance bank`: `EQUITAS SMALL FINANCE BANK`, `Equitas Small Finance Bank`
- `esaf small finance bank ltd`: `ESAF SMALL FINANCE BANK LTD`, `ESAF Small Finance Bank Ltd`, `Esaf Small Finance Bank Ltd`
- `hdfc bank ltd.`: `HDFC Bank Ltd.`, `Hdfc Bank Ltd.`
- `icici bank ltd.`: `ICICI Bank Ltd.`, `Icici Bank Ltd.`
- `idbi bank ltd.`: `IDBI Bank Ltd.`, `Idbi Bank Ltd.`
- `idfc bank ltd.`: `IDFC Bank Ltd.`, `Idfc Bank Ltd.`
- `jio payments bank ltd`: `JIO PAYMENTS BANK LTD`, `Jio Payments Bank Ltd`
- _...and 11 additional entity variant group(s)._

### 1.2 `psp_performance/` (12 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Hash (12) | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-May | `Sheet7` | 2 | 6 | 15 | `532b8e084db0` | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jun-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Jun | `Sheet7` | 2 | 6 | 15 | `17ba8ced5b93` | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jul-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Jul | `Sheet7` | 2 | 6 | 15 | `1c1908902ae1` | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Aug-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Aug | `Sheet7` | 2 | 6 | 15 | `cdb407b51fe8` | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Sep-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Sep | `Sheet7` | 2 | 6 | 15 | `ff43fe3bcaaa` | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance` | 2026-Oct | `Sheet7` | 2 | 6 | 15 | `1f97cb203c7f` | `Sr. No.`, `Payee PSP`, `Total Volume (In Mn)`, `Approved %`, `BD %`, `TD %` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-May | `Sheet6` | 2 | 6 | 15 | `3478b3483013` | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jun-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Jun | `Sheet6` | 2 | 6 | 15 | `42cbdcb2b61a` | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jul-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Jul | `Sheet6` | 2 | 6 | 15 | `5ae0f6e8ca45` | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Aug-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Aug | `Sheet6` | 2 | 6 | 15 | `08cb1758df10` | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Sep-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Sep | `Sheet6` | 2 | 6 | 15 | `c2fc3d4f6b1d` | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |
| `Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx` | `Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance` | 2026-Oct | `Sheet6` | 2 | 6 | 15 | `1f97cb203c7f` | `Sr. No.`, `payer_psp`, `total_volume_in_mn`, `approved_percent`, `bd_percent`, `td_percent` |

**Cross-Month Schema, Duplicate, Banner & Hygiene Audit:**
- **[MIXED_PCT_FORMAT]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payee-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance`): Percentage columns use 'decimal_float' while series majority uses 'percent_string'.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payee-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jun-Payee-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jul-Payee-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Aug-Payee-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Sep-Payee-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payer-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jun-Payer-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance`): Formatting hygiene flags: nbsp_cells=1.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Jul-Payer-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance`): Formatting hygiene flags: nbsp_cells=2.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Aug-Payer-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance`): Formatting hygiene flags: nbsp_cells=2.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Sep-Payer-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance`): Formatting hygiene flags: nbsp_cells=2.
- **[DUPLICATE_CONTENT]** `Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx, Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx` (`Ecosystem-Statistics-UPI-Top-15-psps-Payee-PSP-Performance, Ecosystem-Statistics-UPI-Top-15-psps-Payer-PSP-Performance`): Identical normalized row values across 2 files (sha256=1f97cb203c7f...): ['Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx', 'Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx'].

**Entity Name Variants (2 canonical group(s) with inconsistent spellings):**
- `slice small finance bank limited`: `slice Small Finance Bank Limited`, `slice small Finance Bank Limited`
- `state bank of india`: `State Bank Of India`, `State Bank of India`

### 1.3 `chargebacks/` (6 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Hash (12) | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |
| `Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-May | `Sheet15` | 1 | 8 | 310 | `cc36e740b7d8` | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Jun | `Sheet15` | 1 | 8 | 326 | `f5d94459ea11` | `SrNo`, `Code`, `Beneficiary Bank`, `total_txns_during_the_month`, `cb_ratio`, `chargebacks_received_during_the_month`, `chargebacks_accepted_during_the_month`, `representment_raised_during_the_month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Jul.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Jul | `Sheet15` | 1 | 8 | 313 | `457a75d792d2` | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Aug.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Aug | `Sheet15` | 1 | 8 | 312 | `56a0887cc97b` | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Sep.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Sep | `Sheet15` | 1 | 8 | 307 | `4553460dc5fa` | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |
| `Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx` | `Ecosystem-Statistics-UPI-Chargeback` | 2026-Oct | `Sheet15` | 1 | 8 | 310 | `cc36e740b7d8` | `SrNo`, `Code`, `Beneficiary Bank`, `Total Txns during the month`, `CB Ratio`, `Chargebacks Received during the month`, `Chargebacks Accepted during the month`, `Re-presentment Raised during the month` |

**Cross-Month Schema, Duplicate, Banner & Hygiene Audit:**
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx` (`Ecosystem-Statistics-UPI-Chargeback`): Formatting hygiene flags: double_space_entities=1.
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx` (`Ecosystem-Statistics-UPI-Chargeback`): Column schema differs (8 cols vs baseline 8): missing=['Total Txns during the month', 'CB Ratio', 'Chargebacks Received during the month', 'Chargebacks Accepted during the month', 'Re-presentment Raised during the month'], added=['total_txns_during_the_month', 'cb_ratio', 'chargebacks_received_during_the_month', 'chargebacks_accepted_during_the_month', 'representment_raised_during_the_month'].
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-Chargeback`): Formatting hygiene flags: double_space_entities=1.
- **[DUPLICATE_CONTENT]** `Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx, Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-Chargeback`): Identical normalized row values across 2 files (sha256=cc36e740b7d8...): ['Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx', 'Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx'].

**Entity Name Variants (215 canonical group(s) with inconsistent spellings):**
- `abhyudaya co-operative bank`: `ABHYUDAYA CO-OPERATIVE BANK`, `Abhyudaya Co-operative Bank`
- `airtel payments bank limited air`: `AIRTEL PAYMENTS BANK LIMITED AIR`, `Airtel Payments Bank Limited AIR`
- `amazon rbl`: `AMAZON RBL`, `Amazon RBL`
- `ambajogai peoples co-operative bank ltd`: `AMBAJOGAI PEOPLES CO-OPERATIVE BANK LTD`, `Ambajogai Peoples Co-Operative Bank Ltd`
- `ambarnath jai hind co operative bank ltd`: `AMBARNATH JAI HIND CO OPERATIVE BANK LTD`, `Ambarnath Jai Hind Co Operative Bank Ltd`
- `apna sahakari bank ltd`: `APNA SAHAKARI BANK LTD`, `APNA Sahakari Bank ltd`
- `arvind sahakari bank ltd`: `ARVIND SAHAKARI BANK LTD`, `Arvind Sahakari Bank Ltd`
- `au small finance bank_afc`: `AU SMALL FINANCE BANK_AFC`, `AU Small Finance Bank_AFC`
- `axis bank`: `AXIS BANK`, `Axis Bank`
- `axis bank _ abr`: `AXIS BANK _ ABR`, `Axis Bank _ ABR`
- `axis bank credit card`: `AXIS BANK CREDIT CARD`, `Axis Bank Credit Card`
- `axis bank setu`: `AXIS BANK SETU`, `Axis Bank Setu`
- `axis bank_abj`: `AXIS BANK_ABJ`, `Axis Bank_ABJ`
- `bajaj finance limited_bfi`: `BAJAJ FINANCE LIMITED_BFI`, `Bajaj Finance Limited_BFI`
- `bandhan bank limited`: `BANDHAN BANK LIMITED`, `Bandhan Bank limited`
- _...and 200 additional entity variant group(s)._

### 1.4 `traffic_weights/` (12 files)

| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Hash (12) | Exact Column Names |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-May.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-May | `Sheet3` | 2-3 | 7 | 1 | `28f773a456f6` | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Jun.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Jun | `Sheet3` | 2-3 | 7 | 1 | `c970b214a98c` | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Jul.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Jul | `Sheet3` | 2-3 | 7 | 1 | `c98b638ded52` | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Aug.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Aug | `Sheet3` | 2-3 | 7 | 1 | `4a212cbdc46e` | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Sep.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Sep | `Sheet3` | 2-3 | 7 | 1 | `6f2a7d129403` | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Oct.xlsx` | `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions` | 2026-Oct | `Sheet3` | 2-3 | 7 | 1 | `3adef73c9efd` | `Month`, `Total - Volume (Mn)`, `Total - Value (Cr)`, `P2P - Volume (Mn)`, `P2P - Value (Cr)`, `P2M - Volume (Mn)`, `P2M - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-May.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-May | `Sheet12` | 2-3 | 12 | 91 | `b1f8329dd613` | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Jun.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Jun | `Sheet12` | 2-3 | 12 | 92 | `64a620188192` | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Jul.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Jul | `Sheet12` | 2-3 | 12 | 96 | `319df19163b7` | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Aug.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Aug | `Sheet12` | 2-3 | 12 | 93 | `fad9d01891a7` | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Sep.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Sep | `Sheet12` | 2-3 | 12 | 96 | `71e45fa66ba8` | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `On-us Transactions - Volume (Mn)`, `On-us Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |
| `Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx` | `Ecosystem-Statistics-UPI-Upi-applications` | 2026-Oct | `Sheet1` | 2-3 | 10 | 94 | `4eb173af7d0e` | `Sr.No.`, `Application Name`, `Customer Initiated Transactions - Volume (Mn)`, `Customer Initiated Transactions - Value (Cr)`, `B2C Transactions - Volume (Mn)`, `B2C Transactions - Value (Cr)`, `B2B Transactions - Volume (Mn)`, `B2B Transactions - Value (Cr)`, `Total - Volume (Mn)`, `Total - Value (Cr)` |

**Cross-Month Schema, Duplicate, Banner & Hygiene Audit:**
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-May.xlsx` (`Ecosystem-Statistics-UPI-P2p-and-p2m-transactions`): Formatting hygiene flags: comma_numeric_strings=6.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Jun.xlsx` (`Ecosystem-Statistics-UPI-P2p-and-p2m-transactions`): Formatting hygiene flags: comma_numeric_strings=6.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Jul.xlsx` (`Ecosystem-Statistics-UPI-P2p-and-p2m-transactions`): Formatting hygiene flags: comma_numeric_strings=6.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Aug.xlsx` (`Ecosystem-Statistics-UPI-P2p-and-p2m-transactions`): Formatting hygiene flags: comma_numeric_strings=6.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Sep.xlsx` (`Ecosystem-Statistics-UPI-P2p-and-p2m-transactions`): Formatting hygiene flags: comma_numeric_strings=6.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-P2p-and-p2m-transactions`): Formatting hygiene flags: comma_numeric_strings=6.
- **[CELL_HYGIENE]** `Ecosystem-Statistics-UPI-Upi-applications-2026-Aug.xlsx` (`Ecosystem-Statistics-UPI-Upi-applications`): Formatting hygiene flags: double_space_entities=1.
- **[SHEET_MISMATCH]** `Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-Upi-applications`): Expected sheets ['Sheet12'], found ['Sheet1'] (missing=['Sheet12'], extra=['Sheet1']).
- **[COLUMN_MISMATCH]** `Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx` (`Ecosystem-Statistics-UPI-Upi-applications`): Column schema differs (10 cols vs baseline 12): missing=['On-us Transactions - Volume (Mn)', 'On-us Transactions - Value (Cr)'], added=[].

**Entity Name Variants (40 canonical group(s) with inconsistent spellings):**
- `aditya birla capital digital`: `Aditya Birla Capital Digital`, `Aditya Birla Capital Digital #`
- `amazon pay`: `Amazon Pay`, `Amazon Pay #`
- `bajaj finserv`: `Bajaj Finserv`, `Bajaj Finserv #`
- `bharat pe`: `Bharat Pe`, `Bharat Pe #`
- `cheq`: `CheQ #`, `Cheq`, `Cheq #`
- `cred`: `Cred`, `Cred #`
- `curie money`: `Curie Money`, `Curie Money #`
- `famapp by trio`: `FamApp by Trio`, `FamApp by Trio #`
- `fave`: `Fave`, `Fave #`
- `flipkart upi`: `Flipkart UPI`, `Flipkart UPI #`
- `freo`: `Freo`, `Freo #`
- `google pay`: `Google Pay`, `Google Pay #`
- `groww`: `Groww`, `Groww #`
- `ind money`: `Ind Money`, `Ind Money #`
- `jar`: `Jar`, `Jar #`
- _...and 25 additional entity variant group(s)._

## 2. PaySim Mobile Money Fraud Dataset (`data/raw/paysim/`)

- **Source file:** `data/raw/paysim/PS_20174392719_1491204439457_log.csv`
- **Total rows:** 6,362,620
- **Columns:** 11
- **`step` range:** 1 to 743
- **Overall `isFraud`:** 8,213 (0.1291%)

### Deep Data-Quality & Leakage Guardrails
- **Leaky balance columns (`DROP_LEAKY_BALANCE`):** `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest`
- **Rule flag (`isFlaggedFraud` -> `DROP_RULE_FLAG`):** 16 rows flagged (16 overlap with `isFraud=1`).
- **Zero-amount transactions (`amount == 0.0`):** 16 rows (16 with `isFraud=1`).

### Schema, Null Counts & Modeling Disposition

| Column | DuckDB Type | Null Count | Modeling Disposition |
| :--- | :--- | ---: | :--- |
| `step` | `BIGINT` | 0 | `BEHAVIORAL_FEATURE` |
| `type` | `VARCHAR` | 0 | `BEHAVIORAL_FEATURE` |
| `amount` | `DOUBLE` | 0 | `BEHAVIORAL_FEATURE` |
| `nameOrig` | `VARCHAR` | 0 | `ENTITY_ID` |
| `oldbalanceOrg` | `DOUBLE` | 0 | `DROP_LEAKY_BALANCE` |
| `newbalanceOrig` | `DOUBLE` | 0 | `DROP_LEAKY_BALANCE` |
| `nameDest` | `VARCHAR` | 0 | `ENTITY_ID` |
| `oldbalanceDest` | `DOUBLE` | 0 | `DROP_LEAKY_BALANCE` |
| `newbalanceDest` | `DOUBLE` | 0 | `DROP_LEAKY_BALANCE` |
| `isFraud` | `BIGINT` | 0 | `TARGET` |
| `isFlaggedFraud` | `BIGINT` | 0 | `DROP_RULE_FLAG` |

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
- **Distinct `order_id` (order grain):** 90,000
- **Distinct `customer_id`:** 19,892
- **Overall `is_returned=True` (item level):** 20,843 (12.62%)
- **Overall `RTO` (item level):** 1,837 (1.11%)

### Order-Level Status Breakdown (`order_id` grain)

| `order_status` | Distinct Orders |
| :--- | ---: |
| `Delivered` | 66,817 |
| `Partially Returned` | 12,028 |
| `Returned` | 6,369 |
| `Cancelled` | 3,779 |
| `RTO (Returned to Origin)` | 1,007 |

### Cross-Tab: `order_status` x `is_returned`

| `order_status` | `is_returned` | `return_status` | Item Rows |
| :--- | :--- | :--- | ---: |
| `Cancelled` | `False` | `NULL` | 7,016 |
| `Delivered` | `False` | `NULL` | 113,399 |
| `Partially Returned` | `False` | `NULL` | 22,062 |
| `Partially Returned` | `True` | `Approved` | 13,111 |
| `Partially Returned` | `True` | `Rejected` | 719 |
| `RTO (Returned to Origin)` | `False` | `NULL` | 1,837 |
| `Returned` | `True` | `Approved` | 6,660 |
| `Returned` | `True` | `Rejected` | 353 |

### Data-Quality & Leakage Warnings

- **[RIGHT_CENSORING]** Right-censoring detected: `delivered_datetime` max (`2026-10-07 20:52:00`) exceeds `order_datetime` max (`2026-09-30 23:50:00`) while `return_requested_date` max is `2026-09-30`. Late-period orders lack a complete post-delivery return/RTO maturity window.
- **[UNEXPECTED_TYPE]** `is_late_delivery` inferred as `DOUBLE` instead of `BOOLEAN` (null_count=8,853).

### Post-Checkout Columns (`EXCLUDE_FROM_CHECKOUT_INFERENCE`)

Must be excluded from checkout-time inference (17 columns): `shipped_datetime`, `delivered_datetime`, `actual_delivery_days`, `is_late_delivery`, `order_status`, `cancel_reason`, `item_status`, `is_returned`, `review_rating`, `return_id`, `return_requested_date`, `days_to_return`, `return_reason`, `return_status`, `refund_mode`, `refund_amount`, `refund_days`

### Schema, Null Counts & Inference Disposition

| Column | DuckDB Type | Null Count | Checkout Inference Disposition |
| :--- | :--- | ---: | :--- |
| `order_id` | `VARCHAR` | 0 | Checkout-time candidate |
| `order_item_id` | `BIGINT` | 0 | Checkout-time candidate |
| `order_datetime` | `TIMESTAMP` | 0 | Checkout-time candidate |
| `customer_id` | `VARCHAR` | 0 | Checkout-time candidate |
| `gender` | `VARCHAR` | 0 | Checkout-time candidate |
| `age` | `BIGINT` | 0 | Checkout-time candidate |
| `city` | `VARCHAR` | 0 | Checkout-time candidate |
| `state` | `VARCHAR` | 0 | Checkout-time candidate |
| `region` | `VARCHAR` | 0 | Checkout-time candidate |
| `city_tier` | `VARCHAR` | 0 | Checkout-time candidate |
| `signup_date` | `DATE` | 0 | Checkout-time candidate |
| `is_plus_member` | `BOOLEAN` | 0 | Checkout-time candidate |
| `sale_event` | `VARCHAR` | 129,416 | Checkout-time candidate |
| `device` | `VARCHAR` | 0 | Checkout-time candidate |
| `payment_method` | `VARCHAR` | 0 | Checkout-time candidate |
| `coupon_used` | `BOOLEAN` | 0 | Checkout-time candidate |
| `coupon_discount` | `DOUBLE` | 0 | Checkout-time candidate |
| `shipping_fee` | `DOUBLE` | 0 | Checkout-time candidate |
| `cod_fee` | `DOUBLE` | 0 | Checkout-time candidate |
| `items_count` | `BIGINT` | 0 | Checkout-time candidate |
| `order_value` | `DOUBLE` | 0 | Checkout-time candidate |
| `amount_paid` | `DOUBLE` | 0 | Checkout-time candidate |
| `product_id` | `VARCHAR` | 0 | Checkout-time candidate |
| `category` | `VARCHAR` | 0 | Checkout-time candidate |
| `sub_category` | `VARCHAR` | 0 | Checkout-time candidate |
| `brand` | `VARCHAR` | 0 | Checkout-time candidate |
| `is_size_based` | `BOOLEAN` | 0 | Checkout-time candidate |
| `product_avg_rating` | `DOUBLE` | 0 | Checkout-time candidate |
| `product_rating_count` | `BIGINT` | 0 | Checkout-time candidate |
| `seller_id` | `VARCHAR` | 0 | Checkout-time candidate |
| `seller_rating` | `DOUBLE` | 0 | Checkout-time candidate |
| `fulfilled_by` | `VARCHAR` | 0 | Checkout-time candidate |
| `quantity` | `BIGINT` | 0 | Checkout-time candidate |
| `mrp` | `DOUBLE` | 0 | Checkout-time candidate |
| `discount_pct` | `DOUBLE` | 0 | Checkout-time candidate |
| `selling_price` | `DOUBLE` | 0 | Checkout-time candidate |
| `item_total` | `DOUBLE` | 0 | Checkout-time candidate |
| `courier_partner` | `VARCHAR` | 0 | Checkout-time candidate |
| `promised_delivery_days` | `BIGINT` | 0 | Checkout-time candidate |
| `shipped_datetime` | `TIMESTAMP` | 7,016 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `delivered_datetime` | `TIMESTAMP` | 8,853 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `actual_delivery_days` | `DOUBLE` | 8,853 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `is_late_delivery` | `DOUBLE` | 8,853 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `order_status` | `VARCHAR` | 0 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `cancel_reason` | `VARCHAR` | 158,141 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `item_status` | `VARCHAR` | 0 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `is_returned` | `BOOLEAN` | 0 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `review_rating` | `DOUBLE` | 115,212 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `return_id` | `VARCHAR` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `return_requested_date` | `DATE` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `days_to_return` | `DOUBLE` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `return_reason` | `VARCHAR` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `return_status` | `VARCHAR` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `refund_mode` | `VARCHAR` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `refund_amount` | `DOUBLE` | 144,314 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |
| `refund_days` | `DOUBLE` | 145,386 | `EXCLUDE_FROM_CHECKOUT_INFERENCE` |

### Temporal Bounds (Min / Max)

| Column | DuckDB Type | Min | Max |
| :--- | :--- | :--- | :--- |
| `order_datetime` | `TIMESTAMP` | `2024-01-01 01:54:00` | `2026-09-30 23:50:00` |
| `signup_date` | `DATE` | `2023-01-01` | `2026-09-28` |
| `shipped_datetime` | `TIMESTAMP` | `2024-01-01 18:51:00` | `2026-10-02 05:48:00` |
| `delivered_datetime` | `TIMESTAMP` | `2024-01-02 10:20:00` | `2026-10-07 20:52:00` |
| `return_requested_date` | `DATE` | `2024-01-03` | `2026-09-30` |

### Return & RTO Rate by Payment Method (Item Level)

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

| Column | Distinct Count | Values (Count) |
| :--- | ---: | :--- |
| `gender` | 2 | `Male` (87,792), `Female` (77,365) |
| `city` | 32 | `Mumbai` (15,713), `Delhi` (15,555), `Bengaluru` (15,166), `Chennai` (10,808), `Hyderabad` (10,306), `Pune` (9,043) _(top 6 of 32)_ |
| `state` | 18 | `Maharashtra` (30,314), `Karnataka` (18,661), `Tamil Nadu` (17,565), `Delhi` (15,555), `Telangana` (11,683), `Gujarat` (11,149), `West Bengal` (10,668), `Uttar Pradesh` (10,391), `Rajasthan` (7,104), `Kerala` (6,097), `Madhya Pradesh` (4,423), `Bihar` (3,636), `Andhra Pradesh` (3,628), `Chandigarh` (3,580), `Odisha` (2,996), `Jharkhand` (2,935), `Assam` (2,902), `Uttarakhand` (1,870) |
| `region` | 6 | `South` (57,634), `West` (41,463), `North` (38,500), `East` (20,235), `Central` (4,423), `North-East` (2,902) |
| `city_tier` | 3 | `Tier 1` (92,427), `Tier 2` (48,478), `Tier 3` (24,252) |
| `is_plus_member` | 2 | `False` (138,815), `True` (26,342) |
| `sale_event` | 6 | `NULL` (129,416), `Festive Mega Sale` (10,252), `End of Season Sale` (9,393), `Diwali Sale` (5,582), `Republic Day Sale` (5,314), `Independence Day Sale` (5,200) |
| `device` | 4 | `Android App` (102,701), `iOS App` (23,159), `Mobile Web` (22,985), `Desktop` (16,312) |
| `payment_method` | 7 | `UPI` (81,584), `Cash on Delivery` (40,018), `Credit Card` (20,213), `Debit Card` (10,266), `Wallet` (5,784), `Pay Later` (4,720), `EMI` (2,572) |
| `coupon_used` | 2 | `False` (133,235), `True` (31,922) |
| `category` | 13 | `Fashion - Women` (22,837), `Home & Kitchen` (20,103), `Electronics Accessories` (19,694), `Fashion - Men` (18,832), `Mobiles` (15,019), `Footwear` (13,887), `Beauty & Personal Care` (12,641), `Grocery` (11,422), `Appliances` (7,974), `Sports & Fitness` (7,760), `Books` (5,842), `Toys & Baby` (4,635), `Electronics` (4,511) |
| `sub_category` | 65 | `Feature Phones` (8,149), `Smartphones` (6,870), `Jeans` (6,670), `Tops & T-Shirts` (4,742), `Kitchen Tools` (4,315), `Phone Cases` (4,043) _(top 6 of 65)_ |
| `brand` | 198 | `Krika` (3,255), `Qoron` (2,275), `Velora` (2,254), `Eskora` (2,221), `Aarka` (2,174), `Velti` (2,156) _(top 6 of 198)_ |
| `is_size_based` | 2 | `False` (101,841), `True` (63,316) |
| `fulfilled_by` | 2 | `Seller` (93,380), `Marketplace Warehouse` (71,777) |
| `courier_partner` | 4 | `Courier A` (49,863), `In-house Logistics` (49,363), `Courier B` (41,304), `Courier C` (24,627) |
| `order_status` | 5 | `Delivered` (113,399), `Partially Returned` (35,892), `Cancelled` (7,016), `Returned` (7,013), `RTO (Returned to Origin)` (1,837) |
| `cancel_reason` | 6 | `NULL` (158,141), `Found cheaper elsewhere` (1,797), `Changed my mind` (1,729), `Ordered by mistake` (1,415), `Delivery time too long` (1,386), `Payment issue` (689) |
| `item_status` | 4 | `Delivered` (135,461), `Returned` (20,843), `Cancelled` (7,016), `RTO` (1,837) |
| `is_returned` | 2 | `False` (144,314), `True` (20,843) |
| `return_reason` | 12 | `NULL` (144,314), `Quality not as expected` (4,013), `Size too small` (3,194), `Size too large` (2,208), `Changed my mind` (2,168), `Arrived late` (2,038), `Damaged product` (1,947), `Defective / not working` (1,633), `Colour different from image` (1,364), `Wrong item delivered` (1,315), `Better price elsewhere` (488), `Missing parts or accessories` (475) |
| `return_status` | 3 | `NULL` (144,314), `Approved` (19,771), `Rejected` (1,072) |
| `refund_mode` | 4 | `NULL` (144,314), `Original Payment Method` (14,767), `Bank Transfer` (4,236), `Store Credit` (1,840) |
