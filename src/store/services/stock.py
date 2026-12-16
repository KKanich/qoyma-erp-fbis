
"""Store stock operations. Location balances are authoritative for allocation."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models import Case, DecimalField, Exists, F, OuterRef, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce, Round
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from store.models import Order, Product
from store.stock_models import StockBalance, StockLocation, StockLot, StockMove, StockReservation


SALES_FLOOR = 'sales-floor'
BACKROOM = 'backroom'
LOCATION_NAMES = {SALES_FLOOR: 'Sales floor', BACKROOM: 'Backroom'}
ZERO = Decimal('0.00')


class StockError(ValidationError):
    """A stock operation could not be completed without breaking inventory guarantees."""


def locations(*, using=DEFAULT_DB_ALIAS):
    """Return the two store locations, restoring fixtures after a test/database flush."""
    queryset = StockLocation.objects.using(using).filter(code__in=LOCATION_NAMES)
    existing = set(queryset.values_list('code', flat=True))
    for code in LOCATION_NAMES.keys() - existing:
        _location(code, using)
    return queryset.order_by('name')


def _available_balances(today, location_code=None):
    balances = StockBalance.objects.filter(lot__expiry_date__gte=today, on_hand__gt=F('reserved'))
    if location_code:
        balances = balances.filter(location__code=location_code)
    return balances


def _available_total(balances):
    totals = (balances.values('lot__product_id')
              .annotate(total=Round(Sum(F('on_hand') - F('reserved')), 2))
              .values('total'))
    amount = DecimalField(max_digits=10, decimal_places=2)
    return Coalesce(Subquery(totals, output_field=amount), Value(ZERO))


def with_available_stock(queryset, today=None, *, sales_floor_only=False):
    """Inventory spans both locations. Register stock and expiry use only sellable floor batches."""
    today = today or timezone.localdate()
    tracked = StockLot.objects.filter(product_id=OuterRef('pk'))
    balances = _available_balances(today, SALES_FLOOR if sales_floor_only else None).filter(
        lot__product_id=OuterRef('pk'),
    )
    # Legacy stock with no lots is materialized on the sales floor by _opening_lot.
    products = queryset.annotate(available_quantity=Case(
        When(Exists(tracked), then=_available_total(balances)),
        When(expiry_date__gte=today, then=F('quantity')),
        default=Value(ZERO),
        output_field=DecimalField(max_digits=10, decimal_places=2),
    ))
    if sales_floor_only:
        products = products.annotate(stock_expiry=Case(
            When(Exists(tracked), then=Subquery(balances.order_by('lot__expiry_date').values('lot__expiry_date')[:1])),
            When(quantity__gt=0, expiry_date__gte=today, then=F('expiry_date')),
        ))
    return products


def restock_products(today=None):
    """Products at or below their floor minimum with usable stock to transfer."""
    today = today or timezone.localdate()
    floor = _available_balances(today, SALES_FLOOR).filter(lot__product_id=OuterRef('pk'))
    backroom = _available_balances(today, BACKROOM).filter(lot__product_id=OuterRef('pk'))
    return Product.objects.annotate(
        floor_quantity=_available_total(floor),
        backroom_quantity=_available_total(backroom),
        next_expiry=Subquery(backroom.order_by('lot__expiry_date').values('lot__expiry_date')[:1]),
    ).filter(backroom_quantity__gt=0, floor_quantity__lte=F('min_quantity')).order_by(
        'floor_quantity', 'next_expiry', 'name', 'pk',
    )


def quantity_available(product, today=None):
    return with_available_stock(Product.objects.using(_database(product)), today).values_list(
        'available_quantity', flat=True,
    ).get(pk=product.pk)


def ensure_opening(product, *, actor=None):
    """Materialize an untracked product's book quantity without inventing receipt provenance."""
    using = _database(product)
    with transaction.atomic(using=using):
        current = _lock_product(product.pk, using)
        return _opening_lot(current, actor, using)


