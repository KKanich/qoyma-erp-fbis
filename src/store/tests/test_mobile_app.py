"""Mobile app (PWA): every role sees its own screens and the same business rules apply."""
import json
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from store.models import Product, Sale, StockMovement, Supplier, User
from store.services.roles import apply_role
from store.tests.factories import make_product


class MobileAppTests(TestCase):
    def setUp(self):
        self.users = {}
        for role in ('Cashier', 'Manager', 'Admin'):
            user = User.objects.create_user(role.lower(), password='test-only', role=role)
            apply_role(user)
            self.users[role] = user
        self.product = make_product()
        self.supplier = Supplier.objects.create(name='Supplier')

    def login(self, role):
        self.client.force_login(self.users[role])

    def test_anonymous_user_is_sent_to_login_and_back(self):
        response = self.client.get(reverse('app_home'))
        self.assertRedirects(response, '/login/?next=/app/', fetch_redirect_response=False)

    def test_each_role_sees_only_its_screens(self):
        allowed = {
            'Cashier': ['app_sell', 'app_sales', 'app_profile'],
            'Manager': ['app_home', 'app_sell', 'app_stock', 'app_receive', 'app_report', 'app_profile'],
            'Admin': ['app_home', 'app_sell', 'app_stock', 'app_receive', 'app_report', 'app_staff', 'app_profile'],
        }
        denied = {
            'Cashier': ['app_stock', 'app_receive', 'app_report', 'app_staff', 'app_staff_new'],
            'Manager': ['app_staff', 'app_staff_new'],
            'Admin': [],
        }
        for role in allowed:
            self.login(role)
            for name in allowed[role]:
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, (role, name))
            for name in denied[role]:
                self.assertEqual(self.client.get(reverse(name)).status_code, 403, (role, name))

    def _sell(self, role='Cashier'):
        self.login(role)
        res = self.client.post('/api/checkout/', json.dumps({'items': [{'barcode': self.product.barcode, 'qty': 1}],
                                                             'payment_method': 'Card'}), content_type='application/json')
        return res.json()['sale_id']

    def test_phone_report_lists_the_days_receipts(self):
        sale_id = self._sell()
        self.login('Manager')
        page = self.client.get(reverse('app_report'))
        self.assertContains(page, f'/sales/{sale_id}/receipt/?from=app')
        self.assertContains(page, f'#{sale_id}')
        receipt = self.client.get(f'/sales/{sale_id}/receipt/?from=app')
        self.assertContains(receipt, reverse('app_report'))  # Back returns to the phone report

    def test_admin_has_report_tab_and_cashier_opens_own_receipt_from_my_sales(self):
        self.login('Admin')
        self.assertContains(self.client.get(reverse('app_sell')), reverse('app_report'))
        sale_id = self._sell()
        page = self.client.get(reverse('app_sales'))
        self.assertContains(page, f'/sales/{sale_id}/receipt/?from=app')
        self.assertContains(self.client.get(f'/sales/{sale_id}/receipt/?from=app'), reverse('app_sales'))

    def test_cashier_home_opens_the_sell_screen(self):
        self.login('Cashier')
        self.assertRedirects(self.client.get(reverse('app_home')), reverse('app_sell'))

    def test_tabs_follow_the_role(self):
        self.login('Cashier')
        page = self.client.get(reverse('app_sell')).content.decode()
        self.assertIn('My sales', page)
        self.assertNotIn('>Stock<', page.replace('</svg>', '>'))
        self.login('Admin')
        page = self.client.get(reverse('app_sell')).content.decode()
        self.assertIn('Staff', page)

    def test_sell_screen_has_catalog_camera_and_checkout_works(self):
        self.login('Cashier')
        page = self.client.get(reverse('app_sell'))
        self.assertContains(page, self.product.barcode)
        self.assertContains(page, 'camera.js')
        response = self.client.post(reverse('pos_checkout'), json.dumps({
            'items': [{'barcode': self.product.barcode, 'qty': 2}], 'payment_method': 'Card'}),
            content_type='application/json')
        self.assertEqual(response.status_code, 200)
        sales = self.client.get(reverse('app_sales'))
        self.assertContains(sales, f'Sale #{Sale.objects.get().pk}')

    def test_manager_receives_stock_in_the_app(self):
        self.login('Manager')
        response = self.client.post(reverse('app_receive'), {
            'supplier': self.supplier.pk, 'barcode': self.product.barcode, 'qty': '5', 'price': '300',
            'expiry': (timezone.localdate() + timedelta(days=20)).isoformat()}, follow=True)
        self.assertContains(response, 'Stock 20.00 → 25.00')
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('25'))

    def test_receiving_expired_goods_is_rejected(self):
        self.login('Manager')
        response = self.client.post(reverse('app_receive'), {
            'supplier': self.supplier.pk, 'barcode': self.product.barcode, 'qty': '5', 'price': '300',
            'expiry': (timezone.localdate() - timedelta(days=1)).isoformat()}, follow=True)
        self.assertContains(response, 'already expired')
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('20'))

    def test_manager_writes_off_damaged_stock_with_audit_row(self):
        self.login('Manager')
        url = reverse('app_product', args=[self.product.pk])
        response = self.client.post(url, {'reason': 'damaged', 'qty': '3', 'expected': '20.00',
                                          'last_movement': '0'}, follow=True)
        self.assertContains(response, 'Stock 20.00 → 17.00')
        movement = StockMovement.objects.get()
        self.assertEqual((movement.reason, movement.actor), ('Damaged stock', self.users['Manager']))

    def test_write_off_more_than_stock_is_rejected(self):
        self.login('Manager')
        url = reverse('app_product', args=[self.product.pk])
        response = self.client.post(url, {'reason': 'damaged', 'qty': '30', 'expected': '20.00', 'last_movement': '0'})
        self.assertContains(response, 'Only 20.00 are on hand')
        self.assertFalse(StockMovement.objects.exists())

    def test_stock_search_filters_and_scan_lookup(self):
        self.login('Manager')
        other = make_product(barcode='4870000000029', name='Kefir 1L', quantity=1, min_quantity=5)
        self.assertContains(self.client.get(reverse('app_stock'), {'q': 'kefir'}), 'Kefir 1L')
        self.assertNotContains(self.client.get(reverse('app_stock'), {'q': 'kefir'}), self.product.name)
        self.assertContains(self.client.get(reverse('app_stock'), {'show': 'low'}), 'Kefir 1L')
        found = self.client.get(reverse('app_find'), {'code': other.barcode}).json()
        self.assertEqual(found['url'], f'/app/stock/{other.pk}/')
        self.assertEqual(self.client.get(reverse('app_find'), {'code': '0000000000000'}).status_code, 404)

    def test_admin_creates_promotes_and_disables_staff(self):
        self.login('Admin')
        self.client.post(reverse('app_staff_new'), {
            'username': 'aigerim', 'first_name': 'Aigerim', 'last_name': 'B', 'role': 'Cashier',
            'password1': 'Strong-Pass-77', 'password2': 'Strong-Pass-77'})
        person = User.objects.get(username='aigerim')
        self.assertEqual(person.role, 'Cashier')
        self.client.post(reverse('app_staff_edit', args=[person.pk]), {
            'username': 'aigerim', 'first_name': 'Aigerim', 'last_name': 'B', 'role': 'Manager'})
        person.refresh_from_db()
        self.assertTrue(person.is_staff)
        self.client.post(reverse('app_staff_toggle', args=[person.pk]))
        person.refresh_from_db()
        self.assertFalse(person.is_active)

    def test_admin_cannot_demote_or_disable_themselves(self):
        self.login('Admin')
        admin = self.users['Admin']
        self.client.post(reverse('app_staff_edit', args=[admin.pk]), {
            'username': 'admin', 'first_name': '', 'last_name': '', 'role': 'Cashier'})
        self.client.post(reverse('app_staff_toggle', args=[admin.pk]))
        admin.refresh_from_db()
        self.assertEqual((admin.role, admin.is_active), ('Admin', True))

    def test_report_shows_today_and_other_days(self):
        self.login('Manager')
        self.assertContains(self.client.get(reverse('app_report')), 'Top 5 products')
        self.assertEqual(self.client.get(reverse('app_report'), {'day': 'bad'}).status_code, 200)

    def test_pwa_manifest_service_worker_and_offline_page(self):
        manifest = self.client.get(reverse('app_manifest'))
        self.assertEqual(manifest['Content-Type'], 'application/manifest+json')
        data = manifest.json()
        self.assertEqual((data['start_url'], data['display']), ('/app/', 'standalone'))
        sw = self.client.get(reverse('app_sw'))
        self.assertEqual(sw['Service-Worker-Allowed'], '/app/')
        self.assertIn(b'/app/offline/', sw.content)
        self.assertContains(self.client.get(reverse('app_offline')), 'No connection')


