# How Qoyma learns demand

Open **Daily report → Demand forecast** as a manager. Choose Rice 1kg, compare the errors and expand **View holdout predictions**. Then check Sugar 1kg. The best method may differ by product. Follow **Review suggested reorder quantities** to see the purchasing decision.

## What the model learns

Each product has an independent supervised regression model. The target is the number of units sold on one local calendar day. The inputs all precede that day's sales. Qoyma uses up to 84 completed days from the first recorded sale in that window. Missing days within that series count as zero. A product needs at least 42 days. The current partial day never enters training.

In [demand_model.py](../src/store/reporting/demand_model.py), `features()` creates 16 numbers.

| Input | Count | Reason |
| --- | ---: | --- |
| Weekday indicators | 7 | Tell a Monday from a weekend without imposing numerical order |
| Sales for each of the last seven completed days | 7 | Capture recent spikes, gaps and repeating buying patterns |
| Mean units per day over those seven days | 1 | Estimate the current sales level |
| Change in daily mean from the previous week | 1 | Track short-term changes in demand |

For example, sales of 17 packs last week and 19 the week before give a daily mean of 17/7 and a change of -2/7. Training pairs these features with the actual sales on the following day. Two weeks supply the first row's history. For 70 days of history, the evaluation fit uses 42 labeled examples from the first 56 days. The live fit uses 56 examples from all 70 days.

`predict_sales()` trains scikit-learn's ExtraTreesRegressor with 40 randomized decision trees and a fixed seed. A tree learns splits in features that reduce squared errors. At prediction time the ensemble averages its trees' estimates. `predict_days()` predicts tomorrow using today's prediction in the lag history. It repeats this process for 14 days. We never feed hidden sales back into test predictions. The process caches forecasts by exact dates and values. A changed history or a new day invalidates that result. The database remains the source of truth.

## Reproduce the comparison

Run the following in the activated project environment against a populated database, with a valid `SECRET_KEY` and `QOYMA_DB_PATH` pointing to the populated database. See the [PowerShell commands](../README.md#demand-forecasting). Both commands read data only.

```bash
python manage.py evaluate_demand --validation
python manage.py evaluate_demand
```

The first command sets aside the last 14 days and scores the preceding 14 days. It compares Extra Trees, standardized ridge regression at three penalty strengths, four distance-weighted nearest neighbors, weekday averages and a seven-day mean. It skips products with fewer than four labeled examples for that earlier experiment. The second command evaluates the selected model against both simple benchmarks on the final 14 days. Each method uses the same cutoff. The seven-day baseline repeats the final training week's daily mean. The weekday method uses each weekday's training average. We compute mean absolute error (MAE) in units per day, then average product errors equally within each unit type.

### Example from the 17 December 2026 synthetic store

The first evaluation covered 19 November through 2 December. The final test covered 3 through 16 December. Thirteen products had enough sales history, all measured in pieces.

| Method | Earlier validation MAE | Final test MAE |
| --- | ---: | ---: |
| Extra Trees | 0.4533 | 0.2628 |
| Weekday averages | 0.4916 | 0.5143 |
| Seven-day mean | 0.6570 | 0.6931 |
| Ridge, penalty 1 | 0.4811 | n/a |
| Ridge, penalty 5 | 0.4942 | n/a |
| Ridge, penalty 15 | 0.5095 | n/a |
| Nearest neighbors | 0.5424 | n/a |

We selected Extra Trees for the lowest average validation error. On the final window it beat the weekday benchmark for 11 of 13 products. Rice favored weekday averages (0.45) over Extra Trees (0.58), with the seven-day mean at 0.96. Sugar favored Extra Trees (0.32 versus 0.57 and 0.52). Your results can vary because the sample sales dates move with the day the database was created. Regular synthetic cycles can produce zero error, and a single test window cannot establish performance in another store.

## What a forecast changes

- The manager sees the next seven days, the recent input totals and all 14 hidden-day comparisons. The current forecast includes the full day. A fractional expectation is valid even for a packaged item.
- Replenishment sums predicted units over the supplier's lead time, starting today. Beyond day 14 it repeats week two. It adds the minimum reserve, covers at least one unit of demand, subtracts available stock and rounds the suggestion up to the product's allowed step. Sparse history uses the minimum plus one as the target.
- Expiry risk subtracts sales already recorded today from today's prediction. It assigns remaining demand to unreserved batches by earliest expiry through the next seven days, assuming timely shelf transfers. The result is a risk estimate. Staff still confirm transfers and orders.

Stockouts and closures can look like low demand. The model has no holiday, price or promotion data. Monitor errors over multiple windows before using it for real purchases.

## Implementation

- [Training and prediction](../src/store/reporting/demand_model.py) contains the features, `fit()` and `predict()`.
- [Data preparation and scoring](../src/store/reporting/forecast.py) contains the chronological split and live refit.
- [Benchmark command](../src/store/management/commands/evaluate_demand.py) compares methods without posting transactions.
- [Reorder](../src/store/reporting/replenishment.py) and [expiry](../src/store/reporting/expiry_risk.py) use the same daily predictions.