def receive_line(line, *, actor, location_code=BACKROOM):
    """Post one receipt line into its own batch at the selected location."""
    using = _database(line)
    with transaction.atomic(using=using):
        current = _lock_product(line.product_id, using)
        already_received = StockLot.objects.using(using).filter(receipt_line_id=line.pk).first()
        if already_received:
            line.product.quantity = current.quantity
            return already_received
        _opening_lot(current, actor, using)
        location = _location(location_code, using)
        quantity = _checked_amount(line.quantity, positive=True)
        current.validate_quantity(quantity)
        lot = StockLot.objects.using(using).create(
            product=current, receipt_line=line, expiry_date=line.expiry_date,
        )
        balance = StockBalance.objects.using(using).create(lot=lot, location=location, on_hand=quantity)
        _move(balance, actor, StockMove.Kind.RECEIPT, quantity, to_location=location, using=using)
        line.product.quantity = _update_book(current, current.quantity + quantity, using)
        return lot


def consume(product, quantity, *, actor, sale_item=None, today=None):
    """Deduct a register sale from the sales floor in FEFO order."""
    using = _database(product)
    today = today or timezone.localdate()
    with transaction.atomic(using=using):
        current = _lock_product(product.pk, using)
        _opening_lot(current, actor, using)
        quantity = _checked_amount(quantity, positive=True)
        current.validate_quantity(quantity)
        allocations = _allocate(current, quantity, today, using)
        for balance, units in allocations:
            balance.on_hand -= units
            balance.save(update_fields=['on_hand'], using=using)
            _move(balance, actor, StockMove.Kind.SALE, units, from_location=balance.location,
                  sale_item=sale_item, using=using)
        product.quantity = _update_book(current, current.quantity - quantity, using)


def reserve_order_line(order_line, *, actor, today=None):
    """Allocate a paid line once; physical stock moves later when staff packs it."""
    using = _database(order_line)
    today = today or timezone.localdate()
    with transaction.atomic(using=using):
        current = _lock_product(order_line.product_id, using)
        if StockReservation.objects.using(using).filter(order_line=order_line).exists():
            raise StockError(_('Stock has already been allocated for this order line.'))
        _opening_lot(current, actor, using)
        quantity = _checked_amount(order_line.quantity, positive=True)
        current.validate_quantity(quantity)
        _reserve(order_line, _allocate_pickup(current, quantity, today, using), using)
        order_line.product.quantity = _update_book(current, current.quantity - quantity, using)


def pack_order(order, *, actor):
    """Pack the listed batches, or return False after refreshing an expired pick list."""
    using = _database(order)
    today = timezone.localdate()
    with transaction.atomic(using=using):
        # Lock the order once, then lock its products in a stable order.
        Order.objects.using(using).filter(pk=order.pk).update(status=F('status'))
        lines = list(order.lines.using(using).order_by('product_id', 'pk'))
        if not lines:
            raise StockError(_('The order has no items to pack.'))
        products = {pk: _lock_product(pk, using) for pk in sorted({line.product_id for line in lines})}
        pick_list = []
        refreshed = False
        for line in lines:
            reservations = list(_active_reservations(line, using))
            allocated = sum((r.quantity for r in reservations), ZERO)
            if allocated != line.quantity:
                raise StockError(_('The paid order does not have a complete stock allocation.'))
            expired = [item for item in reservations if not item.balance.lot.expiry_date
                       or item.balance.lot.expiry_date < today]
            if expired:
                for item in expired:
                    _close(item, StockReservation.Closure.REPLACED, using)
                missing = sum(item.quantity for item in expired)
                _reserve(line, _allocate_pickup(products[line.product_id], missing, today, using), using)
                refreshed = True
            pick_list.extend(reservations)
        if refreshed:
            # A staff member must view the new lot and location before confirming the physical pick.
            return False

        for reservation in pick_list:
            balance = reservation.balance
            _close(reservation, StockReservation.Closure.PACKED, using)
            _move(balance, actor, StockMove.Kind.PACK, reservation.quantity, from_location=balance.location,
                  order_line_id=reservation.order_line_id, using=using)
        return True


