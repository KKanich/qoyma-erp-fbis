"""Storefront, order tracking, fulfillment and manager-facing customer records."""
from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from store.models import Category, CustomerProfile, Order, Product, User, name_q
from store.services.orders import REGULARS_DISCOUNT, advance_order, packing_reference, pay_order, place_order, quote_order
from store.services.stock import with_available_stock
from store.stock_models import StockReservation

from .decorators import role_required


CART_SESSION_KEY = 'qoyma_cart'
FULFILLMENT_ROLES = ('Cashier', 'Manager', 'Admin')
CRM_ROLES = ('Manager', 'Admin')
FULFILLMENT_ACTIONS = {
    Order.Status.PAID: (Order.Status.PACKED, 'Ready for pickup'),
    Order.Status.PACKED: (Order.Status.COLLECTED, 'Confirm collection'),
}


class CustomerSignUpForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'first_name', 'last_name')

    def save(self, commit=True):
        customer = super().save(commit=False)
        customer.role = 'Customer'
        if commit:
            customer.save()
        return customer


class CustomerAuthenticationForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.role != 'Customer':
            raise self.get_invalid_login_error()


class CustomerLoginView(LoginView):
    authentication_form = CustomerAuthenticationForm
    template_name = 'store/customer/login.html'

    def get_default_redirect_url(self):
        return reverse('commerce:catalog')


class CartQuantityForm(forms.Form):
    quantity = forms.DecimalField(min_value=Decimal('0.01'), max_digits=10, decimal_places=2)


class CustomerGroupForm(forms.ModelForm):
    class Meta:
        model = CustomerProfile
        fields = ('group',)


def customer_required(view):
    return login_required(role_required('Customer')(view), login_url='commerce:login')


def _cart(request):
    return request.session.get(CART_SESSION_KEY, {})


def _shop_context(request, **context):
    return {'cart_count': len(_cart(request)), **context}


def _cart_content(request):
    cart = _cart(request)
    products = Product.objects.select_related('category').in_bulk(cart)
    rows = []
    items = []
    for key, quantity in cart.items():
        product = products.get(int(key))
        rows.append({'key': key, 'product': product, 'quantity': quantity})
        if product is not None:
            items.append({'barcode': product.barcode, 'qty': quantity})
    return rows, items


def _validation_message(error):
    return ' '.join(error.messages)


@require_http_methods(['GET', 'POST'])
def register(request):
    if request.user.is_authenticated:
        return redirect('commerce:catalog')
    form = CustomerSignUpForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                CustomerProfile.objects.create(user=user)
        except IntegrityError:
            form.add_error('username', _('This username is unavailable.'))
        else:
            login(request, user)
            return redirect('commerce:catalog')
    return render(request, 'store/customer/register.html', _shop_context(request, form=form))


@require_GET
def catalog(request):
    products = with_available_stock(Product.objects.select_related('category')).order_by('name', 'pk')
    query = request.GET.get('q', '').strip()[:100]
    selected_category = request.GET.get('category', '')
    if query:
        products = products.filter(name_q(query) | Q(barcode__icontains=query))
    if selected_category.isascii() and selected_category.isdecimal() and len(selected_category) <= 18:
        products = products.filter(category_id=int(selected_category))
    else:
        selected_category = ''
    return render(request, 'store/customer/catalog.html', _shop_context(
        request,
        page=Paginator(products, 12).get_page(request.GET.get('page')),
        categories=Category.objects.order_by('name'),
        selected_category=selected_category,
        query=query,
    ))


def _check_shopper(request):
    if request.user.is_authenticated and request.user.role != 'Customer':
        raise PermissionDenied


@require_GET
def cart(request):
    _check_shopper(request)
    rows, items = _cart_content(request)
    quote = None
    if len(rows) != len(items):
        quote_error = _('Remove unavailable items to continue.')
    else:
        quote_error = ''
        if items and request.user.is_authenticated:
            try:
                quote = quote_order(request.user, items)
            except ValidationError as error:
                quote_error = _validation_message(error)
    return render(request, 'store/customer/cart.html', _shop_context(
        request, rows=rows, quote=quote, quote_error=quote_error,
    ))


