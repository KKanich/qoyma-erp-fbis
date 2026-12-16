"""Product and category names follow the interface language (EN / RU / KZ)."""
import json
from decimal import Decimal

from django.test import TestCase
from django.utils import translation

from store.catalog_names import fill_names
from store.models import Category, Product, User
from store.services.roles import apply_role
from .factories import make_product


class LocalNameTests(TestCase):
    def setUp(self):
        self.milk = make_product(barcode='4870000000011', name='Milk 2.5% 1L', quantity=Decimal('20'))
        fill_names(Category, Product)
        self.milk.refresh_from_db()
        self.manager = User.objects.create_user('manager', password='pass12345', role='Manager')
        apply_role(self.manager)
        self.client.force_login(self.manager)

    def lang(self, code):
        self.client.post('/i18n/setlang/', {'language': code, 'next': '/app/'})

    def test_local_name_per_language(self):
        for code, name, category in (('en', 'Milk 2.5% 1L', 'Dairy'), ('ru', 'Молоко 2,5% 1 л', 'Молочные продукты'),
                                     ('kk', 'Сүт 2,5% 1 л', 'Сүт өнімдері')):
            with translation.override(code):
                self.assertEqual(self.milk.local_name, name)
                self.assertEqual(self.milk.category.local_name, category)

    def test_falls_back_to_base_name(self):
        other = make_product(barcode='4870000000999', name='New snack')
        with translation.override('kk'):
            self.assertEqual(other.local_name, 'New snack')

    def test_pages_show_translated_names(self):
        self.lang('ru')
        self.assertContains(self.client.get('/products/'), 'Молоко 2,5% 1 л')
        self.assertContains(self.client.get('/app/stock/'), 'Молоко 2,5% 1 л')
        self.lang('kk')
        self.assertContains(self.client.get('/app/stock/'), 'Сүт 2,5% 1 л')

    def test_search_by_russian_name_ignores_case(self):
        for q in ('молоко', 'Молоко', 'сүт', 'milk'):
            res = self.client.get('/search/', {'q': q})
            self.assertIn(self.milk, list(res.context['results']['products']), q)

    def test_receipt_uses_interface_language(self):
        self.lang('kk')
        res = self.client.post('/api/checkout/', json.dumps({'items': [{'barcode': '4870000000011', 'qty': 1}],
                                                            'payment_method': 'Cash'}), content_type='application/json')
        self.assertEqual(res.json()['receipt']['items'][0]['name'], 'Сүт 2,5% 1 л')

    def test_report_top_products_translated(self):
        self.client.post('/api/checkout/', json.dumps({'items': [{'barcode': '4870000000011', 'qty': 2}],
                                                      'payment_method': 'Cash'}), content_type='application/json')
        self.lang('ru')
        self.assertContains(self.client.get('/app/'), 'Молоко 2,5% 1 л')
