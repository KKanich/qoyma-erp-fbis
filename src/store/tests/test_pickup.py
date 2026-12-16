from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.test import TestCase

from store.models import CustomerProfile, Order, Sale, StockMovement, User
from store.services.checkout import CheckoutError, post_sale
from store.services.orders import OrderError, advance_order, pay_order, place_order, quote_order
from store.tests.factories import make_product


class CustomerOrderTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user('customer', role='Customer', first_name='Dana')
        self.other = User.objects.create_user('other', role='Customer')
        self.cashier = User.objects.create_user('cashier', role='Cashier')
        CustomerProfile.objects.create(user=self.customer, group=CustomerProfile.Group.REGULARS)
        self.product = make_product()
        self.cart = [{'barcode': self.product.barcode, 'qty': '2', 'unit_price': '1.00'}]

    def test_approved_payment_uses_saved_price_and_applies_stock_only_once(self):
        order = place_order(self.customer, self.cart)
        self.assertEqual(order.status, Order.Status.PLACED)
        self.assertIsNone(order.sale_id)
        self.assertEqual((order.subtotal, order.discount, order.total_amount),
                         (Decimal('1100.00'), Decimal('55.00'), Decimal('1045.00')))
        self.assertEqual(quote_order(self.other, self.cart).total_amount, Decimal('1100.00'))
        self.assertEqual(self.product.quantity, Decimal('20.00'))

        self.product.sale_price = Decimal('600.00')
        self.product.save(update_fields=['sale_price'])
        paid = pay_order(self.customer, order.pk, approve=True)
        retry = pay_order(self.customer, order.pk, approve=True)
        self.product.refresh_from_db()
        self.assertEqual(paid.status, Order.Status.PAID)
        self.assertEqual(paid.sale, retry.sale)
        self.assertEqual(paid.paid_at, retry.paid_at)
        self.assertIsNone(paid.sale.cashier)
        self.assertEqual(paid.sale.actor_label, 'Dana')
        self.assertEqual(paid.sale.payment_method, Sale.TEST_PAYMENT)
        self.assertEqual(paid.sale.total_amount, Decimal('1045.00'))
        line = paid.sale.items.get()
        self.assertEqual((line.unit_price, line.discount, line.subtotal),
                         (Decimal('550.00'), Decimal('55.00'), Decimal('1045.00')))
        self.assertEqual(self.product.quantity, Decimal('18.00'))
        self.assertEqual(Sale.objects.count(), 1)
        movement = StockMovement.objects.get(sale_item=line)
        self.assertEqual(movement.actor, self.customer)
        self.assertEqual(movement.change, Decimal('-2.00'))

    def test_decline_and_foreign_customer_leave_order_unpaid(self):
        order = place_order(self.customer, self.cart)
        with self.assertRaisesMessage(OrderError, 'Test payment declined'):
            pay_order(self.customer, order.pk, approve=False)
        with self.assertRaises(PermissionDenied):
            pay_order(self.other, order.pk, approve=True)
        with self.assertRaises(PermissionDenied):
            place_order(self.cashier, self.cart)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PLACED)
        self.assertIsNone(order.sale_id)
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_insufficient_stock_on_payment_rolls_back_all_lines(self):
        other_product = make_product(barcode='4870000000029')
        order = place_order(self.customer, self.cart + [{'barcode': other_product.barcode, 'qty': '3'}])
        pos_sale = post_sale(self.cashier, [{'barcode': other_product.barcode, 'qty': '18'}])
        with self.assertRaisesMessage(OrderError, 'Insufficient stock'):
            pay_order(self.customer, order.pk, approve=True)
        order.refresh_from_db()
        self.product.refresh_from_db()
        other_product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PLACED)
        self.assertIsNone(order.sale_id)
        self.assertEqual(self.product.quantity, Decimal('20.00'))
        self.assertEqual(other_product.quantity, Decimal('2.00'))
        self.assertEqual(list(Sale.objects.all()), [pos_sale])
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_fulfillment_enforces_roles_and_stages_without_deducting_again(self):
        order = place_order(self.customer, self.cart)
        with self.assertRaises(OrderError):
            advance_order(self.cashier, order.pk, Order.Status.PACKED)
        paid = pay_order(self.customer, order.pk, approve=True)
        with self.assertRaises(PermissionDenied):
            advance_order(self.customer, order.pk, Order.Status.PACKED)
        with self.assertRaises(OrderError):
            advance_order(self.cashier, order.pk, Order.Status.COLLECTED)
        packed = advance_order(self.cashier, order.pk, Order.Status.PACKED)
        collected = advance_order(self.cashier, order.pk, Order.Status.COLLECTED)
        repeated = advance_order(self.cashier, order.pk, Order.Status.COLLECTED)
        self.assertEqual(repeated.collected_at, collected.collected_at)
        self.assertLessEqual(paid.paid_at, packed.packed_at)
        self.assertLessEqual(packed.packed_at, collected.collected_at)
        self.assertEqual(pay_order(self.customer, order.pk, approve=True).status, Order.Status.COLLECTED)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('18.00'))
        self.assertEqual(StockMovement.objects.count(), 1)

    def test_customer_quote_combines_duplicate_barcodes_and_never_oversells(self):
        with self.assertRaisesMessage(OrderError, 'Insufficient stock'):
            quote_order(self.customer, self.cart + [{'barcode': self.product.barcode, 'qty': '19'}])
        with self.assertRaisesMessage(OrderError, 'Invalid quantity'):
            place_order(self.customer, [{'barcode': self.product.barcode, 'qty': 'NaN'}])
        with self.assertRaisesMessage(CheckoutError, 'Unknown payment method'):
            post_sale(self.cashier, self.cart, Sale.TEST_PAYMENT)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(Sale.objects.exists())

    def test_both_sales_channels_reject_totals_outside_decimal_precision(self):
        self.product.sale_price = Decimal('99999999.99')
        self.product.quantity = Decimal('1000.00')
        self.product.save(update_fields=['sale_price', 'quantity'])
        cart = [{'barcode': self.product.barcode, 'qty': '1000'}]
        with self.assertRaisesMessage(OrderError, 'Cart total exceeds'):
            place_order(self.customer, cart)
        with self.assertRaisesMessage(CheckoutError, 'Cart total exceeds'):
            post_sale(self.cashier, cart, 'Card')
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('1000.00'))
        self.assertFalse(Sale.objects.exists())

    def test_piece_rules_before_aggregation_and_measured_checkout(self):
        with self.assertRaisesMessage(OrderError, 'whole quantity'):
            quote_order(self.customer, [{'barcode': self.product.barcode, 'qty': '0.50'}] * 2)
        self.client.force_login(self.customer)
        url = f'/shop/cart/{self.product.pk}/'
        response = self.client.post(url, {'action': 'add', 'quantity': '0.07'}, follow=True)
        self.assertContains(response, 'whole quantity')
        self.assertFalse(self.client.session.get('qoyma_cart'))
        bulk = make_product(barcode='4870000000289', unit='kg')
        order = place_order(self.customer, [{'barcode': bulk.barcode, 'qty': '0.35'}])
        paid = pay_order(self.customer, order.pk, approve=True)
        self.assertEqual(paid.sale.items.get().quantity, Decimal('0.35'))
        self.assertEqual(order.lines.get().stock_reservations.get().quantity, Decimal('0.35'))

    def test_no_delivery_transition_or_payment_on_archived_orders(self):
        order = place_order(self.customer, self.cart)
        with self.assertRaisesMessage(OrderError, 'Unknown order status'):
            advance_order(self.cashier, order.pk, 'delivered')
        Order.objects.filter(pk=order.pk).update(is_pickup=False)
        self.client.force_login(self.customer)
        page = self.client.get(f'/shop/orders/{order.pk}/')
        self.assertContains(page, 'Archived order')
        self.assertNotContains(page, 'Approve test payment')
        self.assertEqual(self.client.post(f'/shop/orders/{order.pk}/pay/', {'result': 'approve'}).status_code, 404)
        with self.assertRaises(PermissionDenied):
            pay_order(self.customer, order.pk, approve=True)
        self.client.force_login(self.cashier)
        self.assertNotContains(self.client.get('/shop/fulfillment/?status=all'), f'Order #{order.pk}')
        self.assertEqual(self.client.post(f'/shop/fulfillment/{order.pk}/advance/', {'status': 'packed'}).status_code, 404)
        self.assertFalse(Sale.objects.exists())
