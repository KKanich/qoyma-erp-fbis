from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from store.models import Product, Sale, SaleItem, StockMovement
from store.services.stock import StockError, consume, reserve_order_line


class CheckoutError(Exception):
    """A cart cannot be posted under the checkout rules."""


def parse_cart(items):
    """Validate and normalize barcode/quantity pairs for checkout."""
    if not isinstance(items, (list, tuple)):
        raise CheckoutError(_('Items must be a list'))
    if not items:
        raise CheckoutError(_('Cart is empty'))
    quantity_field = SaleItem._meta.get_field('quantity')
    parsed = []
    for item in items:
        if not isinstance(item, dict):
            raise CheckoutError(_('Each cart item must be an object'))
        barcode = str(item.get('barcode', '')).strip()
        try:
            quantity = quantity_field.clean(str(item.get('qty')), None)
        except ValidationError as error:
            raise CheckoutError(_('Invalid quantity for barcode %(barcode)s') % {'barcode': barcode}
                                + f': {error.messages[0]}') from error
        parsed.append((barcode, quantity))
    return parsed


def post_sale(cashier, items, payment_method='Cash', *, today=None):
    """Post a staff checkout using the catalog's current prices."""
    if cashier.role not in ('Cashier', 'Manager', 'Admin'):
        raise PermissionDenied
    cart = parse_cart(items)
    if not isinstance(payment_method, str) or payment_method not in dict(Sale.POS_PAYMENT_CHOICES):
        raise CheckoutError(_('Unknown payment method'))
    with transaction.atomic():
        sale = Sale.objects.create(cashier=cashier, payment_method=payment_method)
        total = Decimal('0.00')
        for barcode, quantity in cart:
            try:
                product = Product.objects.select_for_update().get(barcode=barcode)
            except Product.DoesNotExist as error:
                raise CheckoutError(_('Product with barcode %(barcode)s not found') % {'barcode': barcode}) from error
            try:
                product.validate_quantity(quantity)
            except ValidationError as error:
                raise CheckoutError(error.messages[0]) from error
            subtotal = (product.sale_price * quantity).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            total += subtotal
            _validate_total(sale, total)
            _post_line(sale, product, quantity, product.sale_price, subtotal, cashier, today=today)

        sale.total_amount = total
        sale.save(update_fields=['total_amount'])
        return sale


def post_order_sale(order):
    """Post a claimed web order at its saved prices inside the payment transaction."""
    sale = Sale.objects.create(total_amount=order.total_amount, payment_method=Sale.TEST_PAYMENT)
    for line in order.lines.order_by('product_id', 'pk'):
        product = Product.objects.select_for_update().get(pk=line.product_id)
        line.product = product
        _post_line(sale, product, line.quantity, line.unit_price, line.subtotal, order.customer,
                   discount=line.discount, order_line=line)
    return sale


def _validate_total(sale, total):
    try:
        Sale._meta.get_field('total_amount').clean(total, sale)
    except ValidationError as error:
        raise CheckoutError(_('Cart total exceeds the supported amount')) from error


def _post_line(
    sale, product, quantity, price, subtotal, actor, *, discount=Decimal('0.00'), order_line=None, today=None,
):
    before = product.quantity
    line = SaleItem.objects.create(
        sale=sale, product=product, quantity=quantity, unit_price=price,
        discount=discount, subtotal=subtotal - discount,
    )
    try:
        if order_line is None:
            consume(product, quantity, actor=actor, sale_item=line, today=today)
        else:
            reserve_order_line(order_line, actor=actor)
    except StockError as error:
        raise CheckoutError(' '.join(error.messages)) from error
    StockMovement.record(product, before, actor, sale_item=line)
