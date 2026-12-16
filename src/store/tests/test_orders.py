from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from store.models import Order, Sale, StockMovement, User
from store.services.checkout import CheckoutError, post_sale
from store.tests.factories import make_product


class RegisterTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user('former-buyer', role='Customer')
        self.cashier = User.objects.create_user('cashier', role='Cashier')
        self.product = make_product(quantity=Decimal('10.00'))

    def test_only_staff_can_sell_and_test_cards_are_excluded_from_pos(self):
        cart = [{'barcode': self.product.barcode, 'qty': '1'}]
        with self.assertRaises(PermissionDenied):
            post_sale(self.customer, cart)
        with self.assertRaisesMessage(CheckoutError, 'Unknown payment method'):
            post_sale(self.cashier, cart, Sale.TEST_PAYMENT)
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_historical_sales_stay_attributed_in_reports(self):
        sale = Sale.objects.create(total_amount=Decimal('125.00'), payment_method=Sale.TEST_PAYMENT)
        order = Order.objects.create(customer=self.customer, is_pickup=False, sale=sale, subtotal=sale.total_amount,
                                     total_amount=sale.total_amount, paid_at=timezone.now(), status=Order.Status.PAID)
        self.client.force_login(User.objects.create_user('manager', role='Manager'))
        self.assertContains(self.client.get('/report/'), self.customer.username)
        self.assertEqual(self.client.post(f'/shop/orders/{order.pk}/pay/').status_code, 403)
        order.refresh_from_db()
        self.assertEqual(order.sale_id, sale.pk)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(Sale.objects.count(), 1)

    def test_register_rejects_totals_outside_decimal_precision(self):
        self.product.sale_price = Decimal('99999999.99')
        self.product.quantity = Decimal('1000.00')
        self.product.save(update_fields=['sale_price', 'quantity'])
        cart = [{'barcode': self.product.barcode, 'qty': '1000'}]
        with self.assertRaisesMessage(CheckoutError, 'Cart total exceeds'):
            post_sale(self.cashier, cart, 'Card')
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('1000.00'))
        self.assertFalse(Sale.objects.exists())
