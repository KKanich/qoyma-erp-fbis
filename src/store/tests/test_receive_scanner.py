"""Receive stock page: one delivery with several scanned products, unknown barcodes, phone pairing."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Product, ReceiptScanSession, StockReceipt, Supplier, User
from store.services.roles import apply_role
from .factories import make_product


class ReceiveDeliveryTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user('manager', password='pass12345', role='Manager')
        apply_role(self.manager)
        self.supplier = Supplier.objects.create(name='Almaty Food', phone='123')
        self.milk = make_product(barcode='4870000000011', name='Milk', quantity=Decimal('20.00'))
        self.bread = make_product(barcode='4870000000035', name='Bread', quantity=Decimal('3.00'))
        self.future = (timezone.localdate() + timedelta(days=10)).isoformat()
        self.client.force_login(self.manager)

    def post(self, rows, supplier=None):
        data = {'supplier': str(supplier or self.supplier.pk), 'barcode': [], 'qty': [], 'price': [], 'expiry': []}
        for barcode, qty, price, expiry in rows:
            data['barcode'].append(barcode)
            data['qty'].append(qty)
            data['price'].append(price)
            data['expiry'].append(expiry)
        return self.client.post(reverse('receive_page'), data)

    def test_several_products_are_one_receipt(self):
        res = self.post([('4870000000011', '10', '400', self.future),
                         ('4870000000035', '5', '120', self.future),
                         ('', '1', '', self.future)])  # empty hand-entry row is ignored
        self.assertContains(res, 'Received 2 products in one delivery')
        self.milk.refresh_from_db()
        self.bread.refresh_from_db()
        self.assertEqual(self.milk.quantity, Decimal('30.00'))
        self.assertEqual(self.bread.quantity, Decimal('8.00'))
        self.assertEqual(StockReceipt.objects.count(), 1)
        self.assertEqual(StockReceipt.objects.get().items.count(), 2)

    def test_one_bad_row_saves_nothing_and_keeps_the_list(self):
        res = self.post([('4870000000011', '10', '400', self.future),
                         ('4870000000035', '0', '120', self.future)])
        self.assertTrue(res.context['error'])
        self.assertEqual(len(res.context['rows']), 2)
        self.milk.refresh_from_db()
        self.assertEqual(self.milk.quantity, Decimal('20.00'))
        self.assertEqual(StockReceipt.objects.count(), 0)

    def test_unknown_barcode_and_empty_delivery_are_rejected(self):
        res = self.post([('4870000009999', '1', '100', self.future)])
        self.assertTrue(res.context['error'])
        res = self.post([])
        self.assertIn('at least one product', res.context['error'])

    def test_page_has_scanner_tools_and_last_purchase_price(self):
        self.post([('4870000000011', '10', '415', self.future)])
        res = self.client.get(reverse('receive_page'))
        self.assertContains(res, 'Scan with phone')
        self.assertContains(res, 'id="phone-qr"')
        self.assertContains(res, 'Open receipt scanner')
        self.assertContains(res, "Scan with this device")
        self.assertEqual(res.context['catalog']['4870000000011']['last_price'], '415.00')

    def test_new_product_from_receiving_returns_with_it(self):
        res = self.client.get(reverse('product_create') + '?barcode=4870000000776&next=receive')
        self.assertEqual(res.context['form']['barcode'].value(), '4870000000776')

    def test_manager_can_pair_a_phone_for_receiving(self):
        res = self.client.post(reverse('scanner_create'), data={'purpose': 'receipt'}, content_type='application/json')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(ReceiptScanSession.objects.get().purpose, 'receipt')
        self.assertIsNone(ReceiptScanSession.objects.get().receipt)

    def test_cashier_cannot_receive(self):
        cashier = User.objects.create_user('cashier', password='pass12345', role='Cashier')
        apply_role(cashier)
        self.client.force_login(cashier)
        self.assertEqual(self.client.get(reverse('receive_page')).status_code, 403)
        self.assertEqual(Product.objects.get(barcode='4870000000011').quantity, Decimal('20.00'))
