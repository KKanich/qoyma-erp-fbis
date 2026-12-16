from datetime import datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Sale, SaleItem, User
from store.reporting.expiry_risk import expiry_risk
from store.reporting.forecast import MIN_HISTORY_DAYS
from store.stock_models import StockBalance, StockLocation, StockLot

from .factories import make_product


class ExpiryRiskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.localdate()
        cls.product = make_product(quantity=0, min_quantity=20)
        cls.cashier = User.objects.create_user('expiry-cashier', role='Cashier')
        cls.manager = User.objects.create_user('expiry-manager', role='Manager')
        cls.floor, _ = StockLocation.objects.get_or_create(
            code='sales-floor', defaults={'name': 'Sales floor'},
        )
        cls.backroom, _ = StockLocation.objects.get_or_create(
            code='backroom', defaults={'name': 'Backroom'},
        )

    def record_sales(self, days, units):
        for day in days:
            amount = self.product.sale_price * units
            sale = Sale.objects.create(cashier=self.cashier, total_amount=amount)
            moment = timezone.make_aware(datetime.combine(day, time(12)))
            Sale.objects.filter(pk=sale.pk).update(created_at=moment)
            SaleItem.objects.create(
                sale=sale, product=self.product, quantity=units,
                unit_price=self.product.sale_price, subtotal=amount,
            )

    def train(self, units):
        days = (self.today - timedelta(days=ago) for ago in range(1, MIN_HISTORY_DAYS + 1))
        self.record_sales(days, units)

    def balance(self, expiry, on_hand, *, location=None, reserved=0):
        lot = StockLot.objects.create(product=self.product, expiry_date=expiry)
        return StockBalance.objects.create(
            lot=lot, location=location or self.backroom, on_hand=on_hand, reserved=reserved,
        )

    def test_forecast_obeys_expiry_order_locations_reservations_and_sales_today(self):
        self.train(3)
        self.record_sales([self.today], 1)
        back = self.balance(self.today, 6, reserved=2)
        floor = self.balance(self.today, 2, location=self.floor)
        next_batch = self.balance(self.today + timedelta(days=1), 5, location=self.floor)
        result = expiry_risk(self.today)

        self.assertEqual(result['candidate_count'], 3)
        self.assertEqual(result['without_history_count'], 0)
        self.assertEqual(
            [(row['balance'].pk, row['available'], row['at_risk']) for row in result['rows']],
            [(back.pk, Decimal('4'), Decimal('4')), (next_batch.pk, Decimal('5'), Decimal('2'))],
        )
        floor.refresh_from_db()
        back.refresh_from_db()
        self.assertEqual(floor.on_hand, Decimal('2'))
        self.assertEqual((back.on_hand, back.reserved), (Decimal('6'), Decimal('2')))

    def test_stronger_historical_demand_changes_the_expiry_forecast(self):
        self.train(1)
        self.balance(self.today, 4)
        low_demand = expiry_risk(self.today)['rows']
        self.assertEqual(low_demand[0]['at_risk'], Decimal('3'))
        SaleItem.objects.filter(product=self.product).update(quantity=4)
        self.assertEqual(expiry_risk(self.today)['rows'], [])

    def test_sparse_history_and_ineligible_batches_are_distinguished(self):
        cutoff = self.today + timedelta(days=7)
        self.balance(cutoff, 3)
        self.balance(cutoff + timedelta(days=1), 3)
        self.balance(self.today - timedelta(days=1), 5)
        self.balance(None, 5)
        self.balance(self.today, 5, reserved=5)
        result = expiry_risk(self.today)

        self.assertEqual(result['cutoff'], cutoff)
        self.assertEqual(result['candidate_count'], 1)
        self.assertEqual(result['without_history_count'], 1)
        self.assertEqual(result['rows'], [])

    def test_manager_can_review_affected_location_and_still_see_reorder_suggestions(self):
        self.train(2)
        batch = self.balance(self.today, 5)
        url = reverse('replenishment')
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.manager)
        response = self.client.get(url)

        self.assertContains(response, 'Batch expiry forecast')
        self.assertContains(response, 'Low-stock reorder suggestions')
        self.assertContains(response, f'#{batch.lot_id}')
        self.assertContains(
            response, f'{reverse("stock_locations")}?q={self.product.barcode}&amp;location=backroom',
        )
        self.assertEqual(response.context['expiry_risk']['rows'][0]['at_risk'], Decimal('3'))
        self.assertEqual(response.context['rows'][0]['product'], self.product)