@require_POST
def change_cart(request, pk):
    _check_shopper(request)
    action = request.POST.get('action')
    cart = _cart(request).copy()
    key = str(pk)
    if action == 'remove':
        cart.pop(key, None)
    elif action in ('add', 'set'):
        product = get_object_or_404(with_available_stock(Product.objects.all()), pk=pk)
        form = CartQuantityForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('Enter a quantity greater than zero with up to two decimal places.'))
            return redirect('commerce:cart')
        quantity = form.cleaned_data['quantity']
        try:
            product.validate_quantity(quantity)
        except ValidationError as error:
            messages.error(request, _validation_message(error))
            return redirect('commerce:cart')
        if action == 'add':
            quantity += Decimal(cart.get(key, '0'))
        if quantity > product.available_quantity:
            messages.error(request, _('Available stock for %(name)s: %(amount)s %(unit)s.') % {
                'name': product.local_name, 'amount': product.available_quantity, 'unit': _(product.unit),
            })
            return redirect('commerce:cart')
        cart[key] = format(quantity, 'f')
    else:
        return HttpResponseBadRequest(_('Unknown cart action.'))
    request.session[CART_SESSION_KEY] = cart
    return redirect('commerce:cart')


@customer_required
@require_POST
def checkout(request):
    rows, items = _cart_content(request)
    if not items or len(rows) != len(items):
        messages.error(request, _('Add available products to your cart before placing an order.'))
        return redirect('commerce:cart')
    try:
        order = place_order(request.user, items)
    except ValidationError as error:
        messages.error(request, _validation_message(error))
        return redirect('commerce:cart')
    request.session.pop(CART_SESSION_KEY, None)
    return redirect('commerce:order', pk=order.pk)


@customer_required
@require_GET
def orders(request):
    customer_orders = Order.objects.filter(customer=request.user).order_by('-created_at', '-pk')
    return render(request, 'store/customer/orders.html', _shop_context(
        request, page=Paginator(customer_orders, 20).get_page(request.GET.get('page')),
    ))


def _render_order(request, order, *, staff=False):
    next_action = FULFILLMENT_ACTIONS.get(order.status) if order.is_pickup else None
    picks = []
    pick_reference = None
    today = timezone.localdate()
    if staff and order.is_pickup and order.status == Order.Status.PAID:
        picks = list(StockReservation.objects.filter(
            order_line__order=order, closed_at__isnull=True,
        ).select_related('order_line__product', 'balance__lot', 'balance__location').order_by(
            'balance__location__name', 'balance__lot__expiry_date', 'pk',
        ))
        pick_reference = packing_reference(picks)
        if any(pick.balance.lot.expiry_date is None or pick.balance.lot.expiry_date < today for pick in picks):
            next_action = (Order.Status.PACKED, _('Refresh pick list'))
    return render(request, 'store/customer/order.html', _shop_context(
        request, order=order, staff_order=staff, next_action=next_action,
        stock_picks=picks, pick_reference=pick_reference, today=today,
        statuses=(
            ('Placed', order.created_at), ('Paid', order.paid_at),
            ('Ready for pickup' if order.is_pickup else 'Packed', order.packed_at),
            ('Collected', order.collected_at) if order.is_pickup else ('Delivered', order.delivered_at),
        ), test_payments=getattr(settings, 'QOYMA_DEMO_PAYMENTS', False),
    ))


@customer_required
@require_GET
def order_detail(request, pk):
    order = get_object_or_404(Order.objects.prefetch_related('lines__product'), pk=pk, customer=request.user)
    return _render_order(request, order)


