"""Load the grocery demo catalog without resetting stock or account credentials."""
import csv
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from store.catalog_names import fill_names
from store.models import Category, Product, Supplier, User
from store.services.roles import apply_role
from store.services.stock import ensure_opening


class Command(BaseCommand):
    help = 'Load demo accounts, suppliers and opening stock from the project seed data.'

    @transaction.atomic
    def handle(self, *args, **options):
        staff_accounts = (
            ('admin', 'Admin', 'Ermek', 'Sultan'),
            ('manager', 'Manager', 'Miras', 'Tolegen'),
            ('cashier', 'Cashier', 'Ainur', 'Kenzhe'),
        )
        for username, role, first_name, last_name in staff_accounts:
            user, created = User.objects.get_or_create(username=username, defaults={
                'role': role, 'password': make_password(None), 'is_superuser': role == 'Admin',
                'first_name': first_name, 'last_name': last_name,
            })
            if created:
                apply_role(user)

        seed_dir = settings.BASE_DIR / 'seed'
        suppliers = {}
        with (seed_dir / 'suppliers.csv').open(encoding='utf-8', newline='') as source:
            for row in csv.DictReader(source):
                suppliers[row['name']], _ = Supplier.objects.get_or_create(
                    name=row['name'], defaults={'phone': row['phone']},
                )

        today = timezone.localdate()
        with (seed_dir / 'products.csv').open(encoding='utf-8', newline='') as source:
            for row in csv.DictReader(source):
                category, _ = Category.objects.get_or_create(name=row['category'])
                details = {
                    'name': row['name'], 'category': category, 'supplier': suppliers[row['supplier']],
                    'sale_price': Decimal(row['sale_price']), 'min_quantity': Decimal(row['min_quantity']),
                    'expiry_date': today + timedelta(days=int(row['days_to_expiry'])),
                }
                product, created = Product.objects.get_or_create(
                    barcode=row['barcode'], defaults={**details, 'unit': row['unit'],
                                                      'quantity': Decimal(row['opening_quantity'])},
                )
                if not created:
                    for field, value in details.items():
                        setattr(product, field, value)
                    product.save(update_fields=details.keys())
                ensure_opening(product)

        fill_names(Category, Product)  # RU / KZ names for the demo catalog
        self.stdout.write(self.style.SUCCESS(
            f'Demo catalog ready: {Product.objects.count()} products, {Category.objects.count()} categories.'
        ))
        self.stdout.write('Demo logins: admin, manager, cashier. Set a local password with e.g. python manage.py changepassword admin')
