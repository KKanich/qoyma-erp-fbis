"""Reproduce the forecast evaluation from store sales without changing any records."""
from collections import defaultdict
from statistics import mean

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from store.models import Product
from store.reporting.demand_model import HORIZON, WINDOW, absolute_error, comparisons, predict_days, training_set
from store.reporting.forecast import histories


class Command(BaseCommand):
    help = 'Report per-product mean absolute errors over 14 unseen days, grouped by unit.'

    def add_arguments(self, parser):
        parser.add_argument('--validation', action='store_true',
                            help='Compare extra candidate models on the preceding 14 days, excluding the final test.')

    def handle(self, *args, **options):
        today = timezone.localdate()
        products = Product.objects.in_bulk()
        series = histories(products, today)
        by_unit = defaultdict(list)
        validation = options['validation']
        self.stdout.write('Validation (earlier window)' if validation else 'Final holdout')
        for pk, obs in sorted(series.items()):
            if validation:
                obs = obs[:-HORIZON]
            train, test = obs[:-HORIZON], obs[-HORIZON:]
            if len(train) < WINDOW + 4:
                continue
            predictions = comparisons(train)
            if validation:
                from sklearn.linear_model import Ridge
                from sklearn.neighbors import KNeighborsRegressor
                from sklearn.pipeline import make_pipeline
                from sklearn.preprocessing import StandardScaler

                candidates = {f'ridge-{a}': Ridge(alpha=a) for a in (1, 5, 15)}
                candidates['knn'] = KNeighborsRegressor(n_neighbors=4, weights='distance')
                X, y = training_set(train)
                for name, estimator in candidates.items():
                    pipeline = make_pipeline(StandardScaler(), estimator)
                    pipeline.fit(X, y)
                    predictions[name] = predict_days(pipeline, train)
            actuals = [value for _, value in test]
            errors = {k: absolute_error(actuals, v) for k, v in predictions.items()}
            unit = products[pk].unit
            by_unit[unit].append(errors)
            self.stdout.write(f'{products[pk].name} ({unit}) {test[0][0]} to {test[-1][0]}   '
                              + '  '.join(f'{name}={mae:.3f}' for name, mae in errors.items()))
        if not by_unit:
            raise CommandError('No eligible products for this window.')
        for unit, rows in by_unit.items():
            self.stdout.write(f'Mean MAE across {len(rows)} products ({unit}/day), equal product weights')
            for name in rows[0]:
                self.stdout.write(f'  {name}: {mean(row[name] for row in rows):.4f}')
