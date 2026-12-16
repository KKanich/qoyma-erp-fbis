"""Manager views for physical stock by lot and location."""
from decimal import Decimal
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_http_methods

from store.models import name_q
from store.services.stock import StockError, transfer
from store.stock_models import StockBalance, StockMove

from .decorators import role_required


LOCATION_CHOICES = (
    ('sales-floor', gettext_lazy('Sales floor')),
    ('backroom', gettext_lazy('Backroom')),
)


class TransferForm(forms.Form):
    balance = forms.IntegerField(min_value=1)
    destination_code = forms.ChoiceField(choices=LOCATION_CHOICES)
    quantity = forms.DecimalField(min_value=Decimal('0.01'), max_digits=10, decimal_places=2)


@role_required('Manager', 'Admin')
@require_http_methods(['GET', 'POST'])
def stock_locations(request):
    labels = dict(LOCATION_CHOICES)
    query = request.GET.get('q', '').strip()[:150]
    location = request.GET.get('location', '')
    if location not in labels:
        location = ''
    available_only = request.GET.get('available') == '1'
    today = timezone.localdate()
    filters = urlencode({key: value for key, value in {
        'q': query,
        'location': location,
        'available': '1' if available_only else '',
    }.items() if value})
    url = reverse('stock_locations')
    if filters:
        url = f'{url}?{filters}'

    if request.method == 'POST':
        form = TransferForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            balance = get_object_or_404(
                StockBalance.objects.select_related('lot__product', 'location'),
                pk=data['balance'], location__code__in=labels,
            )
            try:
                transfer(balance, destination_code=data['destination_code'],
                         quantity=data['quantity'], actor=request.user)
            except StockError as error:
                messages.error(request, ' '.join(error.messages))
            else:
                messages.success(request, _('Moved %(quantity)s %(unit)s of %(product)s to %(location)s.') % {
                    'quantity': number_format(data['quantity'].normalize()),
                    'unit': _(balance.lot.product.unit),
                    'product': balance.lot.product.local_name,
                    'location': labels[data['destination_code']],
                })
        else:
            messages.error(request, _('Enter a valid transfer quantity and location.'))
        return redirect(url)

    balances = StockBalance.objects.filter(
        location__code__in=labels, on_hand__gt=0,
    ).select_related('lot__product', 'lot__receipt_line', 'location')
    moves = StockMove.objects.filter(kind=StockMove.Kind.TRANSFER).select_related(
        'lot__product', 'from_location', 'to_location', 'actor',
    )
    if query:
        product_filter = name_q(query, 'lot__product__') | Q(lot__product__barcode__icontains=query)
        balances = balances.filter(product_filter)
        moves = moves.filter(product_filter)
    if location:
        balances = balances.filter(location__code=location)
        moves = moves.filter(Q(from_location__code=location) | Q(to_location__code=location))
    if available_only:
        balances = balances.filter(lot__expiry_date__gte=today, on_hand__gt=F('reserved'))
    balances = balances.order_by('lot__product__name', 'lot__expiry_date', 'lot_id', 'location__name')
    return render(request, 'store/stock_locations.html', {
        'page': Paginator(balances, 25).get_page(request.GET.get('page')),
        'moves': moves.order_by('-created_at', '-pk')[:10],
        'locations': LOCATION_CHOICES,
        'filter_query': filters,
        'query': query,
        'selected_location': location,
        'today': today,
        'available_only': available_only,
    })
