from decimal import Decimal

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

from store.services.adjustments import adjusted_balance
from .models import Product, User


class ProductForm(forms.ModelForm):
    """Catalog fields only. Stock changes go through inventory workflows."""

    class Meta:
        model = Product
        fields = ['barcode', 'name', 'category', 'supplier', 'sale_price',
                  'min_quantity', 'expiry_date']
        widgets = {'expiry_date': forms.DateInput(attrs={'type': 'date'})}


class StockCountForm(forms.Form):
    quantity_labels = {'count': 'Counted stock', 'remove': 'Quantity to remove', 'add': 'Quantity to add'}
    counted = forms.DecimalField(label='Counted stock', min_value=Decimal('0'),
                                 max_digits=10, decimal_places=2,
                                 widget=forms.NumberInput(attrs={'inputmode': 'decimal'}))
    reason = forms.CharField(max_length=200, label='Reason for the difference',
                             widget=forms.TextInput(attrs={'list': 'adjustment-reasons'}))
    expected = forms.DecimalField(widget=forms.HiddenInput, min_value=0, max_digits=10, decimal_places=2)
    last_movement = forms.IntegerField(widget=forms.HiddenInput, min_value=0)

    def __init__(self, *args, mode='count', **kwargs):
        super().__init__(*args, **kwargs)
        self.mode = mode
        self.fields['counted'].label = self.quantity_labels[mode]
        if mode != 'count':
            self.fields['counted'].widget.attrs['min'] = '0.01'

    def clean(self):
        data = super().clean()
        if 'counted' in data and 'expected' in data:
            try:
                data['after'] = adjusted_balance(self.mode, data['expected'], data['counted'])
            except ValidationError as error:
                self.add_error('counted', error)
        return data


class StaffForm(forms.ModelForm):
    """Edit an existing account. The role decides the permissions, see services/roles.py."""

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'role']


class StaffCreateForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ['username', 'first_name', 'last_name', 'role']
