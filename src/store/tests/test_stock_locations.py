from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Product, User
from store.stock_models import StockBalance, StockLocation, StockLot, StockMove
from store.tests.factories import make_product


class StockLocationsViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('location-manager', role='Manager')
        cls.cashier = User.objects.create_user('location-cashier', role='Cashier')
        cls.floor, _ = StockLocation.objects.get_or_create(code='sales-floor', defaults={'name': 'Sales floor'})
        cls.backroom, _ = StockLocation.objects.get_or_create(code='backroom', defaults={'name': 'Backroom'})
        product = make_product(unit='L', quantity=Decimal('0.00'))
        today = timezone.localdate()
        cls.fresh = StockLot.objects.create(product=product, expiry_date=today + timedelta(days=1), is_opening=True)
        cls.expired = StockLot.objects.create(product=product, expiry_date=today - timedelta(days=1))
        cls.unknown = StockLot.objects.create(product=product, expiry_date=None, is_opening=True)
        cls.floor_balance = StockBalance.objects.create(lot=cls.fresh, location=cls.floor, on_hand=5, reserved=3)
        cls.expired_balance = StockBalance.objects.create(lot=cls.expired, location=cls.backroom, on_hand=8)
        cls.unknown_balance = StockBalance.objects.create(lot=cls.unknown, location=cls.backroom, on_hand=4)
        Product.objects.filter(pk=product.pk).update(quantity=14)

    def setUp(self):
        self.url = reverse('stock_locations')
        self.client.force_login(self.manager)

    def test_location_and_barcode_filters_show_batch_availability(self):
        page = self.client.get(self.url)
        rows = {balance.pk: balance.available for balance in page.context['page']}
        self.assertEqual(rows, {
            self.floor_balance.pk: Decimal('2.00'),
            self.expired_balance.pk: Decimal('0.00'),
            self.unknown_balance.pk: Decimal('0.00'),
        })
        self.assertContains(page, 'Opening balance')
        self.assertContains(page, '<small class="stock-expired">Expired</small>', html=True)
        self.assertContains(page, 'Expiry unknown')
        filtered = self.client.get(self.url, {'q': self.fresh.product.barcode, 'location': 'sales-floor'})
        self.assertEqual(list(filtered.context['page']), [self.floor_balance])
        self.assertContains(filtered, 'Move to backroom')
        self.assertNotContains(filtered, 'Expiry unknown')
        empty = self.client.get(self.url, {'q': 'missing product'})
        self.assertContains(empty, 'No stock balances match these filters.')

    def test_transfer_keeps_product_total_and_records_movement(self):
        filters = '?q=Milk&location=sales-floor'
        response = self.client.post(f'{self.url}{filters}', {
            'balance': self.floor_balance.pk,
            'destination_code': 'backroom',
            'quantity': '1.25',
        })
        self.assertRedirects(response, f'{self.url}{filters}')
        self.floor_balance.refresh_from_db()
        self.assertEqual(self.floor_balance.on_hand, Decimal('3.75'))
        self.assertEqual(self.floor_balance.reserved, Decimal('3.00'))
        other = StockBalance.objects.get(lot=self.fresh, location=self.backroom)
        self.assertEqual(other.on_hand, Decimal('1.25'))
        self.assertEqual(Product.objects.get(pk=self.fresh.product_id).quantity, Decimal('14.00'))
        move = StockMove.objects.get(kind=StockMove.Kind.TRANSFER)
        self.assertEqual((move.actor, move.from_location, move.to_location), (self.manager, self.floor, self.backroom))
        self.assertContains(self.client.get(self.url), 'location-manager')

    def test_cannot_transfer_reserved_units_or_use_cashier_role(self):
        transfer_form = {'balance': self.floor_balance.pk, 'destination_code': 'backroom', 'quantity': '3'}
        response = self.client.post(self.url, transfer_form)
        self.assertRedirects(response, self.url)
        self.assertFalse(StockBalance.objects.filter(lot=self.fresh, location=self.backroom).exists())
        self.assertFalse(StockMove.objects.filter(kind=StockMove.Kind.TRANSFER).exists())
        self.client.force_login(self.cashier)
        transfer_form['quantity'] = '1'
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, transfer_form).status_code, 403)
        self.assertFalse(StockMove.objects.filter(kind=StockMove.Kind.TRANSFER).exists())
