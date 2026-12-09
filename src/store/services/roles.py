"""Django permissions that a Qoyma role grants.

An administrator sets the role; the permissions and the admin-panel flag follow
from it, so there is one place that says what Manager or Cashier may do.
"""
from django.contrib.auth.models import Permission

MANAGER_PERMS = [
    'add_product', 'change_product', 'view_product',
    'add_category', 'change_category', 'view_category',
    'add_supplier', 'change_supplier', 'view_supplier',
    'add_stockreceipt', 'change_stockreceipt', 'view_stockreceipt',
    'add_stockreceiptitem', 'change_stockreceiptitem', 'view_stockreceiptitem',
    'view_sale', 'view_saleitem',
]
STAFF_ROLES = ('Admin', 'Manager')


def apply_role(user):
    """Reset the user's store permissions and is_staff to what their role grants."""
    permissions = Permission.objects.filter(content_type__app_label='store')
    if user.role == 'Manager':
        permissions = permissions.filter(codename__in=MANAGER_PERMS)
    elif user.role != 'Admin':
        permissions = permissions.none()
    user.user_permissions.set(permissions)
    user.is_staff = user.role in STAFF_ROLES
    user.save(update_fields=['is_staff'])