def transfer(balance, *, destination_code, quantity, actor):
    """Move unreserved physical units and preserve lot identity and book stock."""
    using = _database(balance)
    product_id = balance.lot.product_id
    with transaction.atomic(using=using):
        product = _lock_product(product_id, using)
        source = StockBalance.objects.using(using).select_related('location').get(pk=balance.pk)
        destination = _location(destination_code, using)
        if source.location_id == destination.pk:
            raise StockError(_('Choose a different destination location.'))
        quantity = _checked_amount(quantity, positive=True)
        try:
            product.validate_quantity(quantity)
        except ValidationError as error:
            raise StockError(error.messages) from error
        if quantity > source.movable:
            raise StockError(_('Only %(quantity)s unreserved units can be moved.')
                             % {'quantity': source.movable})
        target, _created = StockBalance.objects.using(using).get_or_create(lot_id=source.lot_id,
                                                                            location=destination)
        target.on_hand = _checked_amount(target.on_hand + quantity)
        source.on_hand -= quantity
        source.save(update_fields=['on_hand'], using=using)
        target.save(update_fields=['on_hand'], using=using)
        return _move(source, actor, StockMove.Kind.TRANSFER, quantity, from_location=source.location,
                     to_location=destination, using=using)


def adjust_product(product, *, after, actor, reason='', balance_id=None):
    """Correct the product's book stock or the physical count of a specific balance."""
    using = _database(product)
    with transaction.atomic(using=using):
        current = _lock_product(product.pk, using)
        _opening_lot(current, actor, using)
        after = _checked_amount(after)
        current.validate_quantity(after)
        balances = StockBalance.objects.using(using).filter(lot__product=current).select_related('location')
        if balance_id is not None:
            balance = balances.filter(pk=balance_id).first()
            if balance is None:
                raise StockError(_('Choose a stock balance for this product.'))
            if after < balance.reserved:
                raise StockError(_('The count cannot remove units reserved for paid orders.'))
            delta = after - balance.on_hand
            balance.on_hand = after
            balance.save(update_fields=['on_hand'], using=using)
            if delta:
                direction = {'to_location': balance.location} if delta > 0 else {'from_location': balance.location}
                _move(balance, actor, StockMove.Kind.ADJUSTMENT, abs(delta), reason=reason, using=using, **direction)
        else:
            delta = after - current.quantity
            if delta > 0:
                location = _location(SALES_FLOOR, using)
                lot = StockLot.objects.using(using).create(product=current, expiry_date=current.expiry_date)
                balance = StockBalance.objects.using(using).create(lot=lot, location=location, on_hand=delta)
                _move(balance, actor, StockMove.Kind.ADJUSTMENT, delta, to_location=location,
                      reason=reason, using=using)
            elif delta < 0:
                ordered = balances.filter(on_hand__gt=F('reserved')).order_by(
                    F('lot__expiry_date').asc(nulls_first=True), 'lot_id', 'pk',
                )
                for balance, units in _plan(ordered, -delta, _('The count would remove units reserved for paid orders.')):
                    balance.on_hand -= units
                    balance.save(update_fields=['on_hand'], using=using)
                    _move(balance, actor, StockMove.Kind.ADJUSTMENT, units, from_location=balance.location,
                          reason=reason, using=using)
        product.quantity = _update_book(current, current.quantity + delta, using)
        return product.quantity


def _database(instance):
    return instance._state.db or DEFAULT_DB_ALIAS


def _lock_product(pk, using):
    # A write before reading either stock representation serializes competing SQLite writers.
    products = Product.objects.using(using)
    products.filter(pk=pk).update(quantity=F('quantity'))
    return products.get(pk=pk)


