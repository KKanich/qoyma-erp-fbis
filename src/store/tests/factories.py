from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from store.models import Category, Product


def make_product(**overrides):
    data = {
        'barcode': '4870000000011',
        'name': 'Milk 2.5% 1L',
        'category': Category.objects.get_or_create(name='Dairy')[0],
        'sale_price': Decimal('550.00'),
        'quantity': Decimal('20.00'),
        'expiry_date': timezone.localdate() + timedelta(days=10),
    }
    data.update(overrides)
    return Product.objects.create(**data)
