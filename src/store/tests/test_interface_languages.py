"""Language switches must affect labels, never stock units or historical values."""
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from store.models import CustomerProfile, Order, User, name_q, Product
from store.services.orders import pay_order, place_order
from store.tests.factories import make_product


class InterfaceLanguageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = User.objects.create_user('shopper', role='Customer')
        CustomerProfile.objects.create(user=cls.customer)
        cls.manager = User.objects.create_user('translation-manager', role='Manager')
        cls.admin = User.objects.create_superuser('translation-admin', role='Admin')
        cls.product = make_product(name='Pearl barley 800g')
        cls.order = place_order(cls.customer, [{'barcode': cls.product.barcode, 'qty': '1'}])

    def switch(self, code):
        self.client.post(reverse('set_language'), {'language': code, 'next': '/shop/'})

    def test_switch_preserves_cart_and_order_snapshot(self):
        self.client.force_login(self.customer)
        self.client.post(reverse('commerce:cart_item', args=[self.product.pk]), {'action': 'add', 'quantity': '1'})
        for lang, cart, item, unit, status in (
            ('kk', 'Себетіңіз', 'Арпа жармасы 800 г', 'дана', 'Қабылданды'),
            ('ru', 'Ваша корзина', 'Перловая крупа 800 г', 'шт.', 'Оформлен'),
            ('en', 'Your cart', 'Pearl barley 800g', 'pcs', 'Placed'),
        ):
            self.switch(lang)
            page = self.client.get(reverse('commerce:cart'))
            self.assertContains(page, f'lang="{lang}"')
            self.assertContains(page, cart)
            self.assertContains(page, item)
            order = self.client.get(reverse('commerce:order', args=[self.order.pk]))
            self.assertContains(order, item)
            self.assertContains(order, status)
            self.assertContains(order, f'1 {unit} ×')
        self.assertEqual(self.order.lines.get().product_name, 'Pearl barley 800g')
        self.assertEqual(self.product.unit, 'pcs')
        self.assertTrue(Product.objects.filter(name_q('арпа')).filter(pk=self.product.pk).exists())

    def test_sales_slip_is_never_labeled_as_goods_received(self):
        sale = pay_order(self.customer, self.order.pk, approve=True).sale
        self.client.force_login(self.manager)
        for language in ('ru', 'kk'):
            self.switch(language)
            page = self.client.get(reverse('receipt_page', args=[sale.pk]))
            self.assertContains(page, f'Чек №{sale.pk}', count=2)

    def test_customer_registration_and_staff_views(self):
        self.switch('kk')
        page = self.client.get(reverse('commerce:register'))
        self.assertContains(page, 'Құпиясөз кемінде')
        self.assertNotContains(page, 'Your password')
        self.client.force_login(self.manager)
        for lang, crm, pickup, forecast in (
            ('kk', 'Сатып алушылар', 'Алып кету', 'Болжамды көрсету'),
            ('ru', 'Покупатели', 'Самовывоз', 'Показать прогноз'),
        ):
            self.switch(lang)
            page = self.client.get(reverse('commerce:crm'))
            self.assertContains(page, 'staff-commerce')
            self.assertContains(page, crm)
            self.assertContains(page, pickup)
            self.assertNotContains(page, 'Regulars receive')
            self.assertContains(self.client.get(reverse('forecast_page')), forecast)
            self.assertEqual(self.client.get(reverse('report_xlsx')).status_code, 200)

    def test_admin_translations_and_english_permission_labels(self):
        self.client.force_login(self.admin)
        for lang in ('ru', 'kk', 'en'):
            self.switch(lang)
            self.assertEqual(self.client.get('/admin/auth/group/add/').status_code, 200)
            if lang != 'en':
                self.assertNotContains(self.client.get('/admin/store/product/add/'), 'Sale price:')
                self.assertNotContains(self.client.get('/admin/auth/group/add/'), 'Can add product')
                with translation.override(lang):
                    self.assertNotEqual(str(self.product), 'Pearl barley 800g')