def _location(code, using):
    if code not in LOCATION_NAMES:
        raise StockError(_('Choose a valid stock location.'))
    location, _created = StockLocation.objects.using(using).get_or_create(code=code, defaults={'name': LOCATION_NAMES[code]})
    return location


def _opening_lot(product, actor, using):
    lots = StockLot.objects.using(using).filter(product=product)
    if product.quantity <= ZERO or lots.exists():
        return None
    location = _location(SALES_FLOOR, using)
    lot = lots.create(product=product, expiry_date=product.expiry_date, is_opening=True)
    balance = StockBalance.objects.using(using).create(lot=lot, location=location, on_hand=product.quantity)
    _move(balance, actor, StockMove.Kind.OPENING, product.quantity, to_location=location, using=using)
    return lot


def order_by_fefo(balances):
    """Use the earliest expiry, preferring the sales floor when expiry dates match."""
    return balances.order_by(
        'lot__expiry_date', Case(When(location__code=SALES_FLOOR, then=0), default=1), 'lot_id', 'pk',
    )


def _allocate_pickup(product, quantity, today, using):
    balances = order_by_fefo(StockBalance.objects.using(using).filter(
        lot__product=product, lot__expiry_date__gte=today, on_hand__gt=F('reserved'),
    ).select_related('location'))
    return _plan(
        balances, quantity, _('Insufficient stock for %(name)s in unexpired, unreserved batches.')
        % {'name': product.local_name},
    )


def _allocate(product, quantity, today, using):
    balances = _available_balances(today, SALES_FLOOR).using(using).filter(lot__product=product)
    return _plan(
        order_by_fefo(balances.select_related('location')), quantity,
        _('Insufficient stock on the sales floor for %(name)s. Ask a manager to restock.')
        % {'name': product.local_name},
    )


def _plan(balances, quantity, unavailable_message):
    allocations = []
    needed = quantity
    for balance in balances:
        units = min(balance.movable, needed)
        allocations.append((balance, units))
        needed -= units
        if not needed:
            return allocations
    raise StockError(unavailable_message)


def _reserve(line, allocations, using):
    for balance, units in allocations:
        balance.reserved += units
        balance.save(update_fields=['reserved'], using=using)
        reservation, created = StockReservation.objects.using(using).get_or_create(
            order_line=line, balance=balance, closed_at__isnull=True, defaults={'quantity': units},
        )
        if not created:
            reservation.quantity += units
            reservation.save(update_fields=['quantity'], using=using)


def _active_reservations(line, using):
    return StockReservation.objects.using(using).filter(order_line=line, closed_at__isnull=True).select_related(
        'balance__lot', 'balance__location',
    ).order_by('pk')


def _close(reservation, reason, using):
    quantity = reservation.quantity
    changes = {'reserved': Round(F('reserved') - quantity, 2)}
    if reason == StockReservation.Closure.PACKED:
        changes['on_hand'] = Round(F('on_hand') - quantity, 2)
    if not StockBalance.objects.using(using).filter(pk=reservation.balance_id, reserved__gte=quantity).update(**changes):
        raise StockError(_('The reserved units no longer match this order.'))
    reservation.closed_at = timezone.now()
    reservation.close_reason = reason
    reservation.save(update_fields=['closed_at', 'close_reason'], using=using)


def _update_book(product, quantity, using):
    quantity = _checked_amount(quantity)
    Product.objects.using(using).filter(pk=product.pk).update(quantity=quantity)
    product.quantity = quantity
    return quantity


def _checked_amount(quantity, *, positive=False):
    try:
        quantity = Product._meta.get_field('quantity').clean(quantity, None)
    except ValidationError as exc:
        raise StockError(exc.messages) from exc
    if positive and quantity <= ZERO:
        raise StockError(_('Enter a quantity greater than zero.'))
    return quantity


def _move(balance, actor, kind, quantity, *, using, **fields):
    return StockMove.objects.using(using).create(
        lot_id=balance.lot_id, actor=actor, kind=kind, quantity=quantity, **fields,
    )

