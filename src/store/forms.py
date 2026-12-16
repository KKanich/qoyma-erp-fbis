from decimal import Decimal

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from store.services.adjustments import adjusted_balance
from .models import Product, User


class UnitProductForm(forms.ModelForm):
    """Keep the current unit for legacy requests that omit the new field."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound and self.add_prefix('unit') not in self.data:
            self.data = self.data.copy()
            self.data[self.add_prefix('unit')] = self.instance.unit


class ProductForm(UnitProductForm):
    """Catalog fields only. Stock changes go through inventory workflows."""

    class Meta:
        model = Product
        fields = ['barcode', 'name', 'name_ru', 'name_kk', 'category', 'supplier', 'unit', 'sale_price',
                  'min_quantity', 'expiry_date']
        widgets = {'expiry_date': forms.DateInput(attrs={'type': 'date'})}
        labels = {
            'barcode': _('Barcode'), 'name': _('Name'),
            'name_ru': _('Name (Russian)'), 'name_kk': _('Name (Kazakh)'), 'category': _('Category'),
            'supplier': _('Supplier'), 'sale_price': _('Sale price'),
            'min_quantity': _('Min quantity'), 'expiry_date': _('Expiry date'),
        }


class StockCountForm(forms.Form):
    quantity_labels = {'count': _('Counted stock'), 'remove': _('Quantity to remove'), 'add': _('Quantity to add')}
    counted = forms.DecimalField(label=_('Counted stock'), min_value=Decimal('0'),
                                 max_digits=10, decimal_places=2,
                                 widget=forms.NumberInput(attrs={'inputmode': 'decimal'}))
    reason = forms.CharField(max_length=200, label=_('Reason for the difference'),
                             widget=forms.TextInput(attrs={'list': 'adjustment-reasons'}))
    expected = forms.DecimalField(widget=forms.HiddenInput, min_value=0, max_digits=10, decimal_places=2)
    last_movement = forms.IntegerField(widget=forms.HiddenInput, min_value=0)

    def __init__(self, *args, mode='count', product=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.mode = mode
        self.product = product
        self.fields['counted'].label = self.quantity_labels[mode]
        step = product.quantity_step if product else '0.01'
        self.fields['counted'].widget.attrs.update(step=step, min=step if mode != 'count' else '0')

    def clean(self):
        data = super().clean()
        if 'counted' in data and 'expected' in data:
            try:
                if self.product:
                    self.product.validate_quantity(data['counted'])
                data['after'] = adjusted_balance(self.mode, data['expected'], data['counted'])
            except ValidationError as error:
                self.add_error('counted', error)
        return data


def translate_roles(form):
    """Show role names in the user's language; the stored values stay English."""
    form.fields['role'].label = _('Role')
    form.fields['role'].choices = [(value, _(label)) for value, label in User.ROLE_CHOICES if value != 'Customer']


class StaffForm(forms.ModelForm):
    """Edit an existing account. The role decides the permissions, see services/roles.py."""

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'role']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        translate_roles(self)


class StaffCreateForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ['username', 'first_name', 'last_name', 'role']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        translate_roles(self)
