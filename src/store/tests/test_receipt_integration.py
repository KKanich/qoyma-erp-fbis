from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from store.models import Product, StockMovement, Supplier, User
from store.services.receiving import receive_stock
from store.tests.factories import make_product


class ReceiptWorkflowIntegrationTests(TestCase):
    def test_service_receipt_cannot_be_posted_twice(self):
        manager = User.objects.create_user('receipt-manager', role='Manager')
        supplier = Supplier.objects.create(name='Receipt supplier')
        product = make_product()
        receipt = receive_stock(manager, supplier, [{
            'barcode': product.barcode, 'qty': '5', 'purchase_price': '100',
            'expiry_date': timezone.localdate() + timedelta(days=10),
        }])
        receipt.refresh_from_db()
        self.assertTrue(receipt.posted)
        self.assertFalse(receipt.post())
        product.refresh_from_db()
        self.assertEqual(product.quantity, Decimal('25'))
        self.assertEqual(receipt.total_amount, Decimal('500'))


class ReceiptMigrationIntegrationTests(TransactionTestCase):
    def test_scanner_upgrade_preserves_stock_history_and_existing_barcodes(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            old = [('store', '0005_merge_20261124_1857')]
            executor.migrate(old)
            # Use the models as they were at 0005: today's models have newer columns.
            apps = executor.loader.project_state(old).apps
            category = apps.get_model('store', 'Category').objects.create(name='Dairy')

            def old_product(barcode, name, quantity=Decimal('20.00')):
                return apps.get_model('store', 'Product').objects.create(
                    barcode=barcode, name=name, category=category, sale_price=Decimal('550.00'),
                    quantity=Decimal(quantity), expiry_date=timezone.localdate() + timedelta(days=10))

            milk = old_product('4870000000011', 'Milk 2.5% 1L', 18)
            actor = apps.get_model('store', 'User').objects.create(username='counter')
            movement = apps.get_model('store', 'StockMovement').objects.create(
                product=milk, actor=actor, username=actor.username, product_name=milk.name,
                barcode=milk.barcode, before=20, after=milk.quantity, reason='Shelf count')
            # Both codes already exist for kefir. The migration must preserve
            # the two rows and their respective quantities for reconciliation.
            legacy = old_product('4870000000028', 'Kefir 1L', 3)
            current = old_product('4870000000029', 'Kefir 1L', 4)
            custom = old_product('4870000000035', 'Custom item')
            MigrationExecutor(connection).migrate(latest)
            milk = Product.objects.get(pk=milk.pk)
            movement = StockMovement.objects.get(pk=movement.pk)
            self.assertEqual((milk.barcode, milk.quantity), ('4870000000012', 18))
            self.assertEqual((movement.product_id, movement.barcode), (milk.pk, '4870000000011'))
            for product in (legacy, current, custom):
                saved = Product.objects.get(pk=product.pk)
                self.assertEqual((saved.barcode, saved.quantity), (product.barcode, product.quantity))
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_legacy_receipts_preserve_stock_and_cannot_be_reposted(self):
        previous = [('store', '0002_stockreceiptitem_expiry_date')]
        latest = [('store', '0003_merge_receipt_workflows')]
        executor = MigrationExecutor(connection)
        try:
            # A target on one sibling branch does not unapply the other sibling.
            # Rewind to their common ancestor before recreating the old schema.
            executor.migrate([('store', '0001_initial')])
            executor = MigrationExecutor(connection)
            executor.migrate(previous)
            apps = executor.loader.project_state(previous).apps
            user = apps.get_model('store', 'User').objects.create(username='legacy-receiver')
            supplier = apps.get_model('store', 'Supplier').objects.create(name='Legacy supplier')
            category = apps.get_model('store', 'Category').objects.create(name='Legacy category')
            product = apps.get_model('store', 'Product').objects.create(
                barcode='4870000000011', name='Legacy milk', category=category,
                sale_price='100', quantity='25', expiry_date=timezone.localdate(),
            )
            receipt = apps.get_model('store', 'StockReceipt').objects.create(
                supplier=supplier, received_by=user, total_amount='500',
            )
            apps.get_model('store', 'StockReceiptItem').objects.create(
                stock_receipt=receipt, product=product, quantity='5', purchase_price='100',
            )
            MigrationExecutor(connection).migrate(latest)
            from store.models import StockReceipt
            migrated = StockReceipt.objects.get(pk=receipt.pk)
            self.assertTrue(migrated.posted)
            self.assertFalse(migrated.post())
            # Schema is at 0003 here, so read the column directly (today's model has newer ones).
            qty = apps.get_model('store', 'Product').objects.get(pk=product.pk).quantity
            self.assertEqual(qty, Decimal('25'))
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
