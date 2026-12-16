"""Refresh recognized legacy Bereke demo identities without reposting transactions."""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from store.models import CustomerProfile, Order, Product, Sale, StockMovement, StockReceipt, Supplier, User

from .seed_exam_demo import demo_barcode


LEGACY_RICE = '4870000000203'
LEGACY_WATER = '4870000000050'
ARCHIVE_ACTORS = (
    ('fbis-demo-cashier', 'Cashier', 'dana.ibrayeva', 'Dana', 'Ibrayeva'),
    ('fbis-demo-receiver', 'Manager', 'timur.baimurat', 'Timur', 'Baimurat'),
    ('exam-expiry-fixture-receiver', 'Manager', 'asel.abildina', 'Asel', 'Abildina'),
)


def supplier_changes(vendors):
    changes = []
    for index, vendor in enumerate(vendors, 1):
        supplier = Supplier.objects.select_for_update().filter(
            name=f'Demo wholesale supplier {index:02d}',
            phone=f'+7 000 000 00 {index:02d}',
            email=f'supplier-{index:02d}@example.invalid',
            product__barcode=demo_barcode(index),
            product__name=vendor['name'],
        ).first()
        if supplier:
            changes.append((supplier, vendor['supplier'], vendor['phone'], vendor['email']))
    return changes


def legacy_account(username, role, first_name='', *, active=True):
    return User.objects.select_for_update().filter(
        username=username, role=role, first_name=first_name, last_name='', email='',
        is_active=active, is_staff=False, is_superuser=False,
    ).first()


def customer_changes(data):
    changes = []
    for index, customer in enumerate(data['customers'], 1):
        user = legacy_account(f'exam-buyer-{index:02d}', 'Customer', f'Demo buyer {index:02d}')
        product_index = (index - 1) % len(data['vendors']) + 1
        if (
            user and not user.has_usable_password()
            and CustomerProfile.objects.filter(user=user).exists()
            and Order.objects.filter(customer=user, lines__barcode=demo_barcode(product_index)).exists()
        ):
            changes.append((user, customer['username'], customer['first_name'], customer['last_name']))

    primary = legacy_account('exam-customer', 'Customer', 'Exam customer')
    # The primary shopper starts without an order, so verify the known seed catalog as well.
    legacy_catalog = Product.objects.filter(
        barcode=demo_barcode(1), name=data['vendors'][0]['name'],
        supplier__email__in=('supplier-01@example.invalid', data['vendors'][0]['email']),
    ).exists()
    if primary and legacy_catalog and CustomerProfile.objects.filter(user=primary).exists():
        changes.append((primary, 'aruzhan.sapar', 'Aruzhan', 'Sapar'))
    return changes


def archive_actor_changes():
    changes = []
    for username, role, alias, first_name, last_name in ARCHIVE_ACTORS:
        user = legacy_account(username, role, active=False)
        if not user or user.has_usable_password():
            continue
        if role == 'Cashier':
            has_seed_history = Sale.objects.filter(cashier=user, items__product__barcode=LEGACY_RICE).exists()
        else:
            expected_products = (LEGACY_WATER,) if username == 'exam-expiry-fixture-receiver' else (LEGACY_RICE, LEGACY_WATER)
            has_seed_history = StockReceipt.objects.filter(
                received_by=user, items__product__barcode__in=expected_products,
            ).exists()
        if has_seed_history:
            changes.append((user, alias, first_name, last_name))
    return changes


class Command(BaseCommand):
    help = 'Preview or apply name and contact changes for legacy synthetic Bereke demo records.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Apply the previewed changes.')

    def handle(self, *args, **options):
        fixture = settings.BASE_DIR / 'seed' / 'bereke_trade.json'
        data = json.loads(fixture.read_text(encoding='utf-8'))
        try:
            with transaction.atomic():
                suppliers = supplier_changes(data['vendors'])
                accounts = customer_changes(data) + archive_actor_changes()
                for user, username, _, _ in accounts:
                    if User.objects.filter(username__iexact=username).exclude(pk=user.pk).exists():
                        raise CommandError(f'Username {username} is already in use. No changes applied.')

                if options['apply']:
                    for supplier, name, phone, email in suppliers:
                        Supplier.objects.filter(pk=supplier.pk).update(name=name, phone=phone, email=email)

                    for user, username, first_name, last_name in accounts:
                        # Keep the password hash and primary key so existing sessions and order links still work.
                        User.objects.filter(pk=user.pk).update(
                            username=username, first_name=first_name, last_name=last_name,
                        )
                        StockMovement.objects.filter(actor_id=user.pk, username=user.username).update(username=username)
        except IntegrityError as exc:
            raise CommandError('A demo identity changed concurrently. No changes applied.') from exc

        totals = f'{len(suppliers)} suppliers and {len(accounts)} accounts'
        if options['apply']:
            self.stdout.write(self.style.SUCCESS(f'Refreshed {totals}.'))
        else:
            self.stdout.write(f'Preview: {totals} match. Use --apply to refresh them.')
