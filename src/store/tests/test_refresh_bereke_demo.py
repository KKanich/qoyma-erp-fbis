from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from store.management.commands.seed_exam_demo import demo_barcode
from store.models import CustomerProfile, Order, Sale, StockMovement, Supplier, User
from store.services.receiving import receive_stock
from store.stock_models import StockBalance, StockReservation

from .factories import make_product


class RefreshBerekeDemoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('store-manager', role='Manager')
        cls.supplier = Supplier.objects.create(
            name='Demo wholesale supplier 01', phone='+7 000 000 00 01',
            email='supplier-01@example.invalid', lead_time_days=9,
        )
        cls.product = make_product(
            barcode=demo_barcode(1), name='Pearl barley 800g', supplier=cls.supplier, quantity=Decimal('0'),
        )
        receive_stock(cls.manager, cls.supplier, [{
            'barcode': cls.product.barcode, 'qty': '12', 'purchase_price': '5',
            'expiry_date': cls.product.expiry_date,
        }])
        cls.primary = User.objects.create_user(
            'exam-customer', role='Customer', first_name='Exam customer', password='fixture-password',
        )
        CustomerProfile.objects.create(user=cls.primary, group=CustomerProfile.Group.REGULARS)
        cls.buyer = User.objects.create_user('exam-buyer-01', role='Customer', first_name='Demo buyer 01')
        CustomerProfile.objects.create(user=cls.buyer, group=CustomerProfile.Group.STANDARD)
        sale = Sale.objects.create(total_amount=Decimal('10.00'), payment_method=Sale.TEST_PAYMENT)
        cls.order = Order.objects.create(customer=cls.buyer, sale=sale, subtotal=sale.total_amount,
                                         total_amount=sale.total_amount, status=Order.Status.PAID,
                                         paid_at=timezone.now())
        cls.order.lines.create(product=cls.product, product_name=cls.product.name, barcode=cls.product.barcode,
                               quantity=1, unit_price=sale.total_amount, subtotal=sale.total_amount)

        cls.lookalike_user = User.objects.create_user('exam-buyer-02', role='Customer', first_name='Demo buyer 02')
        CustomerProfile.objects.create(user=cls.lookalike_user, group=CustomerProfile.Group.REGULARS)
        cls.lookalike_supplier = Supplier.objects.create(
            name='Demo wholesale supplier 02', phone='+7 000 000 00 02', email='supplier-02@example.invalid',
        )

    def run_refresh(self, *options):
        stdout = StringIO()
        call_command('refresh_bereke_demo', *options, stdout=stdout)
        return stdout.getvalue()

    def test_preview_preserves_rows_and_checks_matches(self):
        self.assertIn('Preview: 1 suppliers and 2 accounts match', self.run_refresh())
        self.supplier.refresh_from_db()
        self.buyer.refresh_from_db()
        self.assertEqual(self.supplier.name, 'Demo wholesale supplier 01')
        self.assertEqual(self.buyer.username, 'exam-buyer-01')

    def test_apply_preserves_foreign_keys_stock_orders_group_and_password(self):
        self.client.force_login(self.primary)
        password = self.primary.password
        order = Order.objects.values().get(pk=self.order.pk)
        sale = Sale.objects.values().get(pk=self.order.sale_id)
        balances = list(StockBalance.objects.values())
        reservations = list(StockReservation.objects.values())
        movement_values = ('pk', 'actor_id', 'product_id', 'before', 'after', 'recorded_at', 'sale_item_id', 'receipt_item_id')
        movements = list(StockMovement.objects.values(*movement_values))

        self.assertIn('Refreshed 1 suppliers and 2 accounts', self.run_refresh('--apply'))
        self.supplier.refresh_from_db()
        self.primary.refresh_from_db()
        self.buyer.refresh_from_db()
        self.lookalike_user.refresh_from_db()
        self.lookalike_supplier.refresh_from_db()

        self.assertEqual(self.supplier.name, 'Kokbel Pantry Supply')
        self.assertEqual(self.supplier.phone, '+7 000 468 72 15')
        self.assertEqual(self.supplier.email, 'orders@kokbel-pantry.invalid')
        self.assertEqual(self.supplier.lead_time_days, 9)
        self.assertEqual(self.primary.username, 'aruzhan.sapar')
        self.assertEqual(self.primary.get_full_name(), 'Aruzhan Sapar')
        self.assertEqual(self.primary.password, password)
        self.assertEqual(self.buyer.username, 'zhanar.bek')
        self.assertEqual(self.buyer.get_full_name(), 'Zhanar Bekzhan')
        self.assertEqual(self.buyer.customer_profile.group, CustomerProfile.Group.STANDARD)
        self.assertEqual(self.lookalike_user.username, 'exam-buyer-02')
        self.assertEqual(self.lookalike_supplier.name, 'Demo wholesale supplier 02')
        self.assertEqual(Order.objects.values().get(pk=self.order.pk), order)
        self.assertEqual(Sale.objects.values().get(pk=self.order.sale_id), sale)
        self.assertEqual(list(StockBalance.objects.values()), balances)
        self.assertEqual(list(StockReservation.objects.values()), reservations)
        self.assertEqual(list(StockMovement.objects.values(*movement_values)), movements)

        self.assertEqual(self.client.get('/shop/orders/').status_code, 200)
        self.assertTrue(self.primary.check_password('fixture-password'))
        self.assertIn('Refreshed 0 suppliers and 0 accounts', self.run_refresh('--apply'))

    def test_username_collision_prevents_all_updates(self):
        collision = User.objects.create_user('ZHANAR.BEK', first_name='Existing account')
        with self.assertRaisesMessage(CommandError, 'Username zhanar.bek is already in use'):
            self.run_refresh('--apply')

        self.assertEqual(Supplier.objects.get(pk=self.supplier.pk).name, 'Demo wholesale supplier 01')
        self.assertEqual(User.objects.get(pk=self.primary.pk).username, 'exam-customer')
        self.assertEqual(User.objects.get(pk=self.buyer.pk).username, 'exam-buyer-01')
        self.assertEqual(User.objects.get(pk=collision.pk).first_name, 'Existing account')

    def test_archived_receipt_labels_keep_ledger_ids_and_balances(self):
        receiver = User.objects.create_user('exam-expiry-fixture-receiver', role='Manager', is_active=False)
        water = make_product(barcode='4870000000050', name='Water 1.5L', quantity=Decimal('0'), supplier=self.supplier)
        receipt = receive_stock(receiver, self.supplier, [{
            'barcode': water.barcode, 'qty': '12', 'purchase_price': '5', 'expiry_date': water.expiry_date,
        }])
        movement = StockMovement.objects.get(receipt_item__stock_receipt=receipt)
        balance = StockBalance.objects.get(lot__receipt_line__stock_receipt=receipt)
        self.run_refresh('--apply')
        receiver.refresh_from_db()
        receipt.refresh_from_db()
        movement.refresh_from_db()
        balance.refresh_from_db()
        self.assertFalse(receiver.is_active)
        self.assertEqual((receiver.username, receiver.get_full_name()), ('asel.abildina', 'Asel Abildina'))
        self.assertEqual(receipt.received_by_id, receiver.pk)
        self.assertEqual((movement.actor_id, movement.username, movement.after), (receiver.pk, 'asel.abildina', 12))
        self.assertEqual(balance.on_hand, 12)