class ScanNewProductTests(TestCase):
    """A manager scans an unknown barcode with the camera and creates the product card."""

    def setUp(self):
        self.manager = User.objects.create_user('manager', password='test-only', role='Manager')
        apply_role(self.manager)
        self.cashier = User.objects.create_user('cashier', password='test-only', role='Cashier')
        apply_role(self.cashier)
        self.milk = make_product()  # 4870000000011
        self.client.force_login(self.manager)

    def form_data(self, barcode='4870000000029', **extra):
        data = {'barcode': barcode, 'name': 'Kefir 1L', 'name_ru': '', 'name_kk': '',
                'category': self.milk.category_id, 'supplier': '', 'sale_price': '450.00',
                'min_quantity': '5.00',
                'expiry_date': (timezone.localdate() + timedelta(days=30)).isoformat()}
        data.update(extra)
        return data

    def test_scanned_barcode_prefills_the_new_product_form(self):
        page = self.client.get(reverse('app_product_new'), {'barcode': '4870000000029'})
        self.assertContains(page, 'value="4870000000029"')
        self.assertContains(page, 'id="scan"')
        self.assertContains(page, 'store/app/camera.js')

    def test_manager_creates_product_with_zero_stock(self):
        response = self.client.post(reverse('app_product_new'), self.form_data())
        product = Product.objects.get(barcode='4870000000029')
        self.assertRedirects(response, reverse('app_product', args=[product.pk]))
        self.assertEqual(product.quantity, Decimal('0.00'))  # stock arrives only through Receive
        self.assertFalse(StockMovement.objects.filter(product=product).exists())

    def test_existing_barcode_is_refused_and_nothing_is_created(self):
        response = self.client.post(reverse('app_product_new'), self.form_data(barcode=self.milk.barcode))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Product.objects.filter(barcode=self.milk.barcode).count(), 1)
        self.assertContains(response, 'errorlist')

    def test_invalid_barcode_is_refused(self):
        response = self.client.post(reverse('app_product_new'), self.form_data(barcode='12345'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Product.objects.filter(name='Kefir 1L').exists())

    def test_cashier_cannot_create_products(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse('app_product_new')).status_code, 403)
        self.assertEqual(self.client.post(reverse('app_product_new'), self.form_data()).status_code, 403)
        self.assertFalse(Product.objects.filter(barcode='4870000000029').exists())

    def test_stock_screen_offers_new_product(self):
        self.assertContains(self.client.get(reverse('app_stock')), reverse('app_product_new'))

    def test_lookup_tells_known_from_unknown_barcodes(self):
        known = self.client.get(reverse('app_find'), {'code': self.milk.barcode})
        self.assertEqual(known.json()['id'], self.milk.pk)
        self.assertEqual(self.client.get(reverse('app_find'), {'code': '4870000000029'}).status_code, 404)

    def test_desktop_new_product_form_has_camera_but_edit_form_does_not(self):
        self.assertContains(self.client.get(reverse('product_create'), {'barcode': '4870000000029'}),
                            'id="scan"')
        self.assertNotContains(self.client.get(reverse('product_edit', args=[self.milk.pk])), 'id="scan"')
