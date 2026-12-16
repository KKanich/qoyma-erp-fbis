from decimal import Decimal

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from store.models import CustomerProfile, Order, Sale, StockMovement, User
from store.tests.factories import make_product


@override_settings(QOYMA_DEMO_PAYMENTS=True)
class CommerceTests(TestCase):
    password = 'local-only-order-example-54'

    @classmethod
    def setUpTestData(cls):
        cls.product = make_product(quantity=Decimal('6'), min_quantity=Decimal('5'))
        cls.customer = User.objects.create_user('shopper', password=cls.password, role='Customer')
        CustomerProfile.objects.create(user=cls.customer)
        cls.other = User.objects.create_user('other-shopper', role='Customer')
        CustomerProfile.objects.create(user=cls.other)
        cls.cashier = User.objects.create_user('till', password=cls.password, role='Cashier')
        cls.manager = User.objects.create_user('supervisor', role='Manager')

    def add_product(self, quantity='2'):
        response = self.client.post(
            reverse('commerce:cart_item', args=[self.product.pk]),
            {'quantity': quantity, 'action': 'add'},
        )
        self.assertRedirects(response, reverse('commerce:cart'))

    def place_order(self):
        self.client.force_login(self.customer)
        self.add_product()
        response = self.client.post(reverse('commerce:checkout'))
        order = Order.objects.get()
        self.assertRedirects(response, reverse('commerce:order', args=[order.pk]))
        return order

    def test_customer_order_reaches_fulfillment_without_double_decrement(self):
        order = self.place_order()
        payment = reverse('commerce:payment', args=[order.pk])
        tracking = reverse('commerce:order', args=[order.pk])
        self.assertContains(self.client.get(tracking), 'Approve test payment')
        self.client.post(payment, {'result': 'decline'})
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PLACED)
        self.assertEqual(self.product.quantity, Decimal('6'))
        self.assertFalse(Sale.objects.exists())

        for _ in range(2):
            self.assertRedirects(self.client.post(payment, {'result': 'approve'}), tracking)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((order.status, self.product.quantity), (Order.Status.PAID, Decimal('4')))
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(StockMovement.objects.count(), 1)

        self.client.force_login(self.cashier)
        self.assertContains(self.client.get(reverse('commerce:fulfillment')), f'Order #{order.pk}')
        detail = reverse('commerce:fulfillment_detail', args=[order.pk])
        advance = reverse('commerce:fulfill', args=[order.pk])
        pick_page = self.client.get(detail)
        self.assertContains(pick_page, 'Ready for pickup')
        self.assertRedirects(self.client.post(advance, {
            'status': Order.Status.PACKED, 'pick_reference': pick_page.context['pick_reference'],
        }), detail)
        self.assertContains(self.client.get(detail), 'Confirm collection')
        self.assertRedirects(self.client.post(advance, {'status': Order.Status.COLLECTED}), detail)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((order.status, self.product.quantity), (Order.Status.COLLECTED, Decimal('4')))

        self.client.force_login(self.customer)
        self.assertContains(self.client.get(tracking), 'Collected')
        self.assertContains(self.client.get(reverse('commerce:orders')), f'Order #{order.pk}')

    def test_other_customer_cannot_read_pay_or_fulfill_order(self):
        order = self.place_order()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('commerce:order', args=[order.pk])).status_code, 404)
        self.assertEqual(self.client.post(
            reverse('commerce:payment', args=[order.pk]), {'result': 'approve'},
        ).status_code, 404)
        self.assertEqual(self.client.post(
            reverse('commerce:fulfill', args=[order.pk]), {'status': Order.Status.PACKED},
        ).status_code, 403)
        self.assertEqual(self.client.get(reverse('commerce:crm')).status_code, 403)
        self.assertEqual(self.client.get(reverse('commerce:fulfillment')).status_code, 403)
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse('commerce:crm')).status_code, 403)

    @override_settings(QOYMA_DEMO_PAYMENTS=False)
    def test_disabled_checkout_rejects_direct_payment_requests(self):
        order = self.place_order()
        self.assertNotContains(self.client.get(reverse('commerce:order', args=[order.pk])), 'Approve test payment')
        self.assertEqual(self.client.post(
            reverse('commerce:payment', args=[order.pk]), {'result': 'approve'},
        ).status_code, 403)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PLACED)
        self.assertFalse(Sale.objects.exists())

    def test_manager_groups_customers_and_sees_order_history(self):
        self.client.force_login(self.manager)
        detail = reverse('commerce:crm_detail', args=[self.customer.pk])
        self.assertRedirects(self.client.post(detail, {'group': CustomerProfile.Group.REGULARS}), detail)
        order = self.place_order()
        self.assertEqual(order.subtotal, Decimal('1100.00'))
        self.assertEqual(order.discount, Decimal('55.00'))
        self.assertEqual(order.total_amount, Decimal('1045.00'))
        self.client.force_login(self.manager)
        self.assertContains(
            self.client.get(reverse('commerce:crm'), {'group': CustomerProfile.Group.REGULARS}), 'shopper',
        )
        self.assertContains(self.client.get(detail), f'Order #{order.pk}')

    def test_guest_can_search_add_and_register_as_customer(self):
        self.product.__class__.objects.filter(pk=self.product.pk).update(unit='kg')
        self.assertContains(
            self.client.get(reverse('commerce:catalog'), {'q': 'Milk'}), self.product.local_name,
        )
        self.add_product('1.25')
        form = {
            'username': 'new-customer',
            'password1': self.password,
            'password2': self.password,
        }
        self.assertRedirects(self.client.post(reverse('commerce:register'), form), reverse('commerce:catalog'))
        customer = User.objects.get(username='new-customer')
        self.assertEqual(customer.role, 'Customer')
        self.assertEqual(customer.customer_profile.group, CustomerProfile.Group.STANDARD)
        self.assertFalse(customer.is_staff)
        cart = self.client.get(reverse('commerce:cart'))
        self.assertContains(cart, self.product.local_name)
        self.assertContains(cart, '1.25')

    def test_customer_login_is_role_scoped_and_respects_internal_next_path(self):
        login_url = reverse('commerce:login')
        orders_url = reverse('commerce:orders')
        self.assertRedirects(self.client.get(orders_url), f'{login_url}?next={orders_url}')
        refused = self.client.post(login_url, {'username': self.cashier.username, 'password': self.password})
        self.assertContains(refused, 'Please enter a correct username and password')
        credentials = {'username': self.customer.username, 'password': self.password}
        self.assertRedirects(self.client.post(login_url, {**credentials, 'next': orders_url}), orders_url)
        guest = Client()
        self.assertRedirects(
            guest.post(login_url + '?next=https://example.test', credentials), reverse('commerce:catalog'),
        )


class StaffAccessTests(TestCase):
    def test_legacy_customer_cannot_use_staff_login(self):
        customer = User.objects.create_user('former-buyer', role='Customer', password='old-password')
        response = self.client.post('/login/', {'username': customer.username, 'password': 'old-password'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.client.force_login(customer)
        for path in ('/', '/help/', '/receive/', '/report/'):
            self.assertEqual(self.client.get(path).status_code, 403)

    def test_staff_admin_excludes_legacy_accounts_and_role(self):
        admin = User.objects.create_superuser('owner', password='test-password', role='Admin')
        self.client.force_login(admin)
        User.objects.create_user('former-buyer', role='Customer')
        self.assertNotContains(self.client.get('/admin/store/user/'), 'former-buyer')
        add = self.client.get('/admin/store/user/add/')
        self.assertContains(add, 'value="Cashier"')
        self.assertNotContains(add, 'value="Customer"')
