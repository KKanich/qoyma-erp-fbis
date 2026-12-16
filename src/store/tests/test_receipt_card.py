"""Checkout returns a receipt (items, total, payment, cashier, time) that the app shows under the sale."""
import json
from decimal import Decimal

from django.test import TestCase

from store.models import User
from store.services.roles import apply_role
from .factories import make_product


class CheckoutReceiptTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user('cashier', password='pass12345', role='Cashier',
                                                first_name='Aigerim', last_name='S')
        apply_role(self.cashier)
        self.milk = make_product(barcode='4870000000011', name='Milk', quantity=Decimal('20.00'))
        self.client.force_login(self.cashier)

    def checkout(self, items, method='Card'):
        return self.client.post('/api/checkout/', json.dumps({'items': items, 'payment_method': method}),
                                content_type='application/json')

    def test_receipt_lists_lines_and_totals(self):
        res = self.checkout([{'barcode': '4870000000011', 'qty': 2}])
        self.assertEqual(res.status_code, 200)
        data = res.json()
        r = data['receipt']
        self.assertEqual(r['number'], data['sale_id'])
        self.assertEqual(r['cashier'], 'Aigerim S')
        self.assertEqual(r['payment'], 'Card')
        self.assertEqual(len(r['items']), 1)
        line = r['items'][0]
        self.assertEqual(line['name'], 'Milk')
        self.assertEqual(Decimal(line['qty']), Decimal('2'))
        self.assertEqual(Decimal(line['subtotal']), Decimal(line['price']) * 2)
        self.assertEqual(Decimal(r['total']), Decimal(line['subtotal']))
        self.assertRegex(r['date'], r'^\d\d\.\d\d\.\d{4}$')
        self.assertRegex(r['time'], r'^\d\d:\d\d$')

    def test_failed_sale_has_no_receipt(self):
        res = self.checkout([{'barcode': '4870000000011', 'qty': 999}])
        self.assertEqual(res.status_code, 400)
        self.assertNotIn('receipt', res.json())

    def test_payment_label_is_translated(self):
        self.client.post('/i18n/setlang/', {'language': 'ru', 'next': '/app/'})
        r = self.checkout([{'barcode': '4870000000011', 'qty': 1}], method='Cash').json()['receipt']
        self.assertEqual(r['payment'], 'Наличные')


class ReceiptPageTests(TestCase):
    """Desktop: every sale has a receipt page; the report lists the day's receipts."""

    def setUp(self):
        self.cashier = User.objects.create_user('cashier', password='pass12345', role='Cashier')
        self.other = User.objects.create_user('cashier2', password='pass12345', role='Cashier')
        self.manager = User.objects.create_user('manager', password='pass12345', role='Manager')
        for u in (self.cashier, self.other, self.manager):
            apply_role(u)
        make_product(barcode='4870000000011', name='Milk', quantity=Decimal('20.00'))
        self.client.force_login(self.cashier)
        res = self.client.post('/api/checkout/', json.dumps({'items': [{'barcode': '4870000000011', 'qty': 2}],
                                                            'payment_method': 'Card'}), content_type='application/json')
        self.sale_id = res.json()['sale_id']

    def test_receipt_page_shows_lines_and_total(self):
        res = self.client.get(f'/sales/{self.sale_id}/receipt/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, f'Receipt #{self.sale_id}')
        self.assertContains(res, 'Milk')
        self.assertContains(res, '1100 ₸')
        self.assertEqual(res['X-Frame-Options'], 'SAMEORIGIN')  # shown in the POS receipt window

    def test_cashier_cannot_open_someone_elses_receipt(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f'/sales/{self.sale_id}/receipt/').status_code, 403)

    def test_report_lists_receipts_with_links(self):
        self.client.force_login(self.manager)
        res = self.client.get('/report/')
        self.assertContains(res, f'/sales/{self.sale_id}/receipt/')
        self.assertEqual(self.client.get(f'/sales/{self.sale_id}/receipt/').status_code, 200)

    def test_report_low_stock_shows_product_names(self):
        make_product(barcode='4870000000099', name='Rare tea', quantity=Decimal('1.00'))
        self.client.force_login(self.manager)
        self.assertContains(self.client.get('/report/'), 'Rare tea')
        self.client.post('/i18n/setlang/', {'language': 'ru', 'next': '/report/'})
        self.assertContains(self.client.get('/report/'), 'Rare tea')  # no RU name -> English fallback

    def test_receipt_word_is_not_stock_receiving_in_russian(self):
        """'Receipt' (sales slip) must not reuse the 'Receipt' = goods receiving translation."""
        self.client.force_login(self.manager)
        self.client.post('/i18n/setlang/', {'language': 'ru', 'next': '/report/'})
        res = self.client.get('/report/')
        self.assertContains(res, '<th>Чек</th>', html=False)
        self.assertNotContains(res, '<th>Приёмка</th>', html=False)

    def test_report_shows_kaspi_qr_label_not_code(self):
        self.client.force_login(self.manager)
        res = self.client.get('/report/')
        self.assertContains(res, '<td>Kaspi QR</td>', html=False)
        self.assertNotContains(res, 'Kaspi_QR')
