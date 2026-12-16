"""Camera barcode scanning on the desktop POS for every role, including the cashier."""
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from store.models import User
from store.tests.factories import make_product


class PosCameraTests(TestCase):
    def setUp(self):
        self.product = make_product()

    def open_pos(self, role):
        user = User.objects.create_user(role.lower(), password='test-only', role=role)
        self.client.force_login(user)
        return self.client.get(reverse('pos_page'))

    def test_every_role_gets_the_camera_button(self):
        for role in ('Cashier', 'Manager', 'Admin'):
            page = self.open_pos(role)
            self.assertContains(page, 'id="cam-toggle"', msg_prefix=role)
            self.assertContains(page, 'id="pos-video"', msg_prefix=role)

    def test_camera_scripts_are_loaded_and_exist(self):
        page = self.open_pos('Cashier')
        for path in ('store/vendor/zxing-browser.min.js', 'store/app/camera.js'):
            self.assertContains(page, path)
            self.assertIsNotNone(finders.find(path), path)

    def test_scanned_barcode_is_in_the_page_catalog(self):
        # The camera adds a product only if its barcode is in the catalog sent with the page.
        self.assertContains(self.open_pos('Cashier'), f'"{self.product.barcode}"')

    def test_camera_button_is_translated(self):
        self.open_pos('Cashier')
        self.client.post('/i18n/setlang/', {'language': 'ru', 'next': '/'})
        self.assertContains(self.client.get(reverse('pos_page')), 'Сканировать камерой')
