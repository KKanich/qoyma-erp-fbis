"""Stage a reproducible batch-expiry example after loading the synthetic exam store."""
from datetime import timedelta
from decimal import Decimal, ROUND_CEILING

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from store.models import Product, StockReceiptItem, User
from store.reporting.forecast import weekday_predictions
from store.services.receiving import receive_stock


WATER_BARCODE = '4870000000050'
DEMO_RECEIVER = 'asel.abildina'
EXAMPLE_LEFTOVER = Decimal('12')


class Command(BaseCommand):
    help = 'Load the final exam store and a near-expiry Water 1.5L batch for the forecast demo.'

    def add_arguments(self, parser):
        parser.add_argument('--demo-credentials', action='store_true',
                            help='Set the documented password on the two staff accounts.')

    @transaction.atomic
    def handle(self, *args, **options):
        call_command('seed_exam_demo', demo_credentials=options['demo_credentials'], stdout=self.stdout)
        if StockReceiptItem.objects.filter(
            stock_receipt__received_by__username=DEMO_RECEIVER, product__barcode=WATER_BARCODE,
        ).exists():
            self.stdout.write('The forecast demo batch is already loaded. Its balances were preserved.')
            return

        today = timezone.localdate()
        expiry = today + timedelta(days=1)
        product = Product.objects.select_related('supplier').get(barcode=WATER_BARCODE)
        predictions = weekday_predictions([product.pk], today).get(product.pk)
        if predictions is None:
            raise CommandError('The forecast example needs current demo sales history. Use a fresh demo database.')

        receiver = User.objects.create_user(
            DEMO_RECEIVER, role='Manager', first_name='Asel', last_name='Abildina', is_active=False,
        )
        demand = predictions[today.weekday()] + predictions[expiry.weekday()]
        quantity = demand.to_integral_value(rounding=ROUND_CEILING) + EXAMPLE_LEFTOVER
        receipt = receive_stock(receiver, product.supplier, [{
            'barcode': product.barcode,
            'qty': quantity,
            'purchase_price': (product.sale_price * Decimal('0.70')).quantize(Decimal('0.01')),
            'expiry_date': expiry,
        }])
        lot = receipt.items.get().stock_lot
        self.stdout.write(self.style.SUCCESS(
            f'Forecast example ready. Water 1.5L batch #{lot.pk}: {quantity:g} units in Backroom, expires {expiry}.',
        ))
