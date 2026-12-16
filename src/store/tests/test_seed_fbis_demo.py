from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from store.management.commands.seed_fbis_demo import DEMO_CASHIER
from store.models import Product, Sale, SaleItem, StockMovement, StockReceipt, User


class FbisDemoLoadTests(TestCase):
    def test_loads_complete_history_that_reconciles_and_can_be_retried(self):
        end = timezone.localdate() - timedelta(days=2)
        output = StringIO()
        call_command('seed_fbis_demo', end_date=end.isoformat(), stdout=output)

        self.assertEqual(Sale.objects.count(), 160)
        self.assertEqual(SaleItem.objects.count(), 320)
        sales = Sale.objects.prefetch_related('items')
        self.assertEqual(
            {timezone.localdate(sale.created_at) for sale in sales},
            {end - timedelta(days=offset) for offset in range(70)},
        )
        self.assertEqual({sale.payment_method for sale in sales}, {'Cash', 'Kaspi_QR', 'Card'})
        for sale in sales:
            self.assertEqual(sale.total_amount, sum(item.subtotal for item in sale.items.all()))
        self.assertTrue(StockReceipt.objects.exists())
        self.assertFalse(StockReceipt.objects.filter(posted=False).exists())

        last_balance = {}
        moves = StockMovement.objects.select_related('sale_item', 'receipt_item').order_by('recorded_at', 'pk')
        for move in moves:
            self.assertEqual(last_balance.get(move.product_id, move.before), move.before)
            expected_change = -move.sale_item.quantity if move.sale_item_id else move.receipt_item.quantity
            self.assertEqual(move.change, expected_change)
            last_balance[move.product_id] = move.after
        self.assertEqual(
            dict(Product.objects.filter(pk__in=last_balance).values_list('pk', 'quantity')),
            last_balance,
        )

        call_command('seed_fbis_demo', stdout=output)
        self.assertIn('already loaded', output.getvalue())
        self.assertEqual(Sale.objects.count(), 160)
        self.assertEqual(StockMovement.objects.count(), len(moves))
        with self.assertRaisesMessage(CommandError, 'already has demo history'):
            call_command('seed_fbis_demo', end_date=(end + timedelta(days=1)).isoformat(), stdout=output)

    def test_refuses_non_demo_opening_stock(self):
        call_command('seed_demo', stdout=StringIO())
        product = Product.objects.get(barcode='4870000000050')
        product.quantity += 1
        product.save()

        with self.assertRaisesMessage(CommandError, 'opening stock differs'):
            call_command('seed_fbis_demo', stdout=StringIO())

        self.assertEqual(Product.objects.get(pk=product.pk).quantity, product.quantity)
        self.assertEqual(Sale.objects.count(), 0)
        self.assertFalse(User.objects.filter(username=DEMO_CASHIER).exists())

    def test_refuses_an_existing_sale(self):
        cashier = User.objects.create_user('cashier')
        sale = Sale.objects.create(cashier=cashier)

        with self.assertRaisesMessage(CommandError, 'Existing transaction history'):
            call_command('seed_fbis_demo', stdout=StringIO())

        self.assertEqual(Sale.objects.get(), sale)
        self.assertFalse(Product.objects.exists())
