"""Per-product supervised learning for daily sales. No database or clock access here."""
from datetime import timedelta
from decimal import Decimal
from functools import lru_cache
from statistics import mean

WINDOW = 14
HORIZON = 14
TREES = 40


def features(day, history):
    """16 predictors known before day starts, oldest lag first.

    Weekday flags avoid treating Sunday as six times Monday. The lag vector
    lets the trees learn replenishment cycles that are shorter than a week.
    """
    if len(history) < WINDOW:
        raise ValueError("Feature engineering requires two completed weeks.")
    last_week = history[-7:]
    recent = sum(last_week) / 7
    previous = sum(history[-14:-7]) / 7
    return [
        *(int(day.weekday() == index) for index in range(7)),
        *last_week, recent, recent - previous,
    ]


def training_set(observations):
    """Each row ends just before its label. The first 14 days supply context."""
    units = [float(value) for _, value in observations]
    X_train = [
        features(observations[i][0], units[i - WINDOW:i])
        for i in range(WINDOW, len(units))
    ]
    return X_train, units[WINDOW:]


def predict_days(model, observations):
    """Fixed-origin forecast. Later days may see earlier predictions, never future sales."""
    history = [float(value) for _, value in observations[-WINDOW:]]
    last_day = observations[-1][0]
    for offset in range(1, HORIZON + 1):
        x = features(last_day + timedelta(days=offset), history)
        prediction = max(0.0, float(model.predict([x])[0]))
        history.append(prediction)
    # Remove floating-point noise before money/quantity code rounds units up.
    return tuple(Decimal(str(round(value, 8))) for value in history[-HORIZON:])


@lru_cache(maxsize=256)
def predict_sales(observations):
    """Cache only immutable input history and predictions, never fitted estimators.

    A changed date or corrected sale automatically produces a different key.
    """
    from sklearn.ensemble import ExtraTreesRegressor

    X_train, y_train = training_set(observations)
    model = ExtraTreesRegressor(n_estimators=TREES, random_state=1, n_jobs=1)
    model.fit(X_train, y_train)
    return predict_days(model, observations)


def comparisons(training):
    """Compare all methods at the exact same cutoff and forecast horizon."""
    weekdays = [mean(value for day, value in training if day.weekday() == i) for i in range(7)]
    first = training[-1][0] + timedelta(days=1)
    return {
        'model': predict_sales(tuple(training)),
        'weekday': tuple(weekdays[(first.weekday() + i) % 7] for i in range(HORIZON)),
        'baseline': (mean(value for _, value in training[-7:]),) * HORIZON,
    }


def absolute_error(actuals, predicted):
    return mean(abs(y - p) for y, p in zip(actuals, predicted, strict=True))
