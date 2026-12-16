"""Physical stock counts and the inventory audit trail."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import F
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods
from django.utils.translation import gettext as _, gettext_lazy

from store.forms import StockCountForm
from store.models import Product, StockMovement, Supplier
from store.reporting.excel import build_inventory_workbook
from store.reporting.expiry_risk import expiry_risk
from store.reporting.forecast import MIN_HISTORY_DAYS
from store.reporting.replenishment import reorder_rows
from store.services.stock import with_available_stock
from store.services.adjustments import StockChanged, balances_with_stock_version, post_adjustment, products_with_stock_version
from .decorators import role_required


WRITE_OFF_REASONS = {'expired': gettext_lazy('Expired stock'), 'damaged': gettext_lazy('Damaged stock')}


@role_required('Manager', 'Admin')
@require_http_methods(['GET', 'POST'])
def adjust_stock(request, pk):
    mode = request.GET.get('mode', 'count')
    if mode not in StockCountForm.quantity_labels:
        raise Http404(_('Unknown adjustment type.'))
    reason = WRITE_OFF_REASONS.get(request.GET.get('reason')) if mode == 'remove' else None
    product = get_object_or_404(products_with_stock_version(), pk=pk)
    balance = None
    selected = request.GET.get('balance')
    if selected is not None:
        if not selected.isascii() or not selected.isdecimal() or len(selected) > 18:
            raise Http404
        balance = get_object_or_404(balances_with_stock_version(), pk=int(selected), lot__product=product)
    form = StockCountForm(request.POST if request.method == 'POST' else None, mode=mode, product=product, initial={
        'expected': balance.on_hand if balance else product.quantity,
        'last_movement': balance.last_move if balance else product.last_move,
        'reason': reason or '',
    })
    stale = False
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        try:
            movement = post_adjustment(
                product, expected=data['expected'], last_movement=data['last_movement'],
                after=data['after'], reason=data['reason'], actor=request.user,
                balance_id=balance.pk if balance else None,
            )
        except StockChanged:
            stale = True
            form.add_error(None, _('Stock changed since this count was opened. Reload the page and check the stock again.'))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _('Adjustment #%(id)s saved for %(name)s. %(before)s → %(after)s (%(change)s).') % {
                'id': movement.pk, 'name': product.local_name, 'before': f'{movement.before:.2f}',
                'after': f'{movement.after:.2f}', 'change': f'{movement.change:+.2f}'})
            return redirect('inventory_audit')
    return render(request, 'store/adjust_stock.html', {
        'product': product, 'balance': balance, 'form': form, 'mode': mode, 'stale': stale,
        'write_off_reasons': WRITE_OFF_REASONS, 'selected_reason': reason,
    })


@role_required('Manager', 'Admin')
@require_GET
def replenishment(request):
    today = timezone.localdate()
    products = with_available_stock(Product.objects.select_related('supplier'), today).filter(
        available_quantity__lte=F('min_quantity'),
    )
    return render(request, 'store/replenishment.html', {
        'rows': reorder_rows(products, today),
        'expiry_risk': expiry_risk(today),
        'minimum_history_days': MIN_HISTORY_DAYS,
        'suppliers': Supplier.objects.order_by('name', 'pk'),
    })


def movement_rows():
    return StockMovement.objects.select_related('product', 'sale_item', 'receipt_item')


@role_required('Manager', 'Admin')
@require_GET
def inventory_audit(request):
    page = Paginator(movement_rows().order_by('-pk'), 50).get_page(request.GET.get('page'))
    return render(request, 'store/inventory_audit.html', {'page': page})


@role_required('Manager', 'Admin')
@require_GET
def inventory_xlsx(request):
    workbook = build_inventory_workbook(movement_rows().order_by('pk').iterator())
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="inventory_audit_{timezone.localdate()}.xlsx"'
    workbook.save(response)
    return response
