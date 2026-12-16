"""Qoyma mobile app (installable PWA) for Cashier, Manager and Admin.

Every screen reuses the same business rules as the desktop pages:
checkout -> /api/checkout/, receiving -> services.receiving.receive_stock,
write-offs -> services.adjustments.post_adjustment, report -> reporting.sales,
staff -> StaffForm / StaffCreateForm + services.roles.apply_role.
"""
import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from store.forms import ProductForm, StaffCreateForm, StaffForm
from store.models import Product, Sale, StockMovement, Supplier, User, name_q
from store.reporting.inventory import with_stock_expiry
from store.reporting.sales import daily_sales_summary
from store.services.adjustments import StockChanged, adjusted_balance, post_adjustment, products_with_stock_version
from store.services.receiving import receive_stock
from store.services.roles import apply_role
from store.services.stock import restock_products, with_available_stock
from .decorators import role_required
from .reports import _report_day, period_context

ALL_ROLES = ('Cashier', 'Manager', 'Admin')
STAFF = ('Manager', 'Admin')
# Values are stored in StockMovement.reason in English; templates show them with {% trans %}.
WRITE_OFF_REASONS = {'damaged': 'Damaged stock', 'expired': 'Expired stock'}


def products_payload(*, sales_floor_only=False):
    return {p.barcode: {'id': p.pk, 'name': p.local_name, 'unit': p.unit, 'price': str(p.sale_price), 'stock': f'{p.available_quantity:.2f}'}
            for p in with_available_stock(Product.objects.order_by('name'), sales_floor_only=sales_floor_only)}


# ---------- Home ----------

@role_required(*ALL_ROLES)
@require_GET
def home(request):
    if request.user.role == 'Cashier':
        return redirect('app_sell')
    today = timezone.localdate()
    summary = daily_sales_summary(today)
    low = summary['low_stock']
    expiring = with_stock_expiry(Product.objects.all()).filter(stock_expiry__lte=today + timedelta(days=7)).count()
    return render(request, 'store/mobile/home.html', {
        'tab': 'home', 'summary': summary, 'low_count': len(low), 'expiring_count': expiring,
        'restock_count': restock_products(today).count(),
    })


# ---------- Cashier: sell ----------

@ensure_csrf_cookie
@role_required(*ALL_ROLES)
@require_GET
def sell(request):
    return render(request, 'store/mobile/sell.html', {'tab': 'sell', 'products_json': products_payload(sales_floor_only=True)})


@role_required(*ALL_ROLES)
@require_GET
def my_sales(request):
    today = timezone.localdate()
    sales = (Sale.objects.filter(cashier=request.user, created_at__date=today)
             .prefetch_related('items__product').order_by('-created_at'))
    total = sales.aggregate(s=Sum('total_amount'))['s'] or Decimal('0.00')
    return render(request, 'store/mobile/sales.html', {'tab': 'sales', 'sales': sales, 'total': total})


# ---------- Manager: stock ----------

@role_required(*STAFF)
@require_GET
def stock(request):
    products = with_stock_expiry(with_available_stock(Product.objects.select_related('category'))).order_by('name')
    query = request.GET.get('q', '').strip()
    view = request.GET.get('show', '')
    if query:
        products = products.filter(name_q(query) | Q(barcode__icontains=query)
                                   | name_q(query, 'category__') | Q(supplier__name__icontains=query))
    if view == 'low':
        products = products.filter(available_quantity__lte=F('min_quantity'))
    elif view == 'expiring':
        products = products.filter(stock_expiry__lte=timezone.localdate() + timedelta(days=7)).order_by('stock_expiry')
    return render(request, 'store/mobile/stock.html', {
        'tab': 'stock', 'products': products[:100], 'query': query, 'show': view,
        'soon': timezone.localdate() + timedelta(days=7),
    })


