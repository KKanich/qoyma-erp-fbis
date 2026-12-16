from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.forms import ProductForm
from store.models import Product, Sale, StockMovement, StockReceipt, Supplier, User
from store.services.adjustments import post_adjustment
from store.services.checkout import CheckoutError, post_sale
from store.services.receiving import receive_stock
from store.tests.factories import make_product


class UnitTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user('unit-manager', role='Manager')
        self.cashier = User.objects.create_user('unit-cashier', role='Cashier')
        self.piece = make_product(name='Chocolate 100g', quantity=Decimal('10'))
        self.bulk = make_product(name='Loose apples', unit='kg', barcode='4870000000289')
        self.supplier = Supplier.objects.create(name='Unit supplier')
        self.expiry = timezone.localdate() + timedelta(days=20)

    def test_piece_default_and_unit_protected_after_use(self):
        self.assertEqual(self.piece.unit, 'pcs')
        self.piece.min_quantity = Decimal('0.07')
        with self.assertRaisesMessage(ValidationError, 'whole quantity'):
            self.piece.save()
        self.piece.refresh_from_db()
        self.piece.unit = 'kg'
        with self.assertRaisesMessage(ValidationError, 'new product'):
            self.piece.save()
        data = {'barcode': '4870000000777', 'name': 'Loose oil', 'category': self.piece.category_id,
                'unit': 'L', 'min_quantity': '0.50', 'sale_price': '200', 'expiry_date': self.expiry}
        self.assertTrue(ProductForm(data).is_valid())
        self.assertFalse(ProductForm(dict(data, unit='pcs')).is_valid())

    def test_sale_rejects_fractional_piece_and_rolls_back_other_lines(self):
        items = [{'barcode': self.bulk.barcode, 'qty': '1.25'},
                 {'barcode': self.piece.barcode, 'qty': '0.07', 'unit': 'kg'}]
        with self.assertRaisesMessage(CheckoutError, 'whole quantity'):
            post_sale(self.cashier, items)
        self.bulk.refresh_from_db()
        self.assertEqual(self.bulk.quantity, 20)
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.post(reverse('pos_checkout'), {'items': items},
                                          content_type='application/json').status_code, 400)
        items[1]['qty'] = '1.00'
        sale = post_sale(self.cashier, items)
        self.assertEqual(sale.items.get(product=self.bulk).quantity, Decimal('1.25'))

    def test_receipt_and_adjustments_validate_before_posting(self):
        line = {'barcode': self.piece.barcode, 'qty': '0.07', 'purchase_price': '15.37', 'expiry_date': self.expiry}
        with self.assertRaisesMessage(ValidationError, 'whole quantity'):
            receive_stock(self.manager, self.supplier, [dict(line, barcode=self.bulk.barcode), line])
        self.assertFalse(StockReceipt.objects.exists())
        with self.assertRaisesMessage(ValidationError, 'whole quantity'):
            post_adjustment(self.piece, expected=10, last_movement=0, after=Decimal('9.93'),
                            actor=self.manager, reason='Damage')
        self.client.force_login(self.manager)
        self.client.post(reverse('app_product', args=[self.piece.pk]),
                         {'qty': '0.07', 'reason': 'damaged', 'expected': '10', 'last_movement': '0'})
        self.assertFalse(StockMovement.objects.exists())
        self.piece.refresh_from_db()
        self.assertEqual(self.piece.quantity, 10)
        self.assertEqual(Product.objects.get(pk=self.bulk.pk).quantity, 20)

    def test_piece_transfer_blocked_in_service_and_manager_form(self):
        from store.services.stock import SALES_FLOOR, StockError, transfer
        from store.stock_models import StockBalance, StockMove

        receive_stock(self.manager, self.supplier, [{
            'barcode': self.piece.barcode, 'qty': '10', 'purchase_price': '10.99', 'expiry_date': self.expiry,
        }])
        stock = StockBalance.objects.get(location__code='backroom')
        with self.assertRaisesMessage(StockError, 'whole quantity'):
            transfer(stock, destination_code=SALES_FLOOR, quantity=Decimal('0.07'), actor=self.manager)
        self.client.force_login(self.manager)
        res = self.client.post(reverse('stock_locations'), {
            'balance': stock.pk, 'quantity': '0.07', 'destination_code': SALES_FLOOR,
        }, follow=True)
        self.assertContains(res, 'whole quantity')
        stock.refresh_from_db()
        self.assertEqual(stock.on_hand, 10)
        stock.on_hand = Decimal('9.93')
        with self.assertRaisesMessage(ValidationError, 'whole quantity'):
            stock.save()
        self.assertFalse(StockMove.objects.filter(kind='transfer').exists())
