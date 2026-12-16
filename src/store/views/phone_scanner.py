"""Authenticated, expiring scan relay for the desktop checkout and receiving forms."""
import json
import re
import uuid
from datetime import timedelta
from functools import wraps
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from store.models import Product, ReceiptScanEvent, ReceiptScanSession, StockReceipt


HEARTBEAT_INTERVAL = timedelta(seconds=10)
HEARTBEAT_TIMEOUT = timedelta(minutes=2)
BARCODE = re.compile(r'[0-9]{13}')
POS_ROLES = ('Cashier', 'Manager', 'Admin')
PURPOSES = ('receipt', 'pos')


def scan_purpose(data):
    purpose = data.get('purpose')
    return purpose if purpose in PURPOSES else 'receipt'


def scanner_access(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return JsonResponse({'error': _('Please log in.')}, status=401)
        if 'session_id' in kwargs:
            purpose = (ReceiptScanSession.objects.filter(pk=kwargs['session_id'], owner=user)
                       .values_list('purpose', flat=True).first()) or 'receipt'
        else:
            purpose = scan_purpose(payload(request)) if request.method == 'POST' else 'receipt'
        if purpose == 'pos':
            allowed = user.is_active and user.role in POS_ROLES
            error = _('No access to the POS.')
        else:
            allowed = (user.is_active and user.is_staff and user.has_perm('store.add_stockreceipt')
                       and user.has_perm('store.add_stockreceiptitem'))
            error = _('You are not allowed to create receipts.')
        if not allowed:
            return JsonResponse({'error': error}, status=403)
        response = view(request, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        response['Referrer-Policy'] = 'no-referrer'
        return response
    return wrapped


def payload(request):
    try:
        data = json.loads(request.body)
        return data if isinstance(data, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def session_for(request, session_id):
    return get_object_or_404(ReceiptScanSession, pk=session_id, owner=request.user)


def inactive(session):
    return (session.closed or session.expires_at <= timezone.now()
            or (session.receipt_id and StockReceipt.objects.filter(pk=session.receipt_id, posted=True).exists()))


def phone_url(request, session):
    base = settings.SCANNER_PUBLIC_BASE_URL or request.build_absolute_uri('/').rstrip('/')
    return base + reverse('scanner_phone', args=[session.pk])


@require_GET
@scanner_access
def lookup_product(request):
    barcode = request.GET.get('barcode', '')
    if not BARCODE.fullmatch(barcode):
        return JsonResponse({'error': _('A 13-digit barcode is required.')}, status=400)
    product = (Product.objects.filter(barcode=barcode)
               .only('id', 'name', 'name_ru', 'name_kk', 'unit').first())
    if product is None:
        return JsonResponse({'error': _('Product not found in the catalog.')}, status=404)
    return JsonResponse({'id': product.id, 'name': product.local_name, 'unit': product.unit})


@require_POST
@scanner_access
def create_session(request):
    data = payload(request)
    purpose = scan_purpose(data)
    receipt = None
    if purpose == 'receipt' and data.get('receipt_id'):
        try:
            receipt = StockReceipt.objects.get(pk=int(data['receipt_id']), posted=False)
        except (ValueError, TypeError, StockReceipt.DoesNotExist):
            return JsonResponse({'error': _('The receipt is already posted or not found.')}, status=400)
        if not request.user.has_perm('store.change_stockreceipt'):
            return JsonResponse({'error': _('You are not allowed to change the receipt.')}, status=403)
    now = timezone.now()
    # Bound retained transient data without touching receipts or products.
    ReceiptScanSession.objects.filter(owner=request.user, expires_at__lt=now-timedelta(days=1)).delete()
    session = ReceiptScanSession.objects.create(owner=request.user, receipt=receipt, purpose=purpose,
        expires_at=now+timedelta(minutes=30), heartbeat_at=now)
    url = phone_url(request, session)
    parts = urlsplit(url)
    return JsonResponse({
        'id': str(session.pk), 'phone_url': url,
        'phone_ready': parts.scheme == 'https' and bool(parts.hostname) and parts.hostname not in (
            'localhost', '127.0.0.1', '::1', '0.0.0.0', '::',
        ),
        'qr_url': reverse('scanner_qr', args=[session.pk]),
        'poll_url': reverse('scanner_poll', args=[session.pk]),
        'ack_url': reverse('scanner_ack', args=[session.pk]),
        'close_url': reverse('scanner_close', args=[session.pk]),
    }, status=201)


@require_GET
@login_required
@scanner_access
def phone_page(request, session_id):
    session = session_for(request, session_id)
    if inactive(session):
        return HttpResponse(_('The session has ended. Connect the phone again.'), status=410)
    if session.phone_opened_at is None:
        ReceiptScanSession.objects.filter(pk=session.pk, phone_opened_at__isnull=True).update(
            phone_opened_at=timezone.now())
    return render(request, 'store/phone_scanner.html', {'scan_session': session})


@require_GET
@scanner_access
def qr_code(request, session_id):
    import qrcode
    import qrcode.image.svg
    session = session_for(request, session_id)
    if inactive(session):
        return HttpResponse(status=410)
    qr = qrcode.make(phone_url(request, session), image_factory=qrcode.image.svg.SvgPathImage)
    return HttpResponse(qr.to_string(), content_type='image/svg+xml')


@require_POST
@scanner_access
def poll(request, session_id):
    session = session_for(request, session_id)
    if inactive(session):
        return JsonResponse({'error': _('The session has ended. Connect the phone again.')}, status=410)
    now = timezone.now()
    if session.heartbeat_at <= now - HEARTBEAT_INTERVAL:
        ReceiptScanSession.objects.filter(pk=session.pk, heartbeat_at__lt=now).update(heartbeat_at=now)
    events = list(session.events.filter(status='pending').order_by('id').values('id', 'barcode')[:50])
    return JsonResponse({'events': events, 'phone_connected': session.phone_opened_at is not None})


@require_POST
@scanner_access
@transaction.atomic
def submit_scan(request, session_id):
    # Acquire the database write lock before reading the session/queue. SQLite
    # cannot wait for that lock when upgrading an open read transaction.
    ReceiptScanSession.objects.filter(pk=session_id, owner=request.user).update(heartbeat_at=F('heartbeat_at'))
    session = session_for(request, session_id)
    if inactive(session):
        return JsonResponse({'error': _('The session has ended.')}, status=410)
    data = payload(request)
    barcode = data.get('barcode')
    try:
        request_id = uuid.UUID(str(data.get('request_id')))
    except ValueError:
        return JsonResponse({'error': _('Invalid scan ID.')}, status=400)
    existing = session.events.filter(request_id=request_id).first()
    if existing:
        if existing.barcode != barcode:
            return JsonResponse({'error': _('This ID is already used for another scan.')}, status=409)
        return event_response(existing)
    if session.heartbeat_at < timezone.now() - HEARTBEAT_TIMEOUT:
        return JsonResponse({'error': _('No connection to the computer. Open the POS or receiving tab and send again.')}, status=409)
    if not isinstance(barcode, str) or not BARCODE.fullmatch(barcode):
        return JsonResponse({'error': _('A 13-digit barcode is required.')}, status=400)
    if not Product.objects.filter(barcode=barcode).exists():
        return JsonResponse({'error': _('Product not found in the catalog.')}, status=404)
    if session.events.filter(status='pending').count() >= 50:
        return JsonResponse({'error': _('The scan queue is full. Check the open tab.')}, status=409)
    event, _created = ReceiptScanEvent.objects.get_or_create(session=session, request_id=request_id,
                                                    defaults={'barcode': barcode})
    return event_response(event)


def event_response(event):
    return JsonResponse({'id': event.pk, 'status': event.status, 'message': event.message,
        'status_url': reverse('scanner_event', args=[event.session_id, event.pk])})


@require_GET
@scanner_access
def event_status(request, session_id, event_id):
    session = session_for(request, session_id)
    if inactive(session):
        return JsonResponse({'error': _('The session has ended.')}, status=410)
    return event_response(get_object_or_404(session.events, pk=event_id))


@require_POST
@scanner_access
def acknowledge(request, session_id):
    session = session_for(request, session_id)
    if inactive(session):
        return JsonResponse({'error': _('The session has ended.')}, status=410)
    data = payload(request)
    if type(data.get('id')) is not int or data.get('status') not in ('applied', 'rejected'):
        return JsonResponse({'error': _('Invalid confirmation.')}, status=400)
    event = get_object_or_404(session.events, pk=data['id'])
    session.events.filter(pk=event.pk, status='pending').update(
        status=data['status'], message=str(data.get('message', ''))[:250])
    return JsonResponse({'ok': True})


@require_POST
@scanner_access
def close_session(request, session_id):
    session = session_for(request, session_id)
    ReceiptScanSession.objects.filter(pk=session.pk).update(closed=True)
    return JsonResponse({'ok': True})
