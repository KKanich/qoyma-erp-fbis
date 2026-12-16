from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.utils.translation import get_language, gettext
from django.utils.translation import gettext_lazy as _

from .forms import UnitProductForm
from .models import (Category, Product, Sale, SaleItem, StockReceipt,
                     StockReceiptItem, Supplier, User)
from .services.roles import apply_role
from .services.stock import ensure_opening, with_available_stock


def permission_label(permission):
    """Translate standard permission labels without renaming permission records."""
    action, separator, model = permission.codename.partition('_')
    actions = {'add': _('Add'), 'change': _('Change'), 'delete': _('Delete'), 'view': _('View')}
    cls = permission.content_type.model_class()
    if not separator or not cls or action not in actions or model != cls._meta.model_name or get_language() == 'en':
        return str(permission)
    title = gettext(str(cls._meta.verbose_name).capitalize())
    return f'{cls._meta.app_config.verbose_name} · {title} · {actions[action]}'


admin.site.unregister(Group)


@admin.register(Group)
class LocalizedGroupAdmin(GroupAdmin):
    def formfield_for_manytomany(self, db_field, request, **kwargs):
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        if field and db_field.name == 'permissions':
            field.label_from_instance = permission_label
        return field


@admin.register(User)
class QoymaUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        (_('Qoyma role'), {'fields': ('role',)}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        (_('Qoyma role'), {'fields': ('role',)}),
    )
    list_display = ('username', 'role', 'is_staff')
    # Both are derived from the role, see services/roles.py and /users/.
    readonly_fields = ('is_staff', 'user_permissions')

    def get_queryset(self, request):
        return super().get_queryset(request).exclude(role='Customer')

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == 'role':
            kwargs['choices'] = [choice for choice in db_field.choices if choice[0] != 'Customer']
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        apply_role(form.instance)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    class Media:
        js = ('store/js/quantity.js',)

    form = UnitProductForm
    list_display = (
        'product_name', 'barcode', 'category', 'unit', 'sale_price', 'available_stock', 'min_quantity',
    )
    search_fields = ('name', 'barcode')
    list_filter = ('category',)

    @admin.display(description=_('Name'), ordering='name')
    def product_name(self, product):
        return product.local_name

    def get_queryset(self, request):
        return with_available_stock(super().get_queryset(request))

    @admin.display(description=_('Available stock'), ordering='available_quantity')
    def available_stock(self, product):
        return product.available_quantity

    def get_readonly_fields(self, request, obj=None):
        return ('quantity',) if obj else ()

    def save_model(self, request, obj, form, change):
        if change:
            obj.save(update_fields=form.changed_data)
        else:
            super().save_model(request, obj, form, change)
            ensure_opening(obj)


class SaleItemInline(admin.TabularInline):
    model = SaleItem
    extra = 0
    readonly_fields = ('product', 'quantity', 'unit_price', 'discount', 'subtotal')

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Sale)
class SaleAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'sale_actor', 'created_at', 'payment_method', 'total_amount',
    )


    @admin.display(description=_('Cashier or customer'))
    def sale_actor(self, sale):
        return sale.actor_label

    inlines = [SaleItemInline]
    list_select_related = ('cashier', 'online_order__customer')
    readonly_fields = ('cashier', 'created_at', 'payment_method', 'total_amount')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class StockReceiptItemInline(admin.TabularInline):
    model = StockReceiptItem
    extra = 1
    min_num = 1

    def get_formset(self, request, obj=None, **kwargs):
        kwargs['validate_min'] = True
        return super().get_formset(request, obj, **kwargs)

    def has_add_permission(self, request, obj=None):
        return not (obj and obj.posted) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.posted) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not (obj and obj.posted) and super().has_delete_permission(request, obj)


@admin.register(StockReceipt)
class StockReceiptAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'supplier', 'received_by', 'received_at', 'total_amount', 'posted',
    )
    readonly_fields = ('total_amount', 'posted')
    inlines = [StockReceiptItemInline]

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        scanner_enabled = (
            not context.get('is_popup')
            and self.has_add_permission(request)
            and request.user.has_perm('store.add_stockreceiptitem')
            and (add or self.has_change_permission(request, obj))
        )
        context['receipt_scanner_enabled'] = scanner_enabled
        context['receipt_scan_products'] = [
            {'id': product.id, 'barcode': product.barcode, 'name': product.local_name, 'unit': product.unit}
            for product in Product.objects.only('id', 'barcode', 'name', 'name_ru', 'name_kk', 'unit')
        ] if scanner_enabled else []
        return super().render_change_form(request, context, add, change, form_url, obj)

    def save_related(self, request, form, formsets, change):
        # Django wraps the entire admin change form (header + inlines) in atomic().
        super().save_related(request, form, formsets, change)
        form.instance.post(actor=request.user)

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.posted) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        # Receipts are inventory history; deleting them would lose the audit trail.
        return False


admin.site.register(Category)


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ('name', 'phone', 'lead_time_days')
    search_fields = ('name', 'phone', 'email')


admin.site.site_header = _('Qoyma ERP — Bereke Grocery Store')
admin.site.site_title = _('Qoyma administration')
admin.site.index_template = 'store/admin_index.html'
