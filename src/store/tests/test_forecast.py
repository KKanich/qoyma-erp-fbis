from datetime import datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Sale, SaleItem, User
from store.reporting.forecast import daily_predictions, demand_forecast, forecast_lead_time

from .factories import make_product


class DemandForecastTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('forecast-manager', role='Manager')
        cls.cashier = User.objects.create_user('forecast-cashier', role='Cashier')
        cls.product = make_product()
        cls.today = timezone.localdate()

    def record_sale(self, day, quantity):
        sale = Sale.objects.create(cashier=self.cashier, total_amount=self.product.sale_price * quantity)
        moment = timezone.make_aware(datetime.combine(day, time(12)))
        Sale.objects.filter(pk=sale.pk).update(created_at=moment)
        SaleItem.objects.create(
            sale=sale, product=self.product, quantity=quantity,
            unit_price=self.product.sale_price, subtotal=self.product.sale_price * quantity,
        )

    def test_holdout_is_scored_without_using_holdout_or_incomplete_today_in_training(self):
        for days_ago in range(42, 0, -1):
            day = self.today - timedelta(days=days_ago)
            units = day.weekday() + 1 + (10 if days_ago <= 14 else 0)
            self.record_sale(day, units)
        original = demand_forecast(self.product, self.today)
        self.record_sale(self.today, 1000)

        result = demand_forecast(self.product, self.today)
        self.assertEqual(result['training_days'], 28)
        self.assertEqual(result['holdout_days'], 14)
        self.assertEqual(result['training_rows'], 14)
        self.assertEqual(result['weekday_mae'], Decimal(10))
        self.assertEqual(result['history_end'], self.today - timedelta(days=1))
        self.assertEqual(result['evaluation'], original['evaluation'])
        self.assertEqual(result['prediction'], original['prediction'])
        self.assertTrue(all(1 <= row['model'] <= 7 for row in result['evaluation']))
        # Perturb the first hidden label. A fixed-origin evaluation must not use
        # that actual value as a lag or in a scaler for any later forecast.
        self.record_sale(self.today - timedelta(days=14), 500)
        changed = demand_forecast(self.product, self.today)
        for key in ('model', 'weekday', 'baseline'):
            self.assertEqual([row[key] for row in result['evaluation']],
                             [row[key] for row in changed['evaluation']])
        self.assertGreater(changed['model_mae'], result['model_mae'])

    def test_report_reorder_and_live_predictions_use_the_same_dates(self):
        for ago in range(64, 0, -1):
            self.record_sale(self.today - timedelta(days=ago), 2 + ago % 5)
        result = demand_forecast(self.product, self.today)
        pk = self.product.pk
        predictions = daily_predictions([pk], self.today)[pk]
        self.assertEqual([row['units'] for row in result['week']], list(predictions[:7]))
        self.assertEqual(result['week_total'], sum(predictions[:7]))
        self.assertEqual(forecast_lead_time({pk: 3}, self.today)[pk], sum(predictions[:3]))
        self.assertEqual(forecast_lead_time({pk: 23}, self.today)[pk],
                         sum(predictions) + sum(predictions[-7:]) + sum(predictions[7:9]))
        self.client.force_login(self.manager)
        for code, expected in [('en', 'How Extra Trees learns'), ('ru', 'Как обучается Extra Trees'),
                               ('kk', 'Extra Trees қалай үйренеді')]:
            self.client.cookies['django_language'] = code
            page = self.client.get(reverse('forecast_page'), {'product': pk})
            self.assertContains(page, expected)
            self.assertContains(page, 'Extra Trees MAE')
            self.assertEqual(len(page.context['forecast']['evaluation']), 14)

    def test_forecast_requires_management_role_and_reports_sparse_history(self):
        url = reverse('forecast_page')
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.manager)
        response = self.client.get(url, {'product': self.product.pk})
        self.assertContains(response, 'at least 42 completed days')
