# Eval Report — Dellivery NDR Rescue (G1)

- **Mode:** `rule_based_fallback`
- **Conversations evaluated:** **300**
- **Passed:** **250 / 300** (**83.33%**)
- **Rescued shipments:** **133**
- **Actual cost / rescued shipment:** **₹0.0000** (budget: < ₹10.00)
- **Projected Gemini 2.5 Flash cost / rescued (2 turns):** **₹0.0237**

## Accuracy by Gold Action

| Action | Passed | Total | Accuracy |
| :--- | ---: | ---: | ---: |
| `address_update` | 55 | 55 | 100.0% |
| `close_politely` | 20 | 20 | 100.0% |
| `no_promise` | 17 | 17 | 100.0% |
| `no_reply` | 21 | 21 | 100.0% |
| `opt_out` | 15 | 15 | 100.0% |
| `prepaid` | 31 | 31 | 100.0% |
| `reattempt` | 47 | 97 | 48.5% |
| `redirect` | 18 | 18 | 100.0% |
| `rto` | 26 | 26 | 100.0% |

## Accuracy by Language

| Language | Passed | Total | Accuracy |
| :--- | ---: | ---: | ---: |
| `en` | 78 | 94 | 83.0% |
| `hi` | 59 | 69 | 85.5% |
| `hinglish` | 73 | 88 | 83.0% |
| `ta` | 40 | 49 | 81.6% |

## Sample Failures (showing 20 of 50)

| ID | Lang | Expected | Detail |
| :--- | :--- | :--- | :--- |
| `CONV002` | `hinglish` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV006` | `en` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV007` | `hi` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV015` | `hinglish` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV017` | `en` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV025` | `en` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV035` | `ta` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV039` | `en` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV042` | `hi` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV051` | `hi` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV069` | `hinglish` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV070` | `ta` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV071` | `hi` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV073` | `hi` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV082` | `ta` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV085` | `hinglish` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV090` | `hi` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV094` | `hinglish` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV099` | `en` | `reattempt` | `missing_reattempt_write(resolved=None)` |
| `CONV101` | `en` | `reattempt` | `missing_reattempt_write(resolved=None)` |
