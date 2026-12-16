"""Exercise the final exam story across customer, staff and manager browsers."""
from decimal import Decimal
from io import StringIO

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.test import override_settings
from playwright.sync_api import expect, sync_playwright

from store.management.commands.seed_exam_demo import DEMO_CUSTOMER, DEMO_CUSTOMER_DISPLAY_NAME, DEMO_PASSWORD, DEMO_RICE
from store.management.commands.seed_exam_stock_demo import DEMO_RECEIVER, EXAMPLE_LEFTOVER, WATER_BARCODE
from store.models import CustomerProfile, Order, Product, Sale, StockMovement, StockReceipt, Supplier
from store.services.stock import quantity_available
from store.stock_models import StockBalance, StockLot, StockReservation


@override_settings(QOYMA_DEMO_PAYMENTS=True)
class ExamJourney(StaticLiveServerTestCase):
    def test_phone_order_updates_fulfillment_dashboard_stock_and_crm(self):
        call_command('seed_exam_stock_demo', demo_credentials=True, stdout=StringIO())
        call_command('seed_exam_stock_demo', stdout=StringIO())
        water_batches = StockLot.objects.filter(receipt_line__stock_receipt__received_by__username=DEMO_RECEIVER)
        self.assertEqual(water_batches.count(), 1)
        water_lot = water_batches.get()
        water_opening = water_lot.balances.get().on_hand
        water_available = quantity_available(water_lot.product)
        rice = Product.objects.get(barcode=DEMO_RICE)
        self.assertGreaterEqual(CustomerProfile.objects.count(), 20)
        self.assertGreaterEqual(Supplier.objects.count(), 20)
        self.assertGreaterEqual(Order.objects.count(), 20)
        self.assertGreaterEqual(StockReceipt.objects.count(), 20)
        self.assertGreaterEqual(Product.objects.count(), 20)
        self.assertGreaterEqual(StockBalance.objects.count(), 20)
        self.assertEqual(rice.quantity - rice.min_quantity, 1)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            phone = browser.new_context(
                viewport={'width': 390, 'height': 844}, device_scale_factor=2,
                is_mobile=True, has_touch=True,
            ).new_page()
            staff = browser.new_page()
            manager = browser.new_page()

            self.sign_in(phone, '/shop/login/', DEMO_CUSTOMER)
            phone.goto(self.live_server_url + '/shop/?q=Rice+1kg')
            rice_card = phone.get_by_role('article').filter(has_text='Rice 1kg')
            expect(rice_card).to_contain_text(f'{rice.quantity:.0f} pcs available')
            rice_card.get_by_role('button', name='Add to cart').click()
            phone.goto(self.live_server_url + '/shop/cart/')
            expect(phone.get_by_text('Regulars promotion')).to_be_visible()
            phone.get_by_role('button', name='Place order').click()
            expect(phone.locator('.title-row .status')).to_have_text('Placed')
            heading = phone.get_by_role('heading', name='Order #', exact=False)
            order_label = heading.inner_text()
            order_id = int(order_label.split('#')[1])

            self.sign_in(manager, '/login/', 'manager')
            manager.goto(self.live_server_url + '/report/')
            low_stock = manager.locator('section').filter(has=manager.get_by_role('heading', name='Current low stock'))
            expect(low_stock.get_by_role('row').filter(has_text='Rice 1kg')).to_have_count(0)
            expect(manager.locator('.cards')).to_contain_text('0.00 ₸')

            phone.get_by_role('button', name='Simulate decline').click()
            expect(phone.get_by_text('Test payment declined.', exact=False)).to_be_visible()
            expect(phone.locator('.title-row .status')).to_have_text('Placed')
            phone.get_by_role('button', name='Approve test payment').click()
            expect(phone.locator('.title-row .status')).to_have_text('Paid')
            expect(phone.get_by_text('655.50 ₸', exact=True)).to_be_visible()
            manager.reload()
            expect(low_stock.get_by_role('row').filter(has_text='Rice 1kg')).to_be_visible()
            self.assert_rice_stock(manager, (rice.min_quantity + 1, Decimal('1'), rice.min_quantity))

            self.sign_in(staff, '/login/', 'cashier')
            staff.get_by_role('link', name='Pickups', exact=True).click()
            staff.get_by_role('link', name=order_label).click()
            picks = staff.locator('section[aria-labelledby="picks-heading"]')
            expect(picks.get_by_role('heading', name='Reserved stock to pick')).to_be_visible()
            expect(picks).to_contain_text('Batch #')
            expect(picks).to_contain_text('Rice 1kg')
            staff.get_by_role('button', name='Ready for pickup').click()
            expect(staff.get_by_role('button', name='Confirm collection')).to_be_visible()
            self.assert_rice_stock(manager, (rice.min_quantity, Decimal('0'), rice.min_quantity))
            phone.reload()
            expect(phone.locator('.title-row .status')).to_have_text('Ready for pickup')
            expect(phone.get_by_text('Show this order', exact=False)).to_be_visible()
            staff.get_by_role('button', name='Confirm collection').click()
            phone.reload()
            expect(phone.locator('.title-row .status')).to_have_text('Collected')

            manager.goto(self.live_server_url + '/report/')
            expect(manager.locator('.cards')).to_contain_text('655.50 ₸')
            expect(low_stock.get_by_role('row').filter(has_text='Rice 1kg')).to_be_visible()
            expect(manager.get_by_text('Test card', exact=True).first).to_be_visible()
            manager.get_by_role('link', name='Replenishment', exact=True).click()
            reorder = manager.get_by_role('row').filter(has_text='Rice 1kg')
            expect(reorder).to_be_visible()
            self.assertGreater(Decimal(reorder.get_by_role('cell').last.inner_text().split()[0]), 0)
            expect(manager.get_by_role('heading', name='Suppliers and delivery times')).to_be_visible()
            forecast = manager.locator('section[aria-labelledby="batch-expiry"]')
            water_forecast = forecast.get_by_role('row').filter(has_text=f'#{water_lot.pk}')
            expect(water_forecast).to_contain_text('Backroom')
            self.assertGreaterEqual(Decimal(water_forecast.get_by_role('cell').last.inner_text()), EXAMPLE_LEFTOVER)
            water_forecast.get_by_role('link', name='Water 1.5L').click()
            expect(manager).to_have_url(f'{self.live_server_url}/inventory/locations/?q={WATER_BARCODE}&location=backroom')
            water_batch = manager.get_by_role('row').filter(has_text=f'#{water_lot.pk}')
            water_batch.get_by_role('spinbutton').fill('1')
            water_batch.get_by_role('button', name='Move to sales floor').click()
            expect(manager.get_by_role('status')).to_have_text('Moved 1 pcs of Water 1.5L to Sales floor.')
            manager.goto(self.live_server_url + f'/shop/crm/?q={DEMO_CUSTOMER}')
            manager.get_by_role('link', name=DEMO_CUSTOMER_DISPLAY_NAME).click()
            expect(manager.get_by_text(order_label, exact=True)).to_be_visible()
            browser.close()

        rice.refresh_from_db()
        order = Order.objects.get(pk=order_id)
        self.assertEqual(order.status, Order.Status.COLLECTED)
        self.assertEqual(order.total_amount, Decimal('655.50'))
        self.assertEqual(rice.quantity, rice.min_quantity)
        self.assertEqual(Sale.objects.filter(online_order=order).count(), 1)
        self.assertEqual(StockMovement.objects.filter(sale_item__sale=order.sale).count(), 1)
        reservation = StockReservation.objects.get(order_line__order=order)
        self.assertEqual(reservation.quantity, Decimal('1'))
        self.assertEqual(reservation.close_reason, StockReservation.Closure.PACKED)
        self.assertEqual(water_lot.balances.get(location__code='backroom').on_hand, water_opening - 1)
        self.assertEqual(water_lot.balances.get(location__code='sales-floor').on_hand, 1)
        self.assertEqual(quantity_available(water_lot.product), water_available)

    def assert_rice_stock(self, page, expected):
        page.goto(f'{self.live_server_url}/inventory/locations/?q={DEMO_RICE}')
        table = page.locator('section[aria-labelledby="batch-balances"]')
        expect(table.get_by_text('Rice 1kg', exact=False).first).to_be_visible()
        actual = tuple(
            sum(Decimal(value.split()[0]) for value in table.locator(f'tbody td:nth-of-type({column})').all_text_contents())
            for column in (4, 5, 6)
        )
        self.assertEqual(actual, expected)

    def sign_in(self, page, path, username):
        page.goto(self.live_server_url + path)
        page.get_by_label('Username').fill(username)
        page.get_by_label('Password').fill(DEMO_PASSWORD)
        page.get_by_role('button', name='Log in', exact=True).click()
