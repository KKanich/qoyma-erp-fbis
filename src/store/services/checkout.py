from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction

from store.models import Product, Sale, SaleItem, StockMovement


class CheckoutError(Exception):
    """A cart cannot be posted under the checkout rules."""


def post_sale(cashier, items, payment_method='Cash'):
    """Post the receipt, its lines and the stock movements in one transaction."""
    if not isinstance(items, (list, tuple)):
        raise CheckoutError('Items must be a list')
    if not items:
        raise CheckoutError('Cart is empty')
    if not isinstance(payment_method, str) or payment_method not in dict(Sale.PAYMENT_CHOICES):
        raise CheckoutError('Unknown payment method')

    quantity_field = SaleItem._meta.get_field('quantity')
    with transaction.atomic():
        sale = Sale.objects.create(cashier=cashier, payment_method=payment_method)
        total = Decimal('0.00')
        for item in items:
            if not isinstance(item, dict):
                raise CheckoutError('Each cart item must be an object')
            barcode = str(item.get('barcode', '')).strip()
            try:
                quantity = quantity_field.clean(str(item.get('qty')), None)
            except ValidationError as error:
                raise CheckoutError(f'Invalid quantity for barcode {barcode}: {error.messages[0]}') from error

            try:
                product = Product.objects.select_for_update().get(barcode=barcode)
            except Product.DoesNotExist as error:
                raise CheckoutError(f'Product with barcode {barcode} not found') from error
            before = product.quantity
            if before < quantity:
                raise CheckoutError(f'Insufficient stock for {product.name}. Available: {before}')

            subtotal = (product.sale_price * quantity).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            total += subtotal
            try:
                Sale._meta.get_field('total_amount').clean(total, sale)
            except ValidationError as error:
                raise CheckoutError('Cart total exceeds the supported amount') from error

            product.quantity = before - quantity
            product.save(update_fields=['quantity'])
            line = SaleItem.objects.create(
                sale=sale, product=product, quantity=quantity,
                unit_price=product.sale_price, subtotal=subtotal,
            )
            StockMovement.record(product, before, cashier, sale_item=line)

        sale.total_amount = total
        sale.save(update_fields=['total_amount'])
        return sale
