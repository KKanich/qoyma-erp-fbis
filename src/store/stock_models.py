
"""Receipt batches, physical location balances and paid order allocations."""
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class StockLocation(models.Model):
    code = models.SlugField(max_length=30, unique=True)
    name = models.CharField(max_length=100)

    def __str__(self):
        return self.name


class StockLot(models.Model):
    product = models.ForeignKey('store.Product', related_name='stock_lots', on_delete=models.PROTECT)
    expiry_date = models.DateField(null=True, blank=True)
    receipt_line = models.OneToOneField(
        'store.StockReceiptItem', related_name='stock_lot', null=True, blank=True, on_delete=models.PROTECT,
    )
    is_opening = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.product} / batch {self.pk}'


class StockBalance(models.Model):
    lot = models.ForeignKey(StockLot, related_name='balances', on_delete=models.PROTECT)
    location = models.ForeignKey(StockLocation, related_name='balances', on_delete=models.PROTECT)
    on_hand = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    reserved = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('lot', 'location'), name='stock_one_balance_per_location'),
            models.CheckConstraint(
                check=Q(reserved__gte=0, on_hand__gte=F('reserved')), name='stock_balance_valid',
            ),
        ]

    def save(self, *args, **kwargs):
        product = self.lot.product
        for field in ('on_hand', 'reserved'):
            value = self._meta.get_field(field).clean(getattr(self, field), self)
            product.validate_quantity(value)
            setattr(self, field, value)
        super().save(*args, **kwargs)

    @property
    def movable(self):
        return self.on_hand - self.reserved

    @property
    def available(self):
        expiry = self.lot.expiry_date
        return self.movable if expiry and expiry >= timezone.localdate() else Decimal('0.00')


class StockReservation(models.Model):
    class Closure(models.TextChoices):
        PACKED = 'packed', 'Packed'
        REPLACED = 'replaced', 'Replaced after expiry'

    order_line = models.ForeignKey('store.OrderLine', related_name='stock_reservations', on_delete=models.PROTECT)
    balance = models.ForeignKey(StockBalance, related_name='reservations', on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.CharField(max_length=12, choices=Closure.choices, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name='stock_reservation_quantity_positive'),
            models.CheckConstraint(
                check=(Q(closed_at__isnull=True, close_reason='') |
                       Q(closed_at__isnull=False, close_reason__in=('packed', 'replaced'))),
                name='stock_reservation_closure_valid',
            ),
            models.UniqueConstraint(
                fields=('order_line', 'balance'), condition=Q(closed_at__isnull=True),
                name='stock_one_active_reservation_per_balance',
            ),
        ]


class StockMove(models.Model):
    class Kind(models.TextChoices):
        OPENING = 'opening', 'Opening'
        RECEIPT = 'receipt', 'Receipt'
        SALE = 'sale', 'Point-of-sale deduction'
        PACK = 'pack', 'Packed order'
        TRANSFER = 'transfer', 'Transfer'
        ADJUSTMENT = 'adjustment', 'Adjustment'

    lot = models.ForeignKey(StockLot, related_name='moves', on_delete=models.PROTECT)
    from_location = models.ForeignKey(
        StockLocation, related_name='outgoing_moves', null=True, blank=True, on_delete=models.PROTECT,
    )
    to_location = models.ForeignKey(
        StockLocation, related_name='incoming_moves', null=True, blank=True, on_delete=models.PROTECT,
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    sale_item = models.ForeignKey('store.SaleItem', null=True, blank=True, on_delete=models.PROTECT)
    order_line = models.ForeignKey('store.OrderLine', null=True, blank=True, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=(Q(quantity__gt=0) &
                       (Q(from_location__isnull=False) | Q(to_location__isnull=False)) &
                       (Q(from_location__isnull=True) | Q(to_location__isnull=True) |
                        ~Q(from_location=F('to_location')))),
                name='stock_move_valid',
            ),
        ]

