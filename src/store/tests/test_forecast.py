from datetime import datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Sale, SaleItem, User
from store.reporting.forecast import demand_forecast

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
        self.record_sale(self.today, 1000)

        result = demand_forecast(self.product, self.today)
        self.assertEqual(result['training_days'], 28)
        self.assertEqual(result['holdout_days'], 14)
        self.assertEqual(result['model_mae'], Decimal(10))
        self.assertEqual(result['history_end'], self.today - timedelta(days=1))
        self.assertAlmostEqual(result['prediction'], Decimal(self.today.weekday() + 1) + Decimal(20) / 6)

    def test_forecast_requires_management_role_and_reports_sparse_history(self):
        url = reverse('forecast_page')
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.manager)
        response = self.client.get(url, {'product': self.product.pk})
        self.assertContains(response, 'at least 42 completed days')