@role_required(*STAFF)
@require_http_methods(['GET', 'POST'])
def product_detail(request, pk):
    products = with_stock_expiry(with_available_stock(products_with_stock_version().select_related('category', 'supplier')))
    product = get_object_or_404(products, pk=pk)
    error = None
    if request.method == 'POST':
        reason = WRITE_OFF_REASONS.get(request.POST.get('reason'))
        try:
            quantity = Product._meta.get_field('quantity')
            amount = quantity.clean(request.POST.get('qty', ''), product)
            expected = quantity.clean(request.POST.get('expected', ''), product)
            last_move = int(request.POST.get('last_movement', ''))
            if not 0 <= last_move <= 2**63 - 1:
                raise ValueError('Invalid stock version')
        except (ValidationError, ValueError):
            error = _('Enter a valid quantity.')
        else:
            if not reason:
                error = _('Choose a reason.')
            else:
                try:
                    after = adjusted_balance('remove', expected, amount)
                    movement = post_adjustment(product, expected=expected, last_movement=last_move,
                                               after=after, reason=reason, actor=request.user)
                except ValidationError as e:
                    error = ' '.join(e.messages)
                except StockChanged:
                    error = _('Stock changed meanwhile. Check the new balance and try again.')
                else:
                    messages.success(request, _('Written off %(qty)s (%(reason)s). Stock %(before)s → %(after)s.') % {
                        'qty': f'{amount:.2f}', 'reason': _(reason),
                        'before': f'{movement.before:.2f}', 'after': f'{movement.after:.2f}'})
                    return redirect('app_product', pk=pk)
        product = get_object_or_404(products, pk=pk)
    movements = StockMovement.objects.filter(product=product).order_by('-pk')[:10]
    return render(request, 'store/mobile/product.html', {
        'tab': 'stock', 'product': product, 'movements': movements, 'error': error,
        'reasons': WRITE_OFF_REASONS, 'soon': timezone.localdate() + timedelta(days=7),
    })


