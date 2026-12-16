from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Count
from django.test import TestCase
from django.utils import timezone

from store.management.commands.seed_exam_demo import DEMO_CUSTOMER, DEMO_CUSTOMER_DISPLAY_NAME, DEMO_RICE
from store.management.commands.seed_exam_stock_demo import WATER_BARCODE
from store.models import CustomerProfile, Order, Product, Supplier, User
from store.services.stock import quantity_available
from store.stock_models import StockMove, StockReservation


class BerekeDemoDataTests(TestCase):
    def test_history_and_batches_match_the_fictional_store(self):
        call_command('seed_exam_stock_demo', stdout=StringIO())
        buyers = CustomerProfile.objects.select_related('user')
        self.assertEqual(buyers.count(), 21)
        self.assertFalse(buyers.filter(user__username__startswith='exam-').exists())
        self.assertEqual(buyers.get(user__username=DEMO_CUSTOMER).user.get_full_name(), DEMO_CUSTOMER_DISPLAY_NAME)
        self.assertGreaterEqual(Supplier.objects.count(), 20)
        self.assertFalse(Supplier.objects.filter(name__startswith='Demo wholesale').exists())
        self.assertFalse(Supplier.objects.exclude(phone__startswith='+7 000 ').exists())

        orders = Order.objects.select_related('sale').annotate(line_count=Count('lines'))
        self.assertGreaterEqual(orders.count(), 20)
        self.assertEqual({order.status for order in orders}, set(Order.Status.values) - {Order.Status.DELIVERED})
        self.assertGreaterEqual(len({timezone.localdate(order.created_at) for order in orders}), 10)
        self.assertEqual({order.line_count for order in orders}, {1, 2, 3, 4})
        self.assertTrue(User.objects.annotate(order_count=Count('orders')).filter(order_count__gt=1).exists())
        self.assertFalse(orders.filter(lines__barcode__in=[DEMO_RICE, WATER_BARCODE]).exists())

        for order in orders:
            self.assertLess(timezone.localdate(order.created_at), timezone.localdate())
            if order.paid_at:
                self.assertEqual(order.sale.created_at, order.paid_at)
                self.assertLess(order.created_at, order.paid_at)
                for reservation in StockReservation.objects.filter(order_line__order=order):
                    self.assertEqual(reservation.created_at, order.paid_at)
                    self.assertEqual(reservation.closed_at, order.packed_at)
            if order.packed_at:
                self.assertLess(order.paid_at, order.packed_at)
                self.assertFalse(StockMove.objects.filter(
                    order_line__order=order, kind=StockMove.Kind.PACK,
                ).exclude(created_at=order.packed_at).exists())
            if order.collected_at:
                self.assertLess(order.packed_at, order.collected_at)

        rice = Product.objects.get(barcode=DEMO_RICE)
        self.assertEqual(quantity_available(rice), rice.min_quantity + 1)
        before = (orders.count(), Supplier.objects.count())
        call_command('seed_exam_stock_demo', stdout=StringIO())
        self.assertEqual((orders.count(), Supplier.objects.count()), before)

    def test_seeding_will_not_take_over_an_existing_shopper(self):
        existing = User.objects.create_user(DEMO_CUSTOMER, role='Customer', first_name='Existing')
        with self.assertRaisesMessage(CommandError, 'Choose a fresh demo database'):
            call_command('seed_exam_stock_demo', demo_credentials=True, stdout=StringIO())
        existing.refresh_from_db()
        self.assertEqual(existing.first_name, 'Existing')
        self.assertFalse(Product.objects.exists())

