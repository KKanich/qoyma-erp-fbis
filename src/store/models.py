import uuid

from django.db import models, router, transaction
from django.db.models import F
from django.db.models.functions import Round
from django.core.exceptions import ValidationError
from django.contrib.auth.models import AbstractUser
from django.utils.translation import gettext_lazy as _
from django.utils.translation import get_language

from .catalog_names import NAMES, catalog_name
from .stock_models import StockBalance, StockLocation, StockLot, StockMove, StockReservation
from django.core.validators import MinValueValidator, RegexValidator
from decimal import Decimal

class User(AbstractUser):
    class Meta:
        verbose_name = _('User')
        verbose_name_plural = _('Users')

    ROLE_CHOICES = (
        ('Admin', _('Admin')),
        ('Manager', _('Manager')),
        ('Cashier', _('Cashier')),
        ('Customer', _('Customer')),
    )
    role = models.CharField(verbose_name=_('Role'), max_length=20, choices=ROLE_CHOICES, default='Cashier')


class CustomerProfile(models.Model):
    """Customer group for the automatic pickup promotion."""

    class Group(models.TextChoices):
        STANDARD = 'standard', _('Standard')
        REGULARS = 'regulars', _('Regulars')

    user = models.OneToOneField(User, related_name='customer_profile', on_delete=models.CASCADE)
    group = models.CharField(max_length=10, choices=Group.choices, default=Group.STANDARD)


class LocalNameMixin:
    """name is the base (English) name; name_ru / name_kk are shown in that interface language."""

    @property
    def local_name(self):
        lang = (get_language() or 'en')[:2]
        if lang in ('ru', 'kk'):
            return getattr(self, f'name_{lang}', '') or catalog_name(self.name, lang)
        return self.name


def name_q(query, prefix=''):
    """Q for a product/category name in EN, RU or KZ.

    SQLite LIKE ignores case only for Latin letters, so Cyrillic is also tried
    in lower case, Capitalized and as typed."""
    variants = {query, query.lower(), query.capitalize()}
    q = models.Q()
    for field in ('name', 'name_ru', 'name_kk'):
        for v in variants:
            q |= models.Q(**{f'{prefix}{field}__icontains': v})
    matches = [key for key, labels in NAMES.items()
               if any(query.casefold() in text.casefold() for text in labels.values())]
    if matches:
        q |= models.Q(**{f'{prefix}name__in': matches})
    return q


class Category(LocalNameMixin, models.Model):
    class Meta:
        verbose_name = _('Category')
        verbose_name_plural = _('Categories')

    name = models.CharField(verbose_name=_('Name'), max_length=100, unique=True)
    name_ru = models.CharField(_('Name (Russian)'), max_length=100, blank=True, default='')
    name_kk = models.CharField(_('Name (Kazakh)'), max_length=100, blank=True, default='')
    description = models.TextField(verbose_name=_('Description'), blank=True, null=True)

    def __str__(self):
        return self.local_name

class Supplier(models.Model):
    class Meta:
        verbose_name = _('Supplier')
        verbose_name_plural = _('Suppliers')
        constraints = [models.CheckConstraint(check=models.Q(lead_time_days__gte=1), name='supplier_lead_positive')]

    name = models.CharField(verbose_name=_('Name'), max_length=150)
    phone = models.CharField(verbose_name=_('Phone'), max_length=30)
    email = models.EmailField(verbose_name=_('Email'), blank=True, null=True)
    lead_time_days = models.PositiveSmallIntegerField(verbose_name=_('Lead time (days)'), default=3, validators=[MinValueValidator(1)])

    def __str__(self):
        return self.name

barcode_validator = RegexValidator(
    regex=r'^\d{13}$',
    message=_('Barcode must be exactly 13 digits (EAN-13).'),
)


