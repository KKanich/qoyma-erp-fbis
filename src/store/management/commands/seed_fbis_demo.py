"""Load synthetic FBIS history into a fresh demo store."""
import csv
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from random import Random

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count, Max, Min
from django.utils import timezone

from store.models import Product, Sale, StockMovement, StockReceipt, StockReceiptItem, User
from store.services.checkout import post_sale
from store.services.stock import SALES_FLOOR, with_available_stock
from store.stock_models import StockLot, StockMove

WEEKS = 10
DAYS = WEEKS * 7
DEMO_CASHIER = 'dana.ibrayeva'
DEMO_RECEIVER = 'timur.baimurat'


def load_schedule(path):
    baskets = {}
    with path.open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            key = (int(row['week']), int(row['weekday']), int(row['basket']))
            payment, items = baskets.setdefault(key, (row['payment_method'], []))
            quantity = int(row['quantity'])
            if payment != row['payment_method'] or quantity <= 0:
                raise ValueError('Each basket needs one payment method and positive quantities.')
            items.append({'barcode': row['barcode'], 'qty': quantity})

    schedule = defaultdict(list)
    for (week, weekday, _), basket in sorted(baskets.items()):
        schedule[week, weekday].append(basket)
    if schedule.keys() != {(week, weekday) for week in range(WEEKS) for weekday in range(7)}:
        raise ValueError('The fixture must cover all 70 trading days.')
    return schedule


def replenish_shortages(baskets, actor, day, shelf_life):
    required = Counter()
    for _, items in baskets:
        for item in items:
            required[item['barcode']] += item['qty']

    by_supplier = defaultdict(list)
    for product in with_available_stock(Product.objects.filter(barcode__in=required), today=day, sales_floor_only=True).order_by('barcode'):
        demand = required[product.barcode]
        if product.available_quantity >= demand:
            continue
        by_supplier[product.supplier_id].append(StockReceiptItem(
            product=product,
            quantity=max(demand * 7, product.min_quantity * 2),
            purchase_price=(product.sale_price * Decimal('0.70')).quantize(Decimal('0.01')),
            expiry_date=day + timedelta(days=shelf_life[product.barcode]),
        ))

    for supplier_id, lines in by_supplier.items():
        minute = (day.toordinal() * 7 + supplier_id * 11) % 49
        received_at = timezone.make_aware(datetime.combine(day, time(8, minute)))
        receipt = StockReceipt.objects.create(supplier_id=supplier_id, received_by=actor)
        for line in lines:
            line.stock_receipt = receipt
        StockReceiptItem.objects.bulk_create(lines)
        # Historical demo receipts were stocked directly on the shelf before trading.
        receipt.post(location_code=SALES_FLOOR)
        StockReceipt.objects.filter(pk=receipt.pk).update(received_at=received_at)
        StockMovement.objects.filter(receipt_item__stock_receipt=receipt).update(recorded_at=received_at)
        lots = StockLot.objects.filter(receipt_line__stock_receipt=receipt)
        lots.update(created_at=received_at)
        StockMove.objects.filter(lot__in=lots, kind=StockMove.Kind.RECEIPT).update(created_at=received_at)


def checkout_times(day, basket_count):
    minutes = sorted(Random(day.toordinal()).sample(range(9 * 60, 20 * 60 + 30), basket_count))
    return [timezone.make_aware(datetime.combine(day, time(*divmod(value, 60)))) for value in minutes]


