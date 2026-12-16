"""Translate a shelf count or a known stock change into one ledger entry."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, OuterRef, Subquery
from django.db.models.functions import Coalesce, Round
from django.utils.translation import gettext as _

from store.models import Product, StockMovement
from store.services.stock import adjust_product
from store.stock_models import StockBalance, StockMove


class StockChanged(Exception):
    """The product has moved since the operator opened the form."""


def products_with_stock_version():
    latest = StockMovement.objects.filter(product_id=OuterRef('pk')).order_by('-pk')
    return Product.objects.annotate(last_move=Coalesce(Subquery(latest.values('pk')[:1]), 0))


def balances_with_stock_version():
    latest = StockMove.objects.filter(lot_id=OuterRef('lot_id')).order_by('-pk')
    return StockBalance.objects.select_related('lot', 'location').annotate(
        last_move=Coalesce(Subquery(latest.values('pk')[:1]), 0),
    )


def adjusted_balance(mode, expected, amount):
    if mode == 'count':
        if amount == expected:
            raise ValidationError(_('The count matches the recorded balance. No adjustment is needed.'))
        return amount
    if amount <= 0:
        raise ValidationError(_('Enter a quantity greater than zero.'))
    if mode == 'remove':
        if amount > expected:
            raise ValidationError(_('Only %(qty)s are on hand. Enter that quantity or less.') % {'qty': f'{expected:.2f}'})
        return expected - amount
    if mode == 'add':
        return Product._meta.get_field('quantity').clean(expected + amount, None)
    raise ValueError('Unknown stock adjustment mode.')


@transaction.atomic
def post_adjustment(product, *, expected, last_movement, after, reason, actor, balance_id=None):
    after = Product._meta.get_field('quantity').clean(after, product)
    product.validate_quantity(after)
    # Keep the same product-first lock as checkout and transfers.
    if balance_id is None:
        current = products_with_stock_version().alias(balance=Round('quantity', 2)).filter(
            pk=product.pk, balance=expected, last_move=last_movement,
        )
        if not current.update(quantity=F('quantity')):
            raise StockChanged
    else:
        if not Product.objects.filter(pk=product.pk).update(quantity=F('quantity')):
            raise StockChanged
        if not balances_with_stock_version().alias(physical=Round('on_hand', 2)).filter(
            pk=balance_id, lot__product_id=product.pk, physical=expected, last_move=last_movement,
        ).exists():
            raise StockChanged

    product.refresh_from_db()
    before = product.quantity
    adjust_product(product, after=after, actor=actor, reason=reason, balance_id=balance_id)
    return StockMovement.record(product, before, actor, reason=reason)
