from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from store.models import Order, Sale, StockMovement, StockReceipt, Supplier, User
from store.services.checkout import CheckoutError, post_sale
from store.services.orders import OrderError, advance_order, packing_reference, pay_order, place_order
from store.services.receiving import receive_stock
from store.services.stock import BACKROOM, SALES_FLOOR
from store.stock_models import StockBalance, StockMove, StockReservation
from store.tests.factories import make_product


class StockCheckoutTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user('batch-manager', role='Manager')
        self.cashier = User.objects.create_user('batch-cashier', role='Cashier')
        self.customer = User.objects.create_user('batch-customer', role='Customer')
        self.supplier = Supplier.objects.create(name='Batch supplier')
        self.product = make_product(quantity=0)
        self.today = timezone.localdate()

    def receive(self, quantity, expiry, location_code=BACKROOM):
        receipt = receive_stock(self.manager, self.supplier, [{
            'barcode': self.product.barcode,
            'qty': quantity,
            'purchase_price': '99',
            'expiry_date': expiry,
        }], location_code=location_code)
        return StockBalance.objects.get(lot__receipt_line__stock_receipt=receipt)

    def pick_reference(self, order):
        reservations = StockReservation.objects.filter(order_line__order=order, closed_at__isnull=True)
        return packing_reference(reservations)

    def items(self, quantity):
        return [{'barcode': self.product.barcode, 'qty': quantity}]

    def test_receiving_rejects_subunit_precision_without_opening_a_batch(self):
        with self.assertRaises(ValidationError):
            self.receive('0.011', self.today)
        self.assertFalse(StockReceipt.objects.exists())
        self.assertFalse(StockBalance.objects.exists())

    def test_pos_sells_earliest_floor_expiry_even_when_backroom_expires_first(self):
        newer = self.receive(3, self.today + timedelta(days=7), SALES_FLOOR)
        older = self.receive(2, self.today + timedelta(days=1), SALES_FLOOR)
        backroom = self.receive(5, self.today, BACKROOM)
        sale = post_sale(self.cashier, self.items(3))

        newer.refresh_from_db()
        older.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((older.on_hand, newer.on_hand), (0, 2))
        self.assertEqual((older.reserved, newer.reserved), (0, 0))
        backroom.refresh_from_db()
        self.assertEqual(backroom.on_hand, 5)
        self.assertEqual(self.product.quantity, 7)
        sold = StockMove.objects.filter(kind=StockMove.Kind.SALE).order_by('pk')
        self.assertEqual(list(sold.values_list('lot_id', 'from_location__code', 'quantity')), [
            (older.lot_id, SALES_FLOOR, 2), (newer.lot_id, SALES_FLOOR, 1),
        ])
        self.assertEqual(StockMovement.objects.get(sale_item__sale=sale).change, -3)

    def test_duplicate_lines_cannot_spill_into_backroom_or_sell_reserved_units(self):
        self.product.unit = 'kg'
        self.product.save(update_fields=['unit'])
        shelf = self.receive(3, self.today, SALES_FLOOR)
        shelf.reserved = Decimal('0.50')
        shelf.save(update_fields=['reserved'])
        backroom = self.receive(10, self.today)
        with self.assertRaisesMessage(CheckoutError, 'sales floor'):
            post_sale(self.cashier, self.items(2) + self.items(1))
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(StockMove.objects.filter(kind=StockMove.Kind.SALE).exists())
        self.assertFalse(StockMovement.objects.filter(sale_item__isnull=False).exists())
        shelf.refresh_from_db()
        backroom.refresh_from_db()
        self.assertEqual((shelf.on_hand, backroom.on_hand), (3, 10))

    def test_payment_reserves_lots_and_only_packing_removes_physical_stock(self):
        newer = self.receive(3, self.today + timedelta(days=7), BACKROOM)
        older = self.receive(2, self.today, SALES_FLOOR)
        order = place_order(self.customer, self.items(3))
        self.assertFalse(StockReservation.objects.exists())
        with self.assertRaisesMessage(OrderError, 'Test payment declined'):
            pay_order(self.customer, order.pk, approve=False)
        self.assertFalse(StockReservation.objects.exists())

        paid = pay_order(self.customer, order.pk, approve=True)
        self.assertEqual(pay_order(self.customer, order.pk, approve=True).sale_id, paid.sale_id)
        self.assertEqual(Sale.objects.count(), 1)
        older.refresh_from_db()
        newer.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((older.on_hand, older.reserved), (2, 2))
        self.assertEqual((newer.on_hand, newer.reserved), (3, 1))
        self.assertEqual(self.product.quantity, 2)
        with self.assertRaisesMessage(CheckoutError, 'Insufficient stock'):
            post_sale(self.cashier, self.items(3))

        packed = advance_order(self.cashier, order.pk, Order.Status.PACKED)
        self.assertEqual(advance_order(self.cashier, order.pk, Order.Status.PACKED).packed_at,
                         packed.packed_at)
        advance_order(self.cashier, order.pk, Order.Status.COLLECTED)
        older.refresh_from_db()
        newer.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((older.on_hand, older.reserved), (0, 0))
        self.assertEqual((newer.on_hand, newer.reserved), (2, 0))
        self.assertEqual(self.product.quantity, 2)
        self.assertEqual(StockMovement.objects.filter(sale_item__sale=paid.sale_id).count(), 1)

    def test_expired_reservation_is_reallocated_or_packing_leaves_order_paid(self):
        older = self.receive(2, self.today)
        order = place_order(self.customer, self.items(2))
        pay_order(self.customer, order.pk, approve=True)
        tomorrow = self.today + timedelta(days=1)

        with patch('store.services.stock.timezone.localdate', return_value=tomorrow):
            with self.assertRaises(OrderError):
                advance_order(self.cashier, order.pk, Order.Status.PACKED)
        order.refresh_from_db()
        older.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual((older.on_hand, older.reserved), (2, 2))

        newer = self.receive(2, tomorrow)
        with patch('store.services.stock.timezone.localdate', return_value=tomorrow):
            refreshed = advance_order(self.cashier, order.pk, Order.Status.PACKED)
            self.assertEqual(refreshed.status, Order.Status.PAID)
            self.assertIsNone(refreshed.packed_at)
            self.assertTrue(refreshed.packing_reallocated)
            older.refresh_from_db()
            newer.refresh_from_db()
            self.assertEqual((older.on_hand, older.reserved), (2, 0))
            self.assertEqual((newer.on_hand, newer.reserved), (2, 2))
            packed = advance_order(self.cashier, order.pk, Order.Status.PACKED)
        older.refresh_from_db()
        newer.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(packed.status, Order.Status.PACKED)
        self.assertEqual((older.on_hand, older.reserved), (2, 0))
        self.assertEqual((newer.on_hand, newer.reserved), (0, 0))
        self.assertEqual(self.product.quantity, Decimal('2.00'))

    def test_reallocation_can_top_up_an_already_reserved_fresh_balance(self):
        older = self.receive(2, self.today)
        tomorrow = self.today + timedelta(days=1)
        newer = self.receive(4, tomorrow)
        order = place_order(self.customer, self.items(3))
        pay_order(self.customer, order.pk, approve=True)
        newer.refresh_from_db()
        self.assertEqual(newer.reserved, 1)
        original_pick = self.pick_reference(order)

        with patch('store.services.stock.timezone.localdate', return_value=tomorrow):
            refreshed = advance_order(self.cashier, order.pk, Order.Status.PACKED,
                                      expected_pick_reference=original_pick)
            self.assertTrue(refreshed.packing_reallocated)
            retry = advance_order(self.cashier, order.pk, Order.Status.PACKED,
                                  expected_pick_reference=original_pick)
            self.assertEqual(retry.status, Order.Status.PAID)
            self.assertTrue(retry.packing_reallocated)
            newer.refresh_from_db()
            self.assertEqual((newer.on_hand, newer.reserved), (4, 3))
            packed = advance_order(self.cashier, order.pk, Order.Status.PACKED,
                                   expected_pick_reference=self.pick_reference(order))
            retry_after_pack = advance_order(self.cashier, order.pk, Order.Status.PACKED,
                                             expected_pick_reference=original_pick)
            self.assertEqual(retry_after_pack.packed_at, packed.packed_at)
        older.refresh_from_db()
        newer.refresh_from_db()
        self.assertEqual(packed.status, Order.Status.PACKED)
        self.assertEqual((older.on_hand, older.reserved), (2, 0))
        self.assertEqual((newer.on_hand, newer.reserved), (1, 0))
        self.assertEqual(StockReservation.objects.filter(
            order_line__order=order, closed_at__isnull=True,
        ).count(), 0)