@role_required(*STAFF)
@require_http_methods(['GET', 'POST'])
def product_new(request):
    """New catalog card from a scanned barcode (?barcode=... prefills it).

    Same rules as the desktop catalog form: stock starts at zero and arrives only
    through Receive, the barcode is unique (a second card for it is refused).
    """
    product = Product(quantity=Decimal('0.00'))
    initial = {'barcode': request.GET.get('barcode', '').strip()[:13]}
    form = ProductForm(request.POST if request.method == 'POST' else None, instance=product, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                product = form.save()
        except ValidationError as exc:
            form.add_error(None, '; '.join(exc.messages))
        except IntegrityError:  # another device saved the same barcode a moment earlier
            form.add_error(None, _('The product conflicts with another saved record. Please retry.'))
        else:
            messages.success(request, _('Product %(name)s saved.') % {'name': product.local_name})
            return redirect('app_product', pk=product.pk)
    return render(request, 'store/mobile/product_new.html', {'tab': 'stock', 'form': form})


@role_required(*STAFF)
@require_GET
def find_by_barcode(request):
    product = Product.objects.filter(barcode=request.GET.get('code', '').strip()).first()
    if not product:
        return JsonResponse({'error': _('Product not found')}, status=404)
    return JsonResponse({'id': product.pk, 'name': product.local_name, 'url': reverse('app_product', args=[product.pk])})


# ---------- Manager: receive ----------

@ensure_csrf_cookie
@role_required(*STAFF)
@require_http_methods(['GET', 'POST'])
def receive(request):
    form = {'expiry': (timezone.localdate() + timedelta(days=10)).isoformat()}
    if request.method == 'POST':
        form = {k: request.POST.get(k, '').strip() for k in ('supplier', 'barcode', 'qty', 'price', 'expiry')}
        try:
            supplier = Supplier.objects.get(pk=form['supplier'])
            expiry = date.fromisoformat(form['expiry']) if form['expiry'] else None
            receipt = receive_stock(request.user, supplier, [{
                'barcode': form['barcode'], 'qty': form['qty'],
                'purchase_price': form['price'], 'expiry_date': expiry,
            }])
        except (Supplier.DoesNotExist, ValueError):
            messages.error(request, _('Choose a supplier and a valid date.'))
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        else:
            movement = StockMovement.objects.select_related('product').get(receipt_item__stock_receipt=receipt)
            messages.success(request, _('Received %(qty)s × %(name)s. Stock %(before)s → %(after)s.') % {
                'qty': form['qty'], 'name': movement.product.local_name,
                'before': f'{movement.before:.2f}', 'after': f'{movement.after:.2f}'})
            return redirect('app_receive')
    return render(request, 'store/mobile/receive.html', {
        'tab': 'receive', 'form': form, 'suppliers': Supplier.objects.order_by('name'),
        'products_json': products_payload(),
    })


# ---------- Manager: report and alerts ----------

@role_required(*STAFF)
@require_GET
def report(request):
    summary = daily_sales_summary(_report_day(request))
    labels = dict(Sale.PAYMENT_CHOICES)
    payments = [(_(str(labels.get(code, code))), amount) for code, amount in summary['by_payment'].items()]
    sales = (Sale.objects.filter(created_at__date=summary['day'])
             .select_related('cashier', 'online_order__customer').order_by('-created_at'))
    return render(request, 'store/mobile/report.html', {
        'tab': 'report', 's': summary, 'payments': payments, 'today': timezone.localdate(), 'sales': sales,
    })


@role_required(*STAFF)
@require_GET
def report_period(request):
    ctx = period_context(request)
    ctx['payments'] = [(_(str(m)), a) for m, a in ctx['payments']]
    ctx['tab'] = 'report'
    return render(request, 'store/mobile/report_period.html', ctx)


# ---------- Admin: staff ----------

@role_required('Admin')
@require_GET
def staff(request):
    users = User.objects.exclude(role='Customer').order_by('username')
    query = request.GET.get('q', '').strip()
    if query:
        users = users.filter(Q(username__icontains=query) | Q(first_name__icontains=query)
                             | Q(last_name__icontains=query))
    return render(request, 'store/mobile/staff.html', {'tab': 'staff', 'users': users, 'query': query})


@role_required('Admin')
@require_http_methods(['GET', 'POST'])
def staff_edit(request, pk=None):
    person = get_object_or_404(User.objects.exclude(role='Customer'), pk=pk) if pk is not None else None
    old_role = person.role if person else None
    form_class = StaffForm if person else StaffCreateForm
    form = form_class(request.POST if request.method == 'POST' else None, instance=person)
    if request.method == 'POST' and form.is_valid():
        if person == request.user and form.cleaned_data['role'] != old_role:
            form.add_error('role', _('You cannot change your own role.'))
        else:
            with transaction.atomic():
                saved = form.save()
                apply_role(saved)
            messages.success(request, _('%(name)s saved as %(role)s.') % {'name': saved.username, 'role': _(saved.role)})
            return redirect('app_staff')
    return render(request, 'store/mobile/staff_form.html', {'tab': 'staff', 'form': form, 'person': person})


@role_required('Admin')
@require_POST
def staff_toggle(request, pk):
    person = get_object_or_404(User.objects.exclude(role='Customer'), pk=pk)
    if person == request.user:
        messages.error(request, _('You cannot disable your own account.'))
    else:
        person.is_active = not person.is_active
        person.save(update_fields=['is_active'])
        text = _('%(name)s is now active.') if person.is_active else _('%(name)s is now disabled.')
        messages.success(request, text % {'name': person.username})
    return redirect('app_staff')


# ---------- Profile ----------

@role_required(*ALL_ROLES)
@require_GET
def profile(request):
    return render(request, 'store/mobile/profile.html', {'tab': 'profile'})


# ---------- PWA plumbing ----------

@require_GET
def manifest(request):
    return JsonResponse({
        'name': 'Qoyma ERP', 'short_name': 'Qoyma', 'lang': get_language() or 'en',
        'description': _('Sales, stock and staff for the Bereke grocery store'),
        'start_url': reverse('app_home'), 'scope': reverse('app_home'), 'display': 'standalone',
        'background_color': '#0f1b2d', 'theme_color': '#0f1b2d',
        'icons': [
            {'src': static('store/app/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'},
            {'src': static('store/app/icon-512.png'), 'sizes': '512x512', 'type': 'image/png'},
            {'src': static('store/app/icon-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }, content_type='application/manifest+json')


SERVICE_WORKER = """
// Qoyma app shell. Pages always come from the server (stock must be live);
// static files are cached so the app opens fast, and an offline page is shown without network.
const PREFIX = 'qoyma-app-';
const CACHE = PREFIX + 'v10-' + %s;
const OFFLINE = %s;
const ASSETS = %s;
const SHELL = [OFFLINE, ...ASSETS];
self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(k => k.startsWith(PREFIX) && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  // translations and the language switch always come from the server (never a stale language)
  if (url.pathname.startsWith('/jsi18n/') || url.pathname.startsWith('/i18n/')) return;
  if (url.origin !== self.location.origin) return;
  if (ASSETS.includes(url.pathname)) {
    e.respondWith(caches.open(CACHE).then(c => c.match(req)).then(hit => hit || fetch(req)));
  } else if (req.mode === 'navigate') {
    e.respondWith(fetch(req).catch(() => caches.open(CACHE).then(c => c.match(OFFLINE))));
  }
});
"""


@require_GET
def service_worker(request):
    assets = [static(f) for f in (
        'store/app/mobile.css', 'store/app/camera.js', 'store/app/icon-192.png', 'store/vendor/zxing-browser.min.js')]
    response = HttpResponse(SERVICE_WORKER % (json.dumps(get_language()), json.dumps(reverse('app_offline')), json.dumps(assets)),
                            content_type='application/javascript')
    response['Service-Worker-Allowed'] = reverse('app_home')
    response['Cache-Control'] = 'no-cache'
    return response


@never_cache
@require_GET
def offline(request):
    return render(request, 'store/mobile/offline.html')
