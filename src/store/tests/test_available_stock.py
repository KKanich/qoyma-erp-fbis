import json
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Sale, Supplier, User
from store.services.receiving import receive_stock
from store.services.stock import transfer
from store.stock_models import StockLot

from .factories import make_product


class AvailableStockAlertTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user('lot-manager', role='Manager')
        self.cashier = User.objects.create_user('lot-cashier', role='Cashier')
        self.product = make_product(quantity=0, min_quantity=2)
        self.supplier = Supplier.objects.create(name='Lot supplier')
        today = timezone.localdate()

        def supply(units, expiry):
            receipt = receive_stock(self.manager, self.supplier, [{
                'barcode': self.product.barcode,
                'qty': units,
                'purchase_price': '5.00',
                'expiry_date': expiry,
            }])
            return StockLot.objects.get(receipt_line__stock_receipt=receipt)

        self.old = supply('4', today)
        self.fresh = supply('2', today + timedelta(days=10))
        transfer(self.old.balances.get(), destination_code='sales-floor', quantity=Decimal('1'), actor=self.manager)
        StockLot.objects.filter(pk=self.old.pk).update(expiry_date=today - timedelta(days=1))

    def test_expired_units_trigger_low_stock_and_cannot_be_sold(self):
        self.client.force_login(self.manager)
        alerts = self.client.get(reverse('dashboard_alerts')).json()
        expired = [row for row in alerts['expiry_alerts'] if row['lot_id'] == self.old.pk]
        self.assertEqual({row['location'] for row in expired}, {'Sales floor', 'Backroom'})
        self.assertEqual(sum(Decimal(row['qty']) for row in expired), 4)
        self.assertEqual(alerts['low_stock_alerts'][0]['qty'], '2.00')
        dashboard = self.client.get(reverse('report_page')).context['s']
        self.assertEqual(dashboard['low_stock'][0]['quantity'], Decimal('2.00'))

        self.client.force_login(self.cashier)
        url = reverse('pos_checkout')
        data = {'items': [{'barcode': self.product.barcode, 'qty': 3}]}
        refused = self.client.post(url, json.dumps(data), content_type='application/json')
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(Sale.objects.count(), 0)
        data['items'][0]['qty'] = 2
        self.assertEqual(self.client.post(url, json.dumps(data), content_type='application/json').status_code, 400)
        transfer(self.fresh.balances.get(), destination_code='sales-floor', quantity=2, actor=self.manager)
        paid = self.client.post(url, json.dumps(data), content_type='application/json')
        self.assertEqual(paid.status_code, 200)
        self.assertEqual(self.fresh.balances.get(location__code="sales-floor").on_hand, 0)
        self.assertEqual(sum(row.on_hand for row in self.old.balances.all()), 4)

    def test_alerts_page_shows_the_same_stock_as_the_api(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse('alerts_page'))
        self.assertContains(response, 'Stock alerts')
        self.assertContains(response, 'Reorder suggestions')
        self.assertContains(response, 'Expired')
        self.assertContains(response, f'href="{reverse("alerts_page")}"')
        self.assertContains(response, 'href="#expiry-alerts-heading"')
        self.assertNotContains(response, f'href="{reverse("dashboard_alerts")}"')
        self.assertContains(response, f"{reverse('stock_locations')}?q={self.product.barcode}")
        api = self.client.get(reverse('dashboard_alerts')).json()
        self.assertEqual(response.context['low_stock_alerts'], api['low_stock_alerts'])
        self.assertEqual(response.context['expiry_alerts'], api['expiry_alerts'])
        self.assertEqual(self.client.post(reverse('alerts_page')).status_code, 405)

        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse('alerts_page')).status_code, 403)

    def test_counting_one_location_preserves_other_balances(self):
        self.client.force_login(self.manager)
        shelf = self.old.balances.get(location__code='sales-floor')
        url = reverse('adjust_stock', args=[self.product.pk]) + f'?balance={shelf.pk}'
        form = self.client.get(url).context['form']
        response = self.client.post(url, {
            'expected': '1.00', 'counted': '0.00', 'reason': 'Expired stock',
            'last_movement': form.initial['last_movement'],
        })
        self.assertRedirects(response, reverse('inventory_audit'), fetch_redirect_response=False)
        shelf.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(shelf.on_hand, 0)
        self.assertEqual(self.old.balances.get(location__code='backroom').on_hand, 3)
        self.assertEqual(self.fresh.balances.get().on_hand, 2)
        self.assertEqual(self.product.quantity, 5)

    def test_restock_threshold_is_separate_from_store_low_stock(self):
        self.client.force_login(self.manager)
        today = timezone.localdate()
        receive_stock(self.manager, self.supplier, [{
            'barcode': self.product.barcode, 'qty': '3', 'purchase_price': '5.00',
            'expiry_date': today + timedelta(days=15),
        }], location_code='sales-floor')
        alerts = reverse('dashboard_alerts')
        self.assertEqual(self.client.get(alerts).json()['restock_alerts'], [])
        self.client.force_login(self.cashier)
        for route in ('pos_page', 'app_sell'):
            response = self.client.get(reverse(route))
            self.assertEqual(response.context['products_json'][self.product.barcode]['stock'], '3.00')
            self.assertNotContains(response, 'Restock from backroom')
        self.assertContains(self.client.get('/'), (today + timedelta(days=15)).isoformat())
        self.assertEqual(self.client.get(alerts).status_code, 403)
        result = self.client.post(reverse('pos_checkout'), {'items': [
            {'barcode': self.product.barcode, 'qty': '1'},
        ]}, content_type='application/json')
        self.assertEqual(result.status_code, 200)

        self.client.force_login(self.manager)
        data = self.client.get(alerts).json()
        self.assertEqual(data['low_stock_alerts'], [])
        self.assertEqual(len(data['restock_alerts']), 1)
        row = data['restock_alerts'][0]
        self.assertEqual((row['floor_qty'], row['backroom_qty'], row['min_qty']), ('2.00', '2.00', '2.00'))
        self.assertEqual(row['next_expiry'], self.fresh.expiry_date.isoformat())
        self.assertContains(self.client.get(reverse('report_page')), 'Restock <span>1</span>')
        self.assertEqual(self.client.get(alerts, {'only': 'restock_count'}).json(), {'restock_count': 1})
        self.assertEqual(self.client.get(reverse('app_home')).context['restock_count'], 1)
        self.assertContains(self.client.get(reverse('alerts_page')), 'Choose batch')
        location = reverse('stock_locations') + f'?q={self.product.barcode}&location=backroom&available=1'
        self.assertEqual([b.lot_id for b in self.client.get(location).context['page']], [self.fresh.pk])
        self.client.post(location, {'balance': self.fresh.balances.get().pk,
                                    'destination_code': 'sales-floor', 'quantity': '1'})
        self.assertEqual(self.client.get(alerts).json()['restock_alerts'], [])
        self.assertEqual(self.client.get(reverse('app_sell')).context['products_json'][self.product.barcode]['stock'], '3.00')

    def test_expired_undated_and_reserved_backroom_units_do_not_trigger_transfer(self):
        self.client.force_login(self.manager)
        self.fresh.balances.update(reserved=2)
        # A legacy undated lot cannot come through the current receiving form.
        unknown = StockLot.objects.create(product=self.product)
        unknown.balances.create(location=self.fresh.balances.get().location, on_hand=10)
        self.assertEqual(self.client.get(reverse('dashboard_alerts')).json()['restock_alerts'], [])
