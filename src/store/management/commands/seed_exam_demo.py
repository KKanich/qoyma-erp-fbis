"""Load Bereke Market's fictional supplier, customer, and pickup order history."""
import json
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from store.models import Category, CustomerProfile, Order, Product, Sale, StockMovement, StockReceipt, Supplier, User
from store.services.orders import advance_order, pay_order, place_order
from store.services.receiving import receive_stock
from store.services.stock import BACKROOM, SALES_FLOOR
from store.stock_models import StockLot, StockMove, StockReservation

from .seed_fbis_demo import DEMO_CASHIER


DEMO_CUSTOMER = 'aruzhan.sapar'
DEMO_CUSTOMER_DISPLAY_NAME = 'Aruzhan Sapar'
DEMO_PASSWORD = 'Bereke-Shop-2026'
DEMO_RICE = '4870000000203'


def demo_barcode(index):
    prefix = f'290010000{index:03d}'
    checksum = sum(int(digit) * (1 if i % 2 == 0 else 3) for i, digit in enumerate(prefix))
    return prefix + str(-checksum % 10)


def receive_demo_stock(actor, product, quantity, moment):
    receipt = receive_stock(actor, product.supplier, [{
        'barcode': product.barcode,
        'qty': quantity,
        'purchase_price': (product.sale_price * Decimal('0.70')).quantize(Decimal('0.01')),
        'expiry_date': product.expiry_date,
    }], location_code=SALES_FLOOR if product.barcode == DEMO_RICE else BACKROOM)
    StockReceipt.objects.filter(pk=receipt.pk).update(received_at=moment)
    StockMovement.objects.filter(receipt_item__stock_receipt=receipt).update(recorded_at=moment)
    lots = StockLot.objects.filter(receipt_line__stock_receipt=receipt)
    lots.update(created_at=moment)
    StockMove.objects.filter(lot__in=lots, kind=StockMove.Kind.RECEIPT).update(created_at=moment)


def seed_suppliers(manager, today, vendors):
    products = {}
    for index, vendor in enumerate(vendors, 1):
        received = today - timedelta(days=vendor['received_days_ago'])
        received_at = timezone.make_aware(datetime.combine(received, time(8, (index * 7) % 60)))
        supplier = Supplier.objects.create(
            name=vendor['supplier'], phone=vendor['phone'], email=vendor['email'],
            lead_time_days=vendor['lead_days'],
        )
        category, _ = Category.objects.get_or_create(name=vendor['category'])
        product = Product.objects.create(
            barcode=demo_barcode(index), name=vendor['name'], category=category, supplier=supplier,
            sale_price=Decimal(vendor['price']), quantity=Decimal('0'), min_quantity=Decimal(vendor['minimum']),
            expiry_date=received + timedelta(days=vendor['shelf_days']),
        )
        receive_demo_stock(manager, product, vendor['quantity'], received_at)
        products[vendor['sku']] = product
    return products


def demo_customer(username, first_name, last_name, regular):
    customer = User.objects.create_user(username, role='Customer', first_name=first_name, last_name=last_name)
    CustomerProfile.objects.create(
        user=customer,
        group=CustomerProfile.Group.REGULARS if regular else CustomerProfile.Group.STANDARD,
    )
    return customer