class Product(LocalNameMixin, models.Model):
    class Unit(models.TextChoices):
        PIECE = 'pcs', _('Pieces (pcs)')
        KILOGRAM = 'kg', _('Kilograms (kg)')
        LITRE = 'L', _('Litres (L)')

    class Meta:
        verbose_name = _('Product')
        verbose_name_plural = _('Products')
        constraints = [
            models.CheckConstraint(
                check=(models.Q(unit__in=('kg', 'L')) |
                       models.Q(unit='pcs', quantity=Round('quantity'), min_quantity=Round('min_quantity'))),
                name='product_unit_quantities',
            ),
        ]

    unit = models.CharField(_('Unit of measure'), max_length=3, choices=Unit.choices, default=Unit.PIECE)
    barcode = models.CharField(verbose_name=_('Barcode'), max_length=13, unique=True, validators=[barcode_validator])
    name = models.CharField(verbose_name=_('Name'), max_length=200)
    name_ru = models.CharField(_('Name (Russian)'), max_length=200, blank=True, default='')
    name_kk = models.CharField(_('Name (Kazakh)'), max_length=200, blank=True, default='')
    category = models.ForeignKey(Category, verbose_name=_('Category'), on_delete=models.RESTRICT)
    supplier = models.ForeignKey(Supplier, verbose_name=_('Supplier'), on_delete=models.SET_NULL, null=True, blank=True)
    sale_price = models.DecimalField(verbose_name=_('Sale price'), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    quantity = models.DecimalField(verbose_name=_('Quantity'), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.00'))])
    min_quantity = models.DecimalField(verbose_name=_('Min quantity'), max_digits=10, decimal_places=2, default=Decimal('5.00'), validators=[MinValueValidator(Decimal('0.00'))])
    expiry_date = models.DateField(verbose_name=_('Expiry date'))

    @property
    def quantity_step(self):
        return '1' if self.unit == self.Unit.PIECE else '0.01'

    def validate_quantity(self, value):
        """Check the unit after the numeric field has validated precision and range."""
        if self.unit == self.Unit.PIECE and value != value.to_integral_value():
            raise ValidationError(_('%(name)s is sold by the piece. Enter a whole quantity.') % {
                'name': self.local_name,
            })

    def clean(self):
        super().clean()
        for value in (self.quantity, self.min_quantity):
            if isinstance(value, Decimal) and value.is_finite():
                self.validate_quantity(value)
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values('unit', 'quantity').first()
            if previous and previous['unit'] != self.unit and (
                previous['quantity'] or StockMovement.objects.filter(product_id=self.pk).exists()
                or SaleItem.objects.filter(product_id=self.pk).exists()
                or StockReceiptItem.objects.filter(product_id=self.pk).exists()
                or StockLot.objects.filter(product_id=self.pk).exists()
                or OrderLine.objects.filter(product_id=self.pk).exists()
            ):
                raise ValidationError(_('Create a new product to change the unit after stock or transactions exist.'))

    def save(self, *args, **kwargs):
        # Validate products saved outside model forms as well.
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.local_name} ({self.barcode})'

class StockReceipt(models.Model):
    def __str__(self):
        return str(_('Stock receipt #%(id)s') % {'id': self.pk})

    class Meta:
        verbose_name = _('Stock receipt')
        verbose_name_plural = _('Stock receipts')

    supplier = models.ForeignKey(Supplier, verbose_name=_('Supplier'), on_delete=models.RESTRICT)
    received_at = models.DateTimeField(verbose_name=_('Received at'), auto_now_add=True)
    received_by = models.ForeignKey(User, verbose_name=_('Received by'), on_delete=models.RESTRICT)
    total_amount = models.DecimalField(verbose_name=_('Total amount'), max_digits=12, decimal_places=2, default=Decimal('0.00'))

    posted = models.BooleanField(verbose_name=_('Posted'), default=False, editable=False)

    def post(self, *, actor=None, location_code=None):
        """Apply all receipt lines exactly once, together with the posting marker."""
        from store.services.stock import BACKROOM, receive_line

        if self.pk is None:
            raise ValidationError('Save the receipt before posting it.')
        using = self._state.db or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            claimed = type(self).objects.using(using).filter(
                pk=self.pk, posted=False,
            ).update(posted=True)
            if not claimed:
                self.refresh_from_db(using=using)
                return False
            items = list(self.items.using(using).order_by('product_id', 'pk'))
            if not items:
                raise ValidationError('A receipt must contain at least one item.')
            total = Decimal('0.00')
            receipt_actor = actor or self.received_by
            for item in items:
                item.full_clean()
                total += item.quantity * item.purchase_price
                product = Product.objects.using(using).select_for_update().get(pk=item.product_id)
                item.product = product
                before = product.quantity
                receive_line(item, actor=receipt_actor, location_code=location_code or BACKROOM)
                StockMovement.record(product, before, receipt_actor, receipt_item=item)
            total = total.quantize(Decimal('0.01'))
            self._meta.get_field('total_amount').clean(total, self)
            type(self).objects.using(using).filter(pk=self.pk).update(total_amount=total)
        self.posted = True
        self.total_amount = total
        return True

class ProductQuantityLine(models.Model):
    """Use the product's unit for receipt and sale lines, including Django admin inlines."""

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        if self.product_id and isinstance(self.quantity, Decimal) and self.quantity.is_finite():
            self.product.validate_quantity(self.quantity)

    def save(self, *args, **kwargs):
        self.quantity = self._meta.get_field('quantity').clean(self.quantity, self)
        self.product.validate_quantity(self.quantity)
        super().save(*args, **kwargs)


class StockReceiptItem(ProductQuantityLine):
    def __str__(self):
        return str(_('Stock receipt item #%(id)s') % {'id': self.pk})

    class Meta:
        verbose_name = _('Stock receipt item')
        verbose_name_plural = _('Stock receipt items')

    stock_receipt = models.ForeignKey(StockReceipt, related_name='items', on_delete=models.CASCADE)
    product = models.ForeignKey(Product, verbose_name=_('Product'), on_delete=models.RESTRICT)
    quantity = models.DecimalField(verbose_name=_('Quantity'), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    purchase_price = models.DecimalField(verbose_name=_('Purchase price'), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    expiry_date = models.DateField(verbose_name=_('Expiry date'), null=True, blank=True)  # expiry of the delivered batch

class Sale(models.Model):
    def __str__(self):
        return str(_('Sale #%(id)s') % {'id': self.pk})

    class Meta:
        verbose_name = _('Sale')
        verbose_name_plural = _('Sales')

    TEST_PAYMENT = 'Test_Card'
    POS_PAYMENT_CHOICES = (
        ('Cash', _('Cash')),
        ('Kaspi_QR', 'Kaspi QR'),
        ('Card', _('Card')),
    )
    PAYMENT_CHOICES = POS_PAYMENT_CHOICES + ((TEST_PAYMENT, _('Test card')),)
    cashier = models.ForeignKey(User, verbose_name=_('Cashier'), on_delete=models.RESTRICT, null=True, blank=True)
    created_at = models.DateTimeField(verbose_name=_('Created at'), auto_now_add=True)
    total_amount = models.DecimalField(verbose_name=_('Total amount'), max_digits=12, decimal_places=2, default=Decimal('0.00'))
    payment_method = models.CharField(verbose_name=_('Payment method'), max_length=20, choices=PAYMENT_CHOICES, default='Cash')

    @property
    def actor(self):
        if self.cashier_id is not None:
            return self.cashier
        order = getattr(self, 'online_order', None)
        return order.customer if order else None

    @property
    def actor_label(self):
        actor = self.actor
        return (actor.get_full_name() or actor.username) if actor else 'Online sale'


class SaleItem(ProductQuantityLine):
    def __str__(self):
        return str(_('Sale item #%(id)s') % {'id': self.pk})

    class Meta:
        verbose_name = _('Sale item')
        verbose_name_plural = _('Sale items')

    sale = models.ForeignKey(Sale, related_name='items', on_delete=models.CASCADE)
    product = models.ForeignKey(Product, verbose_name=_('Product'), on_delete=models.RESTRICT)
    quantity = models.DecimalField(verbose_name=_('Quantity'), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    unit_price = models.DecimalField(verbose_name=_('Unit price'), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    discount = models.DecimalField(verbose_name=_('Discount'), max_digits=12, decimal_places=2, default=Decimal('0.00'))
    subtotal = models.DecimalField(verbose_name=_('Subtotal'), max_digits=12, decimal_places=2)


class Order(models.Model):
    """Pickup orders and read-only history from the former delivery channel."""

    class Status(models.TextChoices):
        PLACED = 'placed', _('Placed')
        PAID = 'paid', _('Paid')
        PACKED = 'packed', _('Ready for pickup')
        COLLECTED = 'collected', _('Collected')
        DELIVERED = 'delivered', _('Delivered')

    customer = models.ForeignKey(User, related_name='orders', on_delete=models.PROTECT)
    sale = models.OneToOneField(Sale, related_name='online_order', on_delete=models.PROTECT, null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLACED)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    packed_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    is_pickup = models.BooleanField(default=True)
    collected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(name='order_fulfillment_valid', check=(
            models.Q(status='collected', is_pickup=True, sale__isnull=False, paid_at__isnull=False,
                     packed_at__isnull=False, collected_at__isnull=False, delivered_at__isnull=True)
            | (models.Q(collected_at__isnull=True) & (
                models.Q(status='placed', sale__isnull=True, paid_at__isnull=True,
                         packed_at__isnull=True, delivered_at__isnull=True)
                | (models.Q(sale__isnull=False, paid_at__isnull=False) & (
                    models.Q(status='paid', packed_at__isnull=True, delivered_at__isnull=True)
                    | models.Q(status='packed', packed_at__isnull=False, delivered_at__isnull=True)
                    | models.Q(status='delivered', is_pickup=False, packed_at__isnull=False, delivered_at__isnull=False)
                ))
            ))
        ))]

    def __str__(self):
        return f'Order #{self.pk}'


def translated_snapshot(line):
    """Keep renamed products identifiable by their recorded name."""
    product = line.product
    if line.product_name in (product.name, product.name_ru, product.name_kk):
        return product.local_name
    return line.product_name


class OrderLine(ProductQuantityLine):
    display_name = property(translated_snapshot)

    order = models.ForeignKey(Order, related_name='lines', on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.RESTRICT)
    product_name = models.CharField(max_length=200)
    barcode = models.CharField(max_length=13)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))


class StockMovement(models.Model):
    """One committed stock change. Source lines identify sales and deliveries."""
    display_name = property(translated_snapshot)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(auto_now_add=True)
    product_name = models.CharField(max_length=200)
    barcode = models.CharField(max_length=13)
    username = models.CharField(max_length=150)
    before = models.DecimalField(max_digits=10, decimal_places=2)
    after = models.DecimalField(max_digits=10, decimal_places=2)
    sale_item = models.OneToOneField(SaleItem, null=True, on_delete=models.PROTECT)
    receipt_item = models.OneToOneField(StockReceiptItem, null=True, on_delete=models.PROTECT)
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        verbose_name = _('Stock movement')
        verbose_name_plural = _('Stock movements')
        constraints = [
            models.CheckConstraint(name='stock_movement_valid', check=(
                models.Q(before__gte=0, after__gte=0) & (
                    models.Q(sale_item__isnull=False, receipt_item__isnull=True, after__lt=F('before'), reason='')
                    | models.Q(receipt_item__isnull=False, sale_item__isnull=True, after__gt=F('before'), reason='')
                    | (models.Q(sale_item__isnull=True, receipt_item__isnull=True)
                       & ~models.Q(reason='') & ~models.Q(after=F('before')))
                )
            )),
        ]

    @classmethod
    def record(cls, product, before, actor, **source):
        return cls.objects.using(product._state.db).create(
            product=product, actor=actor, username=actor.username,
            product_name=product.name, barcode=product.barcode,
            before=before, after=product.quantity, **source,
        )

    @property
    def change(self):
        return self.after - self.before

    @property
    def kind(self):
        if self.sale_item_id:
            return 'Sale'
        if self.receipt_item_id:
            return 'Receipt'
        return 'Adjustment'

    @property
    def reference(self):
        if self.sale_item_id:
            return _('Sale #%(id)s') % {'id': self.sale_item.sale_id}
        if self.receipt_item_id:
            return _('Stock receipt #%(id)s') % {'id': self.receipt_item.stock_receipt_id}
        return self.reason


class ReceiptScanSession(models.Model):
    """Short-lived phone pairing for one open receipt form or POS screen."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    receipt = models.ForeignKey(StockReceipt, null=True, blank=True, on_delete=models.CASCADE)
    purpose = models.CharField(max_length=10, default='receipt', choices=[
        ('receipt', 'Stock receipt'), ('pos', 'POS checkout'),
    ])
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    heartbeat_at = models.DateTimeField()
    phone_opened_at = models.DateTimeField(null=True, blank=True)  # set when the phone opens the scanner link
    closed = models.BooleanField(default=False)


class ReceiptScanEvent(models.Model):
    session = models.ForeignKey(ReceiptScanSession, related_name='events', on_delete=models.CASCADE)
    request_id = models.UUIDField()
    barcode = models.CharField(max_length=13)
    status = models.CharField(max_length=12, default='pending', choices=[
        ('pending', 'Pending'), ('applied', 'Applied'), ('rejected', 'Rejected'),
    ])
    message = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['session', 'request_id'], name='unique_receipt_scan_request',
        )]
