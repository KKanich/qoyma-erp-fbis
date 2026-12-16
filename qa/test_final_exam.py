"""Exercise in-store checkout and the manager dashboard against the seeded demo."""
from io import StringIO

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from playwright.sync_api import expect, sync_playwright

from store.management.commands.seed_exam_demo import DEMO_PASSWORD, DEMO_RICE
from store.models import Order, Product, Sale, StockMovement, StockReceipt, Supplier, User


class ExamJourney(StaticLiveServerTestCase):
    def test_register_sale_updates_receipt_inventory_and_dashboard(self):
        call_command('seed_exam_demo', demo_credentials=True, stdout=StringIO())
        rice = Product.objects.get(barcode=DEMO_RICE)
        self.assertGreaterEqual(Supplier.objects.count(), 20)
        self.assertGreaterEqual(StockReceipt.objects.count(), 20)
        self.assertEqual(rice.quantity - rice.min_quantity, 1)
        self.assertGreaterEqual(User.objects.filter(role='Customer').count(), 20)
        initial_orders = Order.objects.count()
        self.assertGreaterEqual(initial_orders, 20)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            manager = browser.new_page()
            self.sign_in(manager, 'manager')
            manager.goto(self.live_server_url + '/report/')
            expect(manager.locator('.cards')).to_contain_text('0.00 ₸')
            cashier = browser.new_page()
            self.sign_in(cashier, 'cashier')
            cashier.locator('#barcode').fill(DEMO_RICE)
            cashier.get_by_role('button', name='Add', exact=True).click()
            expect(cashier.locator('#cart')).to_contain_text('Rice')
            cashier.get_by_role('button', name='Complete sale').click()
            expect(cashier.locator('#receipt-dialog')).to_be_visible()
            manager.reload()
            expect(manager.locator('.cards')).to_contain_text(f'{rice.sale_price:.2f} ₸')
            expect(manager.locator('a[href="/shop/crm/"]')).to_be_visible()
            browser.close()

        rice.refresh_from_db()
        self.assertEqual(rice.quantity, rice.min_quantity)
        sale = Sale.objects.get(cashier__username='cashier')
        self.assertEqual(sale.total_amount, rice.sale_price)
        self.assertEqual(StockMovement.objects.filter(sale_item__sale=sale).count(), 1)
        self.assertEqual(Order.objects.count(), initial_orders)

    def sign_in(self, page, username):
        page.goto(self.live_server_url + '/login/')
        page.get_by_label('Username').fill(username)
        page.get_by_label('Password').fill(DEMO_PASSWORD)
        page.get_by_role('button', name='Log in', exact=True).click()
