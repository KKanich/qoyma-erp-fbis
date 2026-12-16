"""Real Chromium journeys against Django's isolated live test server."""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright

from store.models import ReceiptScanEvent, Sale, SaleItem, StockMovement, StockReceipt, Supplier, User
from store.services.roles import apply_role
from store.tests.factories import make_product


class BrowserJourneys(StaticLiveServerTestCase):
    def setUp(self):
        self.password = 'qa-only-local-fixture-password'
        self.manager = User.objects.create_user('browser-manager', password=self.password, role='Manager')
        apply_role(self.manager)
        User.objects.create_user('browser-cashier', password=self.password, role='Cashier')
        self.supplier = Supplier.objects.create(name='Browser supplier')
        self.product = make_product(unit='L')
        # Fixtures are created before starting Playwright's sync event loop.
        self.playwright = sync_playwright().start()
        self.addCleanup(self.playwright.stop)
        self.browser = self.playwright.chromium.launch(
            headless=os.environ.get('QA_HEADED') != '1',
            channel=os.environ.get('QA_BROWSER_CHANNEL') or None,
        )
        self.addCleanup(self.browser.close)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)

    def login(self, username):
        self.page.goto(self.live_server_url + '/login/')
        self.submit_login(self.page, username)
        expect(self.page).to_have_title('Qoyma — POS')

    def submit_login(self, page, username):
        page.get_by_label('Username').fill(username)
        page.get_by_label('Password').fill(self.password)
        page.get_by_role('button', name='Log in', exact=True).click()

    def add_item(self, quantity):
        self.page.locator('#barcode').fill(self.product.barcode)
        self.page.locator('#qty').fill(str(quantity))
        self.page.get_by_role('button', name='Add', exact=True).click()

    def stop_browser_for_db_assertions(self):
        # Django forbids sync ORM calls inside Playwright's running event loop.
        # Run and consume the registered cleanups before inspecting persisted data.
        self.doCleanups()

    def test_piece_and_measured_quantities(self):
        self.login('browser-manager')
        self.page.goto(self.live_server_url + reverse('product_create'))
        expect(self.page.locator('#id_unit')).to_have_value('pcs')
        expect(self.page.locator('#id_min_quantity')).to_have_attribute('step', '1')
        self.page.locator('#id_barcode').fill('4870000000265')
        self.page.locator('#id_name').fill('Chocolate bar')
        self.page.locator('#id_category').select_option(str(self.product.category_id))
        self.page.locator('#id_sale_price').fill('550.75')
        self.page.locator('#id_expiry_date').fill(self.product.expiry_date.isoformat())
        self.page.get_by_role('button', name='Save product').click()
        expect(self.page.locator('body')).to_contain_text('Chocolate bar')
        self.page.get_by_role('button', name='Log out', exact=True).click()
        self.login('browser-cashier')
        barcode = self.page.locator('#barcode')
        amount = self.page.locator('#qty')
        barcode.fill('4870000000265')
        expect(amount).to_have_attribute('step', '1')
        amount.fill('0.07')
        self.page.get_by_role('button', name='Add', exact=True).click()
        expect(self.page.locator('#cart')).not_to_contain_text('Chocolate bar')
        self.add_item('1.25')
        expect(self.page.locator('#cart')).to_contain_text('1.25 L')
        self.page.goto(self.live_server_url + '/app/sell/')
        self.page.locator('#find').fill(self.product.barcode)
        self.page.locator('#cart input').fill('0.35')
        expect(self.page.locator('#total')).to_have_text('192.5')
        self.page.locator('#checkout').click()
        expect(self.page.locator('.receipt')).to_contain_text('0.35 L')
        self.stop_browser_for_db_assertions()
        self.assertEqual(SaleItem.objects.get().quantity, Decimal('0.35'))

    def test_keyboard_scanner_adds_and_increments_receipt_line(self):
        self.login('browser-manager')
        self.page.get_by_role('link', name='Receive stock', exact=True).click()
        self.page.get_by_role('link', name='Open receipt scanner', exact=True).click()
        barcode = self.page.locator('#receipt-barcode')
        product = self.page.locator('#id_items-0-product')
        quantity = self.page.locator('#id_items-0-quantity')
        barcode.press_sequentially(self.product.barcode)
        barcode.press('Enter')
        expect(product).to_have_value(str(self.product.pk))
        expect(quantity).to_have_value('1')
        expect(barcode).to_have_value('')
        expect(barcode).to_be_focused()

        barcode.press_sequentially(self.product.barcode)
        barcode.press('Enter')
        expect(quantity).to_have_value('2')

        # Keep the receipt open while a product is added to the catalog in another tab.
        partial_price = self.page.locator('#id_items-1-purchase_price')
        partial_price.fill('300')
        new_barcode = '4870000000029'
        catalog = self.context.new_page()
        catalog.goto(self.live_server_url + reverse('admin:store_product_add'))
        catalog.locator('#id_name').fill('New scanner product')
        catalog.locator('#id_barcode').fill(new_barcode)
        catalog.locator('#id_category').select_option(str(self.product.category_id))
        catalog.locator('#id_sale_price').fill('500')
        catalog.locator('#id_quantity').fill('0')
        catalog.locator('#id_expiry_date').fill((timezone.localdate() + timedelta(days=10)).isoformat())
        catalog.get_by_role('button', name='Save', exact=True).click()
        expect(catalog.locator('.messagelist .success')).to_contain_text('was added successfully')
        catalog.close()

        barcode.press_sequentially(new_barcode)
        barcode.press('Enter')
        expect(self.page.locator('#id_items-1-product')).to_have_value('')
        expect(partial_price).to_have_value('300')
        expect(self.page.locator('#id_items-2-product option:checked')).to_contain_text('New scanner product')
        expect(self.page.locator('#id_items-2-quantity')).to_have_value('1')

        partial_price.fill('')
        self.page.locator('#id_supplier').select_option(str(self.supplier.pk))
        self.page.locator('#id_received_by').select_option(str(self.manager.pk))
        self.page.locator('#id_items-0-purchase_price').fill('400')
        self.page.locator('#id_items-2-purchase_price').fill('300')
        self.page.get_by_role('button', name='Save', exact=True).click()
        expect(self.page.locator('.messagelist .success')).to_contain_text('was added successfully')

        self.stop_browser_for_db_assertions()
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('22.00'))
        receipt = StockReceipt.objects.get(posted=True)
        self.assertEqual(receipt.items.get(product=self.product).quantity, Decimal('2.00'))
        self.assertEqual(receipt.items.get(product__barcode=new_barcode).quantity, Decimal('1.00'))

    @override_settings(SCANNER_PUBLIC_BASE_URL='')
    def test_phone_manual_scan_retries_ack_without_interrupting_receipt_entry(self):
        self.login('browser-manager')
        self.page.goto(self.live_server_url + reverse('admin:store_stockreceipt_add'))
        self.page.locator('#phone-connect').click()
        link = self.page.locator('#phone-link')
        expect(link).to_be_visible()

        # A separate browser context signs in via the pairing URL as a real phone would.
        phone_context = self.browser.new_context(is_mobile=True, has_touch=True)
        self.addCleanup(phone_context.close)
        phone = phone_context.new_page()
        phone.add_init_script('''
          Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
              value: () => Promise.reject(new DOMException('Permission denied', 'NotAllowedError')),
          });
        ''')
        phone.goto(link.get_attribute('href'))
        self.submit_login(phone, 'browser-manager')
        phone.locator('#camera-start').click()
        expect(phone.locator('#scan-stats')).to_contain_text('Camera access was denied.')
        expect(phone.locator('#camera-start')).to_be_enabled()
        phone.get_by_text('Enter barcode manually', exact=True).click()

        ack_attempts = []

        def lose_first_acknowledgement(route):
            ack_attempts.append(route.request.post_data_json['id'])
            if len(ack_attempts) == 1:
                route.abort('failed')
            else:
                route.continue_()

        self.page.route('**/scanner/*/ack/', lose_first_acknowledgement)
        receipt_barcode = self.page.locator('#receipt-barcode')
        receipt_barcode.fill('487')
        price = self.page.locator('#id_items-0-purchase_price')
        price.fill('400')
        manual = phone.locator('#manual-code')
        manual.fill(self.product.barcode)
        manual.press('Enter')

        expect(phone.locator('#scan-message')).to_contain_text('Added to receipt.', timeout=10000)
        expect(manual).to_have_value('')
        expect(self.page.locator('#id_items-0-product')).to_have_value('')
        expect(self.page.locator('#id_items-1-product')).to_have_value(str(self.product.pk))
        expect(self.page.locator('#id_items-1-quantity')).to_have_value('1')
        expect(receipt_barcode).to_have_value('487')
        expect(price).to_have_value('400')
        expect(price).to_be_focused()
        self.assertEqual(len(ack_attempts), 2)
        self.assertEqual(ack_attempts[0], ack_attempts[1])
        self.page.locator('#phone-disconnect').click()
        expect(link).to_be_hidden()

        self.stop_browser_for_db_assertions()
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('20.00'))
        self.assertFalse(StockReceipt.objects.exists())
        self.assertEqual(ReceiptScanEvent.objects.get().status, 'applied')

    def test_manager_posts_a_physical_count_and_downloads_ledger(self):
        self.login('browser-manager')
        self.page.get_by_role('link', name='Products', exact=True).click()
        self.page.get_by_role('link', name='Adjust stock').click()
        self.page.get_by_label('Counted stock').fill('19')
        self.page.get_by_label('Reason for the difference').fill('One damaged carton removed')
        self.page.get_by_role('button', name='Post adjustment').click()
        row = self.page.get_by_role('row').filter(has_text='One damaged carton removed')
        expect(row).to_contain_text('browser-manager')
        expect(row.get_by_role('cell').nth(4)).to_have_text('20.00')
        expect(row.get_by_role('cell').nth(6)).to_have_text('19.00')
        with self.page.expect_download() as download:
            self.page.get_by_role('link', name='Download Excel').click()
        self.assertTrue(download.value.suggested_filename.endswith('.xlsx'))

    def test_manager_writes_off_damage_by_quantity(self):
        self.login('browser-manager')
        self.page.get_by_role('link', name='Products', exact=True).click()
        self.page.get_by_role('link', name='Adjust stock').click()
        self.page.get_by_role('link', name='Damaged stock').click()
        amount = self.page.get_by_label('Quantity to remove')
        amount.fill('21')
        expect(self.page.locator('#adjustment-preview')).to_contain_text('exceeds the stock on hand')
        amount.fill('2.25')
        expect(self.page.locator('#adjustment-preview')).to_have_text('Change -2.25 · Stock after posting 17.75')
        expect(self.page.get_by_label('Reason for the difference')).to_have_value('Damaged stock')
        self.page.get_by_role('button', name='Post adjustment').click()
        row = self.page.get_by_role('row').filter(has_text='Damaged stock')
        expect(row.get_by_role('cell').nth(5)).to_have_text('-2.25')
        expect(row.get_by_role('cell').nth(6)).to_have_text('17.75')

    def test_e01_manager_receives_then_cashier_sells_and_logs_out(self):
        self.login('browser-manager')
        self.page.get_by_role('link', name='Receive stock', exact=True).click()
        self.page.get_by_label('Supplier', exact=True).select_option(str(self.supplier.pk))
        self.page.get_by_label('Product barcode (13 digits)').fill(self.product.barcode)
        self.page.get_by_label('Quantity received').fill('5')
        self.page.get_by_label('Purchase price per unit (₸)').fill('400')
        self.page.get_by_label('Expiry date of this batch').fill((timezone.localdate() + timedelta(days=10)).isoformat())
        self.page.get_by_role('button', name='Receive goods').click()
        expect(self.page.locator('.notice.ok')).to_contain_text('25.00')
        self.page.get_by_role('button', name='Log out', exact=True).click()
        self.login('browser-cashier')
        self.add_item(2)
        expect(self.page.locator('#total')).to_have_text('1100.00')
        self.page.locator('#payment').select_option('Card')
        self.page.get_by_role('button', name='Complete sale').click()
        expect(self.page.locator('#msg')).to_contain_text('completed')
        receipt = self.page.frame_locator('#receipt-dialog iframe')
        expect(receipt.locator('.paper table')).to_contain_text('Milk 2.5% 1L')
        expect(receipt.get_by_text('Card', exact=True)).to_be_visible()
        self.page.get_by_role('button', name='New sale').click()
        stock_row = self.page.locator('tr').filter(has_text=self.product.barcode)
        expect(stock_row).to_contain_text('18.00')  # The other five units are still in the backroom.
        self.page.get_by_role('button', name='Log out', exact=True).click()
        self.page.goto(self.live_server_url + '/')
        expect(self.page).to_have_title('Qoyma — Login')
        self.stop_browser_for_db_assertions()
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('23'))
        self.assertEqual(StockReceipt.objects.get().total_amount, Decimal('2000'))
        self.assertEqual(Sale.objects.get().payment_method, 'Card')
        self.assertEqual(SaleItem.objects.get().subtotal, Decimal('1100'))

    def test_manager_restocks_after_sale_and_cashier_can_sell_transferred_stock(self):
        self.login('browser-manager')
        self.page.get_by_role('link', name='Receive stock', exact=True).click()
        self.page.get_by_label('Supplier', exact=True).select_option(str(self.supplier.pk))
        self.page.get_by_label('Product barcode (13 digits)').fill(self.product.barcode)
        self.page.get_by_label('Quantity received').fill('10')
        self.page.get_by_label('Purchase price per unit (₸)').fill('400')
        self.page.get_by_label('Expiry date of this batch').fill((timezone.localdate() + timedelta(days=2)).isoformat())
        self.page.get_by_role('button', name='Receive goods').click()
        expect(self.page.locator('.notice.ok')).to_contain_text('30.00')

        cashier = self.browser.new_page()
        cashier.goto(self.live_server_url + '/login/')
        self.submit_login(cashier, 'browser-cashier')
        cashier.locator('#barcode').fill(self.product.barcode)
        cashier.locator('#qty').fill('18')
        cashier.get_by_role('button', name='Add', exact=True).click()
        cashier.get_by_role('button', name='Complete sale').click()
        expect(cashier.locator('#receipt-dialog')).to_be_visible()
        cashier.get_by_role('button', name='New sale').click()
        cashier.locator('#barcode').fill(self.product.barcode)
        cashier.locator('#qty').fill('3')
        cashier.get_by_role('button', name='Add', exact=True).click()
        cashier.get_by_role('button', name='Complete sale').click()
        expect(cashier.locator('#msg')).to_contain_text('sales floor')

        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.locator('.restock-count')).to_have_text('Restock 1')
        self.page.locator('.restock-count').click()
        expect(self.page.locator('.restock-table')).to_contain_text(self.product.barcode)
        self.page.get_by_role('link', name='Choose batch').click()
        self.page.locator('.stock-transfer input[name=quantity]').fill('6')
        self.page.get_by_role('button', name='Move to sales floor').click()
        expect(self.page.locator('.notice')).to_contain_text('Moved')
        self.page.get_by_role('link', name='Restock from backroom').click()
        expect(self.page.get_by_text('No backroom transfers needed.')).to_be_visible()
        cashier.get_by_role('button', name='Complete sale').click()
        expect(cashier.locator('#receipt-dialog')).to_be_visible()
        cashier.close()

    def test_e02_overselling_shows_error_and_preserves_stock(self):
        self.login('browser-cashier')
        self.add_item(21)
        self.page.get_by_role('button', name='Complete sale').click()
        expect(self.page.locator('#msg')).to_contain_text('Insufficient stock')
        expect(self.page.locator('#cart')).to_contain_text('Milk')
        self.stop_browser_for_db_assertions()
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('20'))
        self.assertEqual(Sale.objects.count(), 0)

    def test_e03_wrong_password_and_cashier_receipt_access_denied(self):
        self.page.goto(self.live_server_url + '/login/')
        self.page.get_by_label('Username').fill('browser-cashier')
        self.page.get_by_label('Password').fill('wrong-password')
        self.page.get_by_role('button', name='Log in', exact=True).click()
        expect(self.page.locator('.err')).to_have_text('Wrong username or password.')
        self.login('browser-cashier')
        expect(self.page.get_by_role('link', name='Receive stock', exact=True)).to_have_count(0)
        response = self.page.goto(self.live_server_url + '/receive/')
        self.assertEqual(response.status, 403)

    def test_nov18_pos_date_and_report_excel_download(self):
        self.login('browser-manager')
        expected_date = timezone.localtime(timezone.now()).strftime('%A, %d.%m.%Y')
        expect(self.page.locator('header')).to_contain_text(expected_date)
        self.add_item(2)
        self.page.get_by_role('button', name='Complete sale').click()
        expect(self.page.locator('#msg')).to_contain_text('completed')
        self.page.get_by_role('button', name='New sale').click()
        stock_row = self.page.locator('tr').filter(has_text=self.product.barcode)
        expect(stock_row).to_contain_text('18.00')
        self.page.get_by_role('link', name='Daily report', exact=True).click()
        expect(self.page).to_have_title('Qoyma — Daily sales report')
        expect(self.page.locator('.cards')).to_contain_text('1100.00 ₸')
        top_row = self.page.get_by_role('row').filter(has_text='Milk 2.5% 1L')
        expect(top_row.get_by_role('cell').nth(1)).to_have_text('2 L')
        expect(top_row.get_by_role('cell').nth(2)).to_have_text('1100.00')
        with self.page.expect_download() as download:
            self.page.get_by_role('link', name='Download Excel', exact=True).click()
        self.assertTrue(download.value.suggested_filename.startswith('sales_'))
        self.assertTrue(download.value.suggested_filename.endswith('.xlsx'))
        wb = load_workbook(BytesIO(Path(download.value.path()).read_bytes()))
        self.assertEqual(wb.sheetnames, ['Summary', 'Sales', 'Top products'])
        self.assertEqual(wb['Summary']['A5'].value, 1100.0)
        self.assertEqual(wb['Sales']['D2'].value, 'Milk 2.5% 1L')
        self.assertEqual(wb['Sales']['E2'].value, 2)
        self.assertEqual(wb['Sales']['G2'].value, 1100.0)

    def test_nov24_stale_adjustment_blocked_after_cashier_sale_and_audit_trail(self):
        self.login('browser-manager')
        self.page.get_by_role('link', name='Products', exact=True).click()
        self.page.get_by_role('link', name='Adjust stock').click()
        expect(self.page).to_have_title('Qoyma — Adjust stock')
        expect(self.page.locator('main')).to_contain_text('20.00')

        cashier_context = self.browser.new_context()
        self.addCleanup(cashier_context.close)
        cashier_page = cashier_context.new_page()
        cashier_page.set_default_timeout(10000)
        cashier_page.goto(self.live_server_url + '/login/')
        cashier_page.get_by_label('Username').fill('browser-cashier')
        cashier_page.get_by_label('Password').fill(self.password)
        cashier_page.get_by_role('button', name='Log in', exact=True).click()
        expect(cashier_page).to_have_title('Qoyma — POS')
        cashier_page.locator('#barcode').fill(self.product.barcode)
        cashier_page.locator('#qty').fill('2')
        cashier_page.get_by_role('button', name='Add', exact=True).click()
        cashier_page.get_by_role('button', name='Complete sale').click()
        expect(cashier_page.locator('#msg')).to_contain_text('completed')
        cashier_context.close()

        self.page.get_by_label('Counted stock').fill('19')
        self.page.get_by_label('Reason for the difference').fill('Stale count attempt')
        self.page.get_by_role('button', name='Post adjustment').click()
        expect(self.page.locator('main')).to_contain_text('Stock changed since this count was opened.')
        self.page.get_by_role('link', name='Open a fresh count').click()
        expect(self.page.locator('main')).to_contain_text('18.00')

        self.page.get_by_label('Counted stock').fill('17')
        self.page.get_by_label('Reason for the difference').fill('Damaged carton written off')
        self.page.get_by_role('button', name='Post adjustment').click()
        expect(self.page).to_have_title('Qoyma — Inventory audit')

        adj_row = self.page.get_by_role('row').filter(has_text='Damaged carton written off')
        expect(adj_row).to_contain_text('browser-manager')
        expect(adj_row.get_by_role('cell').nth(4)).to_have_text('18.00')
        expect(adj_row.get_by_role('cell').nth(6)).to_have_text('17.00')

        sale_row = self.page.get_by_role('row').filter(has_text='Sale #')
        expect(sale_row).to_contain_text('browser-cashier')
        expect(sale_row.get_by_role('cell').nth(4)).to_have_text('20.00')
        expect(sale_row.get_by_role('cell').nth(6)).to_have_text('18.00')

        self.stop_browser_for_db_assertions()
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, Decimal('17.00'))
        self.assertEqual(StockMovement.objects.count(), 2)
