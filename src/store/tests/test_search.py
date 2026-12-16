"""Global search across several data types, and the extended product search."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from store.models import Category, Sale, Supplier, User
from store.services.roles import apply_role
from .factories import make_product


class GlobalSearchTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user('manager', password='pass12345', role='Manager')
        self.admin = User.objects.create_user('boss', password='pass12345', role='Admin', first_name='Aigerim')
        self.cashier = User.objects.create_user('kassa', password='pass12345', role='Cashier')
        for u in (self.manager, self.admin, self.cashier):
            apply_role(u)
        self.supplier = Supplier.objects.create(name='Almaty Dairy', phone='+7 701 000 11 22')
        self.milk = make_product(name='Milk 2.5% 1L', supplier=self.supplier)
        self.tea = make_product(barcode='4870000000180', name='Black Tea', category=Category.objects.create(name='Drinks'))
        self.sale = Sale.objects.create(cashier=self.cashier, payment_method='Card', total_amount=Decimal('550'))

    def search(self, q, user=None):
        self.client.force_login(user or self.manager)
        return self.client.get(reverse('global_search'), {'q': q})

    def test_finds_products_categories_and_suppliers(self):
        res = self.search('dairy')
        r = res.context['results']
        self.assertIn(self.milk, r['products'])          # through category "Dairy" and supplier "Almaty Dairy"
        self.assertEqual([c.name for c in r['categories']], ['Dairy'])
        self.assertEqual([s.name for s in r['suppliers']], ['Almaty Dairy'])

    def test_barcode_phone_sale_number_and_cashier(self):
        self.assertIn(self.tea, self.search('0000180').context['results']['products'])
        self.assertEqual(len(self.search('000 11').context['results']['suppliers']), 1)
        self.assertIn(self.sale, self.search(f'#{self.sale.pk}').context['results']['sales'])
        self.assertIn(self.sale, self.search('kassa').context['results']['sales'])
        self.assertEqual(self.search('#²').status_code, 200)

    def test_staff_only_for_admin(self):
        self.assertNotIn('staff', self.search('aig').context['results'])
        r = self.search('aig', self.admin).context['results']
        self.assertEqual([u.username for u in r['staff']], ['boss'])

    def test_cashier_is_blocked_and_empty_query_has_no_results(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse('global_search'), {'q': 'milk'}).status_code, 403)
        res = self.search('')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['total'], 0)

    def test_product_list_searches_category_and_supplier(self):
        self.client.force_login(self.manager)
        page = self.client.get(reverse('product_list'), {'q': 'Almaty'}).context['page']
        self.assertEqual([p.name for p in page], ['Milk 2.5% 1L'])
        page = self.client.get(reverse('product_list'), {'q': 'drinks'}).context['page']
        self.assertEqual([p.name for p in page], ['Black Tea'])