def seed_customer_orders(staff, products, customers, sales, today):
    for data in sorted(sales, key=lambda row: (-row['days_ago'], row['at'])):
        customer = customers[data['customer']]
        items = [{'barcode': products[sku].barcode, 'qty': qty} for sku, qty in data['basket'].items()]
        order = place_order(customer, items)
        day = today - timedelta(days=data['days_ago'])
        placed = timezone.make_aware(datetime.combine(day, time.fromisoformat(data['at'])))
        stamps = {'created_at': placed}
        minutes = data['minutes_after_placement']
        reservations = StockReservation.objects.filter(order_line__order=order)

        if minutes['paid'] is not None:
            paid = placed + timedelta(minutes=minutes['paid'])
            order = pay_order(customer, order.pk, approve=True)
            Sale.objects.filter(pk=order.sale_id).update(created_at=paid)
            StockMovement.objects.filter(sale_item__sale=order.sale_id).update(recorded_at=paid)
            reservations.update(created_at=paid)
            stamps['paid_at'] = paid

        if minutes['packed'] is not None:
            packed = placed + timedelta(minutes=minutes['packed'])
            advance_order(staff, order.pk, Order.Status.PACKED)
            reservations.update(closed_at=packed)
            StockMove.objects.filter(order_line__order=order, kind=StockMove.Kind.PACK).update(created_at=packed)
            stamps['packed_at'] = packed

        if minutes['collected'] is not None:
            advance_order(staff, order.pk, Order.Status.COLLECTED)
            stamps['collected_at'] = placed + timedelta(minutes=minutes['collected'])

        Order.objects.filter(pk=order.pk).update(**stamps)


class Command(BaseCommand):
    help = 'Prepare the fictional Bereke Market ERP and pickup history.'
    usernames = ('cashier', 'manager', DEMO_CUSTOMER)

    def add_arguments(self, parser):
        parser.add_argument('--demo-credentials', action='store_true',
                            help='On first setup, set the documented password on the three Bereke demo accounts.')

    @transaction.atomic
    def handle(self, *args, **options):
        data = json.loads((settings.BASE_DIR / 'seed' / 'bereke_trade.json').read_text(encoding='utf-8'))
        shopper_exists = User.objects.filter(username=DEMO_CUSTOMER).exists()
        loaded = (
            CustomerProfile.objects.filter(user__username=DEMO_CUSTOMER).exists()
            and User.objects.filter(username=DEMO_CASHIER, is_active=False).exists()
            and Product.objects.filter(barcode=demo_barcode(1)).exists()
        )
        if not loaded:
            reserved_names = [row['username'] for row in data['customers']]
            if shopper_exists or User.objects.filter(username__in=[*reserved_names, 'exam-customer']).exists():
                raise CommandError('A previous shopper or a reserved demo account exists. Choose a fresh demo database.')
            call_command('seed_fbis_demo', stdout=self.stdout)
            today = timezone.localdate()
            manager = User.objects.get(username='manager')
            staff = User.objects.get(username='cashier')
            products = seed_suppliers(manager, today, data['vendors'])

            rice = Product.objects.select_related('supplier').get(barcode=DEMO_RICE)
            target = rice.min_quantity + 1
            if rice.quantity < target:
                yesterday = today - timedelta(days=1)
                received_at = timezone.make_aware(datetime.combine(yesterday, time(17, 40)))
                receive_demo_stock(manager, rice, target - rice.quantity, received_at)
            elif rice.quantity > target:
                rice.min_quantity = rice.quantity - 1
                rice.save(update_fields=['min_quantity'])

            customers = {row['username']: demo_customer(**row) for row in data['customers']}
            seed_customer_orders(staff, products, customers, data['orders'], today)
            first_name, last_name = DEMO_CUSTOMER_DISPLAY_NAME.split(' ', 1)
            demo_customer(DEMO_CUSTOMER, first_name, last_name, regular=True)

        if options['demo_credentials'] and not loaded:
            encoded = make_password(DEMO_PASSWORD)
            User.objects.filter(username__in=self.usernames).update(password=encoded)

        rice = Product.objects.get(barcode=DEMO_RICE)
        if loaded:
            self.stdout.write('Bereke history is already loaded. Inventory and orders were preserved.')
        self.stdout.write(self.style.SUCCESS(
            f'Bereke Market ready. Rice 1kg stock: {rice.quantity}, minimum: {rice.min_quantity}. '
            'Open /shop/ for checkout and /report/ for the dashboard.'
        ))

