"""Place customer orders and run the test-payment and fulfillment workflow."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext as _

from store.models import CustomerProfile, Order, OrderLine, Product
from store.services.checkout import CheckoutError, parse_cart, post_order_sale
from store.services.stock import StockError, pack_order, with_available_stock
from store.stock_models import StockReservation


REGULARS_DISCOUNT = Decimal('0.05')
CENT = Decimal('0.01')
ZERO = Decimal('0.00')


class OrderError(ValidationError):
    """The requested checkout or order transition cannot be completed."""


@dataclass(frozen=True)
class QuotedLine:
    product: Product
    quantity: Decimal
    unit_price: Decimal
    subtotal: Decimal
    discount: Decimal


@dataclass(frozen=True)
class OrderQuote:
    lines: tuple[QuotedLine, ...]
    subtotal: Decimal
    discount: Decimal
    total_amount: Decimal


def quote_order(customer, items):
    """Use trusted catalog prices and apply the customer's group promotion."""
    _require_customer(customer)
    quantities = {}
    entries = []
    try:
        for barcode, quantity in parse_cart(items):
            entries.append((barcode, quantity))
            quantities[barcode] = quantities.get(barcode, ZERO) + quantity
    except CheckoutError as exc:
        raise OrderError(str(exc)) from exc

    products = with_available_stock(Product.objects.all()).in_bulk(quantities, field_name='barcode')
    for barcode, amount in entries:
        if barcode in products:
            try:
                products[barcode].validate_quantity(amount)
            except ValidationError as error:
                raise OrderError(error.messages) from error
    group = CustomerProfile.objects.filter(user=customer).values_list('group', flat=True).first()
    rate = REGULARS_DISCOUNT if group == CustomerProfile.Group.REGULARS else ZERO
    lines = []
    for barcode, quantity in quantities.items():
        product = products.get(barcode)
        if product is None:
            raise OrderError(_('Product with barcode %(barcode)s not found') % {'barcode': barcode})
        if product.available_quantity < quantity:
            raise OrderError(_('Insufficient stock for %(name)s. Available: %(qty)s')
                             % {'name': product.local_name, 'qty': product.available_quantity})
        subtotal = (product.sale_price * quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        discount = (subtotal * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        lines.append(QuotedLine(product, quantity, product.sale_price, subtotal, discount))

    subtotal = sum((line.subtotal for line in lines), ZERO)
    discount = sum((line.discount for line in lines), ZERO)
    try:
        Order._meta.get_field('subtotal').clean(subtotal, None)
    except ValidationError as exc:
        raise OrderError(_('Cart total exceeds the supported amount')) from exc
    if subtotal - discount <= ZERO:
        raise OrderError(_('Order total must be at least 0.01.'))
    return OrderQuote(tuple(lines), subtotal, discount, subtotal - discount)


def place_order(customer, items):
    """Save a priced order without reserving or deducting stock."""
    quote = quote_order(customer, items)
    try:
        with transaction.atomic():
            order = Order.objects.create(customer=customer, subtotal=quote.subtotal,
                                         discount=quote.discount, total_amount=quote.total_amount)
            OrderLine.objects.bulk_create([
                OrderLine(order=order, product=line.product, product_name=line.product.local_name,
                          barcode=line.product.barcode, quantity=line.quantity, unit_price=line.unit_price,
                          subtotal=line.subtotal, discount=line.discount)
                for line in quote.lines
            ])
            return order
    except IntegrityError as exc:
        raise OrderError(_('The catalog changed while placing this order. Review your cart and try again.')) from exc


@transaction.atomic
def pay_order(customer, order_id, *, approve):
    """Simulate payment, posting the sale and reserving its stock only once."""
    _require_customer(customer)
    if not isinstance(approve, bool):
        raise OrderError(_('Choose an outcome for the test payment.'))
    orders = Order.objects.filter(pk=order_id, customer=customer, is_pickup=True)
    if not approve:
        order = _owned_order(orders)
        if order.status == Order.Status.PLACED:
            raise OrderError(_('Test payment declined. You can try again.'))
        return order

    # A write before reading stock serializes competing writers on SQLite. On
    # databases with row-level locks it also claims this specific pending order.
    claimed = orders.filter(status=Order.Status.PLACED).update(status=F('status'))
    order = _owned_order(orders)
    if not claimed:
        return order
    try:
        sale = post_order_sale(order)
    except CheckoutError as exc:
        raise OrderError(str(exc)) from exc
    order.sale = sale
    order.status = Order.Status.PAID
    order.paid_at = timezone.now()
    order.save(update_fields=['sale', 'status', 'paid_at'])
    return order


def packing_reference(reservations):
    """Identify the exact active allocations displayed on a staff pick list."""
    picks = sorted((reservation.pk, reservation.quantity) for reservation in reservations)
    return sha256('\n'.join(f'{pk}:{quantity:.2f}' for pk, quantity in picks).encode('ascii')).hexdigest()


@transaction.atomic
def advance_order(actor, order_id, target, *, expected_pick_reference=None):
    """Advance a paid order through packing and counter collection, one stage at a time."""
    if actor.role not in ('Cashier', 'Manager', 'Admin'):
        raise PermissionDenied
    transitions = {
        Order.Status.PACKED: (Order.Status.PAID, 'packed_at'),
        Order.Status.COLLECTED: (Order.Status.PACKED, 'collected_at'),
    }
    if target not in transitions:
        raise OrderError(_('Unknown order status.'))
    previous, timestamp = transitions[target]
    orders = Order.objects.filter(pk=order_id, is_pickup=True)
    # Claim this state transition before reading any stock, including on SQLite.
    claimed = orders.filter(status=previous).update(status=F('status'))
    order = orders.get()
    if not claimed:
        if order.status != target:
            raise OrderError(_('This order must complete the previous step first.'))
        return order
    if target == Order.Status.PACKED:
        if expected_pick_reference is not None:
            active = StockReservation.objects.filter(
                order_line__order=order, closed_at__isnull=True,
            ).only('pk', 'quantity')
            if expected_pick_reference != packing_reference(active):
                order.packing_reallocated = True
                return order
        try:
            packed = pack_order(order, actor=actor)
        except StockError as error:
            raise OrderError(error.messages) from error
        if not packed:
            order.packing_reallocated = True
            return order
    order.status = target
    setattr(order, timestamp, timezone.now())
    order.save(update_fields=['status', timestamp])
    return order


def _require_customer(user):
    if user.role != 'Customer':
        raise PermissionDenied


def _owned_order(orders):
    try:
        return orders.get()
    except Order.DoesNotExist as exc:
        raise PermissionDenied from exc