class Command(BaseCommand):
    help = 'Load 70 completed trading days of synthetic data into a fresh demo database.'

    def add_arguments(self, parser):
        parser.add_argument('--end-date', metavar='YYYY-MM-DD', help='Last trading day (defaults to yesterday).')

    @transaction.atomic
    def handle(self, *args, **options):
        yesterday = timezone.localdate() - timedelta(days=1)
        try:
            requested = date.fromisoformat(options['end_date']) if options['end_date'] else None
        except ValueError as exc:
            raise CommandError('Use a date in YYYY-MM-DD format.') from exc
        end = requested or yesterday
        if end > yesterday or end < date.min + timedelta(days=DAYS - 1):
            raise CommandError('The demo needs 70 completed trading days ending yesterday or earlier.')

        seed_dir = settings.BASE_DIR / 'seed'
        try:
            schedule = load_schedule(seed_dir / 'fbis_sales.csv')
        except (OSError, KeyError, ValueError) as exc:
            raise CommandError(f'Invalid FBIS sales fixture: {exc}') from exc
        expected_sales = sum(len(baskets) for baskets in schedule.values())

        if User.objects.filter(username__in=(DEMO_CASHIER, DEMO_RECEIVER)).exists():
            history = Sale.objects.filter(cashier__username=DEMO_CASHIER).aggregate(
                count=Count('pk'), first=Min('created_at'), last=Max('created_at'),
            )
            if history['count'] != expected_sales:
                raise CommandError('The reserved demo accounts already exist. Use a fresh demo database.')
            first, last = timezone.localdate(history['first']), timezone.localdate(history['last'])
            if last - first != timedelta(days=DAYS - 1) or (requested and requested != last):
                raise CommandError('This database already has demo history. Use a fresh database to change its dates.')
            self.stdout.write(f'FBIS demo history is already loaded for {first} through {last}.')
            return

        if Sale.objects.exists() or StockReceipt.objects.exists() or StockMovement.objects.exists():
            raise CommandError('Existing transaction history found. Use a separate fresh demo database.')

        with (seed_dir / 'products.csv').open(encoding='utf-8', newline='') as source:
            catalog = {row['barcode']: row for row in csv.DictReader(source)}

        if not Product.objects.exists():
            call_command('seed_demo', stdout=self.stdout)

        products = Product.objects.select_related('supplier').in_bulk(field_name='barcode')
        if products.keys() != catalog.keys() or any(
            product.quantity != Decimal(catalog[code]['opening_quantity'])
            or product.sale_price != Decimal(catalog[code]['sale_price'])
            or not product.supplier_id
            or product.supplier.name != catalog[code]['supplier']
            for code, product in products.items()
        ):
            raise CommandError('The product catalog or opening stock differs from the demo. Use a fresh database.')

        shelf_life = {code: int(row['days_to_expiry']) for code, row in catalog.items()}
        historical_barcodes = {item['barcode'] for baskets in schedule.values() for _, items in baskets for item in items}
        if any(shelf_life.get(barcode, 0) <= DAYS for barcode in historical_barcodes):
            raise CommandError('The historical fixture must reference shelf-stable demo products.')

        cashier = User.objects.create_user(
            DEMO_CASHIER, role='Cashier', first_name='Dana', last_name='Ibrayeva', is_active=False,
        )
        receiver = User.objects.create_user(
            DEMO_RECEIVER, role='Manager', first_name='Timur', last_name='Baimurat', is_active=False,
        )
        first = end - timedelta(days=DAYS - 1)
        opening_date = timezone.make_aware(datetime.combine(first, time(8)))
        opening_lots = StockLot.objects.filter(is_opening=True, product__barcode__in=historical_barcodes)
        opening_lots.update(created_at=opening_date)
        StockMove.objects.filter(lot__in=opening_lots, kind=StockMove.Kind.OPENING).update(created_at=opening_date)
        for offset in range(DAYS):
            day = first + timedelta(days=offset)
            # Each seven-day block keeps the fixture's weekday pattern even when the anchor moves.
            baskets = schedule[offset // 7, day.weekday()]
            replenish_shortages(baskets, receiver, day, shelf_life)
            for sold_at, (payment, items) in zip(checkout_times(day, len(baskets)), baskets, strict=True):
                sale = post_sale(cashier, items, payment, today=day)
                Sale.objects.filter(pk=sale.pk).update(created_at=sold_at)
                StockMovement.objects.filter(sale_item__sale=sale).update(recorded_at=sold_at)
                StockMove.objects.filter(sale_item__sale=sale, kind=StockMove.Kind.SALE).update(created_at=sold_at)

        self.stdout.write(self.style.SUCCESS(
            f'FBIS demo loaded {expected_sales} synthetic sales from {first} through {end}.'
        ))
