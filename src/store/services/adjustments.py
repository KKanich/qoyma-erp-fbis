"""Translate a shelf count or a known stock change into one ledger entry."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Coalesce, Round

from store.models import Product, StockMovement


class StockChanged(Exception):
    """The product has moved since the operator opened the form."""


def products_with_stock_version():
    latest = StockMovement.objects.filter(product_id=OuterRef('pk')).order_by('-pk')
    return Product.objects.annotate(last_move=Coalesce(Subquery(latest.values('pk')[:1]), 0))


def adjusted_balance(mode, expected, amount):
    if mode == 'count':
        if amount == expected:
            raise ValidationError('The count matches the recorded balance. No adjustment is needed.')
        return amount
    if amount <= 0:
        raise ValidationError('Enter a quantity greater than zero.')
    if mode == 'remove':
        if amount > expected:
            raise ValidationError(f'Only {expected:.2f} are on hand. Enter that quantity or less.')
        return expected - amount
    if mode == 'add':
        return Product._meta.get_field('quantity').clean(expected + amount, None)
    raise ValueError('Unknown stock adjustment mode.')


@transaction.atomic
def post_adjustment(product, *, expected, last_movement, after, reason, actor):
    # Claim this exact snapshot with the first write, including on SQLite.
    current = products_with_stock_version().alias(balance=Round('quantity', 2)).filter(
        pk=product.pk, balance=expected, last_move=last_movement,
    )
    if not current.update(quantity=after):
        raise StockChanged
    product.refresh_from_db()
    return StockMovement.record(product, expected, actor, reason=reason)
