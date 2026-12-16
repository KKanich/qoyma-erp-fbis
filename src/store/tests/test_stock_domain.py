
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from store.models import Order, StockReceipt, StockReceiptItem, Supplier, User
from store.services.stock import (
    BACKROOM,
    SALES_FLOOR,
    StockError,
    adjust_product,
    consume,
    ensure_opening,
    quantity_available,
    receive_line,
    transfer,
    with_available_stock,
)
from store.stock_models import StockBalance, StockMove, StockReservation

from .factories import make_product


class StockDomainTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.manager = User.objects.create_user('inventory-manager', role='Manager')
        self.customer = User.objects.create_user('inventory-customer', role='Customer')
        self.product = make_product(unit='L', quantity=Decimal('0.00'))
        self.supplier = Supplier.objects.create(name='Inventory supplier')

    def receipt_line(self, quantity, expiry):
        receipt = StockReceipt.objects.create(supplier=self.supplier, received_by=self.manager)
        return StockReceiptItem.objects.create(
            stock_receipt=receipt, product=self.product, quantity=quantity,
            purchase_price=Decimal('1.00'), expiry_date=expiry,
        )

    def test_receipt_identity_and_fefo_survive_a_location_transfer(self):
        earlier_line = self.receipt_line(Decimal('5.25'), self.today + timedelta(days=1))
        earlier = receive_line(earlier_line, actor=self.manager)
        later = receive_line(
            self.receipt_line(Decimal('4.75'), self.today + timedelta(days=8)), actor=self.manager,
        )
        self.assertEqual(receive_line(earlier_line, actor=self.manager), earlier)
        move = transfer(
            earlier.balances.get(), destination_code=SALES_FLOOR, quantity=Decimal('1.25'), actor=self.manager,
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('10.00'))
        self.assertEqual(move.lot_id, earlier.pk)
        self.assertEqual((move.from_location.code, move.to_location.code), (BACKROOM, SALES_FLOOR))

        with self.assertRaisesMessage(StockError, 'sales floor'):
            consume(self.product, Decimal('2.50'), actor=self.manager)
        transfer(later.balances.get(), destination_code=SALES_FLOOR, quantity=Decimal('2.00'), actor=self.manager)
        consume(self.product, Decimal('2.50'), actor=self.manager)
        self.assertEqual(earlier.balances.get(location__code=SALES_FLOOR).on_hand, Decimal('0.00'))
        self.assertEqual(earlier.balances.get(location__code=BACKROOM).on_hand, Decimal('4.00'))
        self.assertEqual(later.balances.get(location__code=SALES_FLOOR).on_hand, Decimal('0.75'))
        self.assertEqual(later.balances.get(location__code=BACKROOM).on_hand, Decimal('2.75'))
        self.assertEqual(quantity_available(self.product), Decimal('7.50'))
        deductions = StockMove.objects.filter(kind=StockMove.Kind.SALE)
        self.assertEqual({stock_move.lot_id for stock_move in deductions}, {earlier.pk, later.pk})
        self.assertEqual(deductions.count(), 2)

    def test_expired_and_undated_receipts_remain_physical_without_becoming_available(self):
        receive_line(self.receipt_line(Decimal('3.00'), self.today - timedelta(days=1)), actor=self.manager)
        receive_line(self.receipt_line(Decimal('2.00'), None), actor=self.manager)
        receive_line(self.receipt_line(Decimal('1.25'), self.today), actor=self.manager)

        self.product.refresh_from_db()
        annotated = with_available_stock(type(self.product).objects.all(), self.today).get(pk=self.product.pk)
        self.assertEqual(annotated.available_quantity, Decimal('1.25'))
        self.assertEqual(self.product.quantity, Decimal('6.25'))
        with self.assertRaisesMessage(StockError, 'Insufficient stock'):
            consume(self.product, Decimal('2.00'), actor=self.manager)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('6.25'))
        self.assertEqual(StockMove.objects.filter(kind=StockMove.Kind.SALE).count(), 0)

    def test_balance_counts_and_transfers_cannot_remove_reserved_units(self):
        self.product.quantity = Decimal('10.00')
        self.product.save(update_fields=['quantity'])
        lot = ensure_opening(self.product, actor=self.manager)
        self.assertTrue(lot.is_opening)
        self.assertIsNone(lot.receipt_line_id)
        self.assertIsNone(ensure_opening(self.product, actor=self.manager))

        balance = StockBalance.objects.get(lot=lot)
        order = Order.objects.create(customer=self.customer, subtotal=Decimal('2.00'),
                                     total_amount=Decimal('2.00'))
        line = order.lines.create(
            product=self.product, product_name=self.product.name, barcode=self.product.barcode,
            quantity=Decimal('2.00'), unit_price=Decimal('1.00'), subtotal=Decimal('2.00'),
        )
        # Existing reservations still count against available stock.
        StockReservation.objects.create(order_line=line, balance=balance, quantity=line.quantity)
        balance.reserved = line.quantity
        balance.save(update_fields=['reserved'])
        self.product.quantity -= line.quantity
        self.product.save(update_fields=['quantity'])
        with self.assertRaisesMessage(StockError, 'reserved for paid orders'):
            adjust_product(self.product, after=Decimal('1.00'), actor=self.manager,
                           reason='Count', balance_id=balance.pk)
        with self.assertRaisesMessage(StockError, 'unreserved units'):
            transfer(balance, destination_code=BACKROOM, quantity=Decimal('9.00'), actor=self.manager)

        adjust_product(self.product, after=Decimal('5.00'), actor=self.manager,
                       reason='Count', balance_id=balance.pk)
        balance.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((balance.on_hand, balance.reserved), (Decimal('5.00'), Decimal('2.00')))
        self.assertEqual(self.product.quantity, Decimal('3.00'))
        self.assertEqual(quantity_available(self.product), Decimal('3.00'))
