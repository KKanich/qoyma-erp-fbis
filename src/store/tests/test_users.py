"""Tests for the Admin-only staff accounts page (/users/)."""
from django.test import TestCase
from django.urls import reverse

from store.models import User
from store.services.roles import apply_role


class StaffAccountTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('store-admin', password='pass12345', role='Admin')
        apply_role(self.admin)
        self.client.force_login(self.admin)
        self.data = dict(username='new-manager', first_name='Aisulu', last_name='Nurlan',
                         role='Manager', password1='StrongPass2026', password2='StrongPass2026')

    def test_created_manager_gets_role_permissions_and_admin_access(self):
        self.assertRedirects(self.client.post(reverse('user_create'), self.data), reverse('user_list'))
        manager = User.objects.get(username='new-manager')
        self.assertEqual(manager.role, 'Manager')
        self.assertTrue(manager.is_staff)
        # The phone scanner checks exactly these permissions.
        self.assertTrue(manager.has_perm('store.add_stockreceipt'))
        self.assertTrue(manager.has_perm('store.add_stockreceiptitem'))
        self.assertTrue(manager.has_perm('store.change_stockreceipt'))
        self.assertFalse(manager.has_perm('store.delete_product'))

    def test_role_change_rewrites_permissions(self):
        self.client.post(reverse('user_create'), self.data)
        manager = User.objects.get(username='new-manager')
        self.client.post(reverse('user_edit', args=[manager.pk]),
                         {'username': 'new-manager', 'first_name': '', 'last_name': '', 'role': 'Cashier'})
        manager = User.objects.get(pk=manager.pk)
        self.assertEqual(manager.role, 'Cashier')
        self.assertFalse(manager.is_staff)
        self.assertFalse(manager.has_perm('store.add_stockreceipt'))
        self.assertEqual(manager.user_permissions.count(), 0)

    def test_invalid_data_is_not_saved(self):
        for changes in ({'username': ''}, {'role': 'Boss'}, {'password2': 'mismatch'},
                        {'password1': 'abc', 'password2': 'abc'}, {'username': 'store-admin'}):
            with self.subTest(changes=changes):
                response = self.client.post(reverse('user_create'), {**self.data, **changes})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['form'].errors)
                self.assertEqual(User.objects.count(), 1)

    def test_admin_cannot_change_own_role(self):
        response = self.client.post(reverse('user_edit', args=[self.admin.pk]),
                                    {'username': 'store-admin', 'first_name': '', 'last_name': '', 'role': 'Cashier'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('role', response.context['form'].errors)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, 'Admin')

    def test_admin_cannot_disable_own_account(self):
        response = self.client.post(reverse('user_toggle_active', args=[self.admin.pk]), follow=True)
        self.assertContains(response, 'You cannot disable your own account.')
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_disabled_account_cannot_log_in_and_can_be_enabled_again(self):
        cashier = User.objects.create_user('shop-cashier', password='pass12345', role='Cashier')
        url = reverse('user_toggle_active', args=[cashier.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        cashier.refresh_from_db()
        self.assertFalse(cashier.is_active)
        self.assertFalse(self.client.login(username='shop-cashier', password='pass12345'))
        self.client.force_login(self.admin)
        self.client.post(url)
        cashier.refresh_from_db()
        self.assertTrue(cashier.is_active)

    def test_password_is_reset_and_role_is_kept(self):
        cashier = User.objects.create_user('shop-cashier', password='pass12345', role='Cashier')
        response = self.client.post(reverse('user_password', args=[cashier.pk]),
                                    {'new_password1': 'StrongPass2026', 'new_password2': 'StrongPass2026'})
        self.assertRedirects(response, reverse('user_list'))
        cashier.refresh_from_db()
        self.assertEqual(cashier.role, 'Cashier')
        self.assertTrue(self.client.login(username='shop-cashier', password='StrongPass2026'))

    def test_search_lists_accounts(self):
        User.objects.create_user('shop-cashier', password='pass12345', role='Cashier', first_name='Dana')
        self.assertContains(self.client.get(reverse('user_list'), {'q': 'Dana'}), 'shop-cashier')
        self.assertNotContains(self.client.get(reverse('user_list'), {'q': 'missing'}), 'shop-cashier')

    def test_only_admin_role_reaches_the_pages(self):
        cashier = User.objects.create_user('shop-cashier', password='pass12345', role='Cashier')
        urls = [reverse('user_list'), reverse('user_create'),
                reverse('user_edit', args=[cashier.pk]),
                reverse('user_password', args=[cashier.pk])]
        for role in ('Cashier', 'Manager'):
            other = User.objects.create_user(f'{role}-user', password='pass12345', role=role)
            self.client.force_login(other)
            for url in urls:
                with self.subTest(role=role, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(reverse('user_toggle_active', args=[cashier.pk])).status_code, 403)
        self.client.logout()
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login/', response['Location'])

    def test_staff_link_is_shown_to_admin_only(self):
        self.assertContains(self.client.get(reverse('pos_page')), 'href="/users/"')
        manager = User.objects.create_user('shop-manager', password='pass12345', role='Manager')
        self.client.force_login(manager)
        self.assertNotContains(self.client.get(reverse('pos_page')), 'href="/users/"')
