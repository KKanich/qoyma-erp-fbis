"""Admin-facing staff accounts: who works here and with which role."""
from django.contrib import messages
from django.contrib.auth.forms import SetPasswordForm
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.utils.translation import gettext as _

from store.forms import StaffCreateForm, StaffForm
from store.models import User
from store.services.roles import apply_role
from .decorators import role_required


@role_required('Admin')
@require_GET
def user_list(request):
    users = User.objects.exclude(role='Customer').order_by('username')
    query = request.GET.get('q', '').strip()
    if query:
        users = users.filter(Q(username__icontains=query) | Q(first_name__icontains=query)
                             | Q(last_name__icontains=query))
    return render(request, 'store/users.html', {
        'page': Paginator(users, 25).get_page(request.GET.get('page')),
        'query': query,
    })


@role_required('Admin')
@require_http_methods(['GET', 'POST'])
def user_edit(request, pk=None):
    staff_user = get_object_or_404(User.objects.exclude(role='Customer'), pk=pk) if pk is not None else None
    old_role = staff_user.role if staff_user else None
    form_class = StaffForm if staff_user else StaffCreateForm
    form = form_class(request.POST if request.method == 'POST' else None, instance=staff_user)
    if request.method == 'POST' and form.is_valid():
        # An admin who demotes themselves would lose this page with nobody to undo it.
        if staff_user == request.user and form.cleaned_data['role'] != old_role:
            form.add_error('role', _('You cannot change your own role. Ask another administrator.'))
        else:
            saved = form.save()
            apply_role(saved)
            messages.success(request, _('Account %(username)s saved as %(role)s.') % {
                'username': saved.username, 'role': _(saved.role)})
            return redirect('user_list')
    return render(request, 'store/user_form.html', {'form': form, 'staff_user': staff_user})


@role_required('Admin')
@require_http_methods(['GET', 'POST'])
def user_password(request, pk):
    staff_user = get_object_or_404(User.objects.exclude(role='Customer'), pk=pk)
    form = SetPasswordForm(staff_user, request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('New password set for %(username)s.') % {'username': staff_user.username})
        return redirect('user_list')
    return render(request, 'store/user_password.html', {'form': form, 'staff_user': staff_user})


@role_required('Admin')
@require_POST
def user_toggle_active(request, pk):
    staff_user = get_object_or_404(User.objects.exclude(role='Customer'), pk=pk)
    if staff_user == request.user:
        messages.error(request, _('You cannot disable your own account.'))
    else:
        staff_user.is_active = not staff_user.is_active
        staff_user.save(update_fields=['is_active'])
        if staff_user.is_active:
            text = _('Account %(username)s is now active.')
        else:
            text = _('Account %(username)s is now disabled.')
        messages.success(request, text % {'username': staff_user.username})
    return redirect('user_list')
