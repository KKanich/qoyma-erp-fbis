"""Business logic for receiving goods from a supplier (stock receipt).

Acceptance criteria:
  AC-R1  Received quantity is added to the product stock.
  AC-R2  Quantity must be greater than 0 (no negative or zero).
  AC-R3  Only Manager or Admin may register a stock receipt (cashier -> 403).
  AC-R4  Goods whose expiry date has already passed cannot be received.
"""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from store.models import Product, StockReceipt, StockReceiptItem
from store.services.stock import BACKROOM

ALLOWED_ROLES = ('Manager', 'Admin')


def receive_stock(user, supplier, items, *, location_code=BACKROOM):
    """Register one delivery. Either everything is saved or nothing (atomic).

    items: list of dicts {barcode, qty, purchase_price, expiry_date (date)}
    """
    if user.role not in ALLOWED_ROLES:                                   # AC-R3
        raise PermissionDenied(_("Role '%(role)s' cannot receive stock.") % {'role': user.role})
    if not items:
        raise ValidationError(_('Delivery has no items.'))

    today = timezone.localdate()

    with transaction.atomic():
        receipt = StockReceipt.objects.create(supplier=supplier, received_by=user)

        for item in items:
            barcode = str(item.get('barcode', '')).strip()
            try:
                qty = Decimal(str(item.get('qty')))
                price = Decimal(str(item.get('purchase_price')))
            except (InvalidOperation, TypeError):
                raise ValidationError(_('Invalid number for barcode %(barcode)s.') % {'barcode': barcode})
            if not (qty.is_finite() and price.is_finite()):  # NaN / Infinity
                raise ValidationError(_('Invalid number for barcode %(barcode)s.') % {'barcode': barcode})

            if qty <= 0:                                                 # AC-R2
                raise ValidationError(_('Quantity must be greater than 0 (barcode %(barcode)s).') % {'barcode': barcode})
            if price <= 0:
                raise ValidationError(_('Purchase price must be greater than 0 (barcode %(barcode)s).') % {'barcode': barcode})

            expiry = item.get('expiry_date')
            if expiry is None:
                raise ValidationError(_('Expiry date is required (barcode %(barcode)s).') % {'barcode': barcode})
            if expiry < today:                                           # AC-R4
                raise ValidationError(_('Product %(barcode)s is already expired (%(expiry)s).') % {'barcode': barcode, 'expiry': expiry})

            try:
                product = Product.objects.get(barcode=barcode)
            except Product.DoesNotExist:
                raise ValidationError(_('Product with barcode %(barcode)s not found.') % {'barcode': barcode})

            line = StockReceiptItem(
                stock_receipt=receipt, product=product,
                quantity=qty, purchase_price=price, expiry_date=expiry,
            )
            # Validate decimal precision before a SQLite round trip can hide it.
            line.clean_fields(exclude={'stock_receipt', 'product'})
            line.save()

        receipt.post(actor=user, location_code=location_code)

    return receipt