@customer_required
@require_POST
def order_payment(request, pk):
    order = get_object_or_404(Order, pk=pk, customer=request.user, is_pickup=True)
    if not getattr(settings, 'QOYMA_DEMO_PAYMENTS', False):
        return HttpResponseForbidden(_('Test payments are disabled.'))
    result = request.POST.get('result')
    if result not in ('approve', 'decline'):
        return HttpResponseBadRequest(_('Select a test payment result.'))
    try:
        pay_order(request.user, order.pk, approve=result == 'approve')
    except ValidationError as error:
        messages.error(request, _validation_message(error))
    else:
        messages.success(request, _('Test payment approved. Your order is ready for the store to pack.'))
    return redirect('commerce:order', pk=pk)


@role_required(*FULFILLMENT_ROLES)
@require_GET
def fulfillment(request):
    status = request.GET.get('status', 'active')
    queue = Order.objects.filter(is_pickup=True).select_related('customer').order_by('-created_at', '-pk')
    options = [(key, label) for key, label in Order.Status.choices if key != Order.Status.DELIVERED]
    if status not in ('all', *dict(options)):
        status = 'active'
        queue = queue.filter(status__in=FULFILLMENT_ACTIONS)
    elif status != 'all':
        queue = queue.filter(status=status)
    return render(request, 'store/customer/fulfillment.html', _shop_context(
        request, page=Paginator(queue, 20).get_page(request.GET.get('page')), selected_status=status,
        status_options=[('active', _('To pack or hand over')), ('all', _('All pickups')), *options],
    ))


@role_required(*FULFILLMENT_ROLES)
@require_GET
def fulfillment_detail(request, pk):
    order = get_object_or_404(Order.objects.select_related('customer').prefetch_related('lines__product'), pk=pk)
    return _render_order(request, order, staff=True)


@role_required(*FULFILLMENT_ROLES)
@require_POST
def fulfill_order(request, pk):
    get_object_or_404(Order, pk=pk, is_pickup=True)
    try:
        updated_order = advance_order(
            request.user, pk, request.POST.get('status'), expected_pick_reference=request.POST.get('pick_reference', ''),
        )
    except ValidationError as error:
        messages.error(request, _validation_message(error))
    else:
        if getattr(updated_order, 'packing_reallocated', False):
            messages.info(request, _('Some reservations changed. Review the updated pick list, then confirm the order is ready.'))
        else:
            messages.success(request, _('Order status updated.'))
    return redirect('commerce:fulfillment_detail', pk=pk)


@role_required(*CRM_ROLES)
@require_GET
def crm(request):
    search = request.GET.get('q', '').strip()[:100]
    group = request.GET.get('group', '')
    profiles = CustomerProfile.objects.filter(user__role='Customer').select_related('user')
    if search:
        profiles = profiles.filter(
            Q(user__username__icontains=search) | Q(user__first_name__icontains=search)
            | Q(user__last_name__icontains=search),
        )
    if group in CustomerProfile.Group.values:
        profiles = profiles.filter(group=group)
    profiles = profiles.annotate(order_count=Count('user__orders')).order_by('user__username', 'pk')
    return render(request, 'store/customer/crm.html', _shop_context(
        request, page=Paginator(profiles, 20).get_page(request.GET.get('page')),
        groups=CustomerProfile.Group.choices, selected_group=group, query=search,
        regulars_discount=REGULARS_DISCOUNT * 100,
    ))


@role_required(*CRM_ROLES)
@require_http_methods(['GET', 'POST'])
def crm_detail(request, pk):
    profile = get_object_or_404(CustomerProfile.objects.select_related('user'), user_id=pk, user__role='Customer')
    form = CustomerGroupForm(request.POST if request.method == 'POST' else None, instance=profile)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Customer group saved.'))
        return redirect('commerce:crm_detail', pk=pk)
    customer_orders = Order.objects.filter(customer_id=pk).order_by('-created_at', '-pk')
    return render(request, 'store/customer/crm_detail.html', _shop_context(
        request, profile=profile, form=form, page=Paginator(customer_orders, 20).get_page(request.GET.get('page')),
    ))
