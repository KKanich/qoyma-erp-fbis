"""Sales report for any period (from–to): calculations, pages, exports and access."""
import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook

from store.models import Category, Product, Sale, SaleItem, User
from store.reporting.sales import period_sales_summary
from store.services.roles import apply_role


class PeriodReportTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.cashier = User.objects.create_user('cashier', password='pass12345', role='Cashier')
        self.manager = User.objects.create_user('manager', password='pass12345', role='Manager')
        for u in (self.cashier, self.manager):
            apply_role(u)
        dairy = Category.objects.create(name='Dairy')
        self.milk = Product.objects.create(
            barcode='4870000000011', name='Milk', category=dairy, sale_price=Decimal('500.00'),
            quantity=Decimal('50.00'), expiry_date=self.today + timedelta(days=30))
        # three days ago: 2 receipts (1000 + 500); today: 1 receipt (1500); 40 days ago: outside 30 days
        self.sell(3, 2, 'Cash')
        self.sell(3, 1, 'Card')
        self.sell(0, 3, 'Kaspi_QR')
        self.sell(40, 10, 'Cash')

    def sell(self, days_ago, qty, payment):
        sale = Sale.objects.create(cashier=self.cashier, payment_method=payment)
        subtotal = self.milk.sale_price * qty
        SaleItem.objects.create(sale=sale, product=self.milk, quantity=qty,
                                unit_price=self.milk.sale_price, subtotal=subtotal)
        sale.total_amount = subtotal
        sale.created_at = timezone.now() - timedelta(days=days_ago)
        sale.save()

    def q(self, first, last):
        return f'from={first:%Y-%m-%d}&to={last:%Y-%m-%d}'

    def test_summary_counts_only_the_period_and_splits_by_day(self):
        s = period_sales_summary(self.today - timedelta(days=6), self.today)
        self.assertEqual(s['total'], Decimal('3000.00'))
        self.assertEqual(s['receipts'], 3)
        self.assertEqual(s['average'], Decimal('1000.00'))
        self.assertEqual(s['by_payment']['Kaspi_QR'], Decimal('1500.00'))
        self.assertEqual(len(s['days']), 7)
        self.assertEqual(s['active_days'], 2)
        three = [d for d in s['days'] if d['day'] == self.today - timedelta(days=3)][0]
        self.assertEqual((three['receipts'], three['total']), (2, Decimal('1500.00')))
        self.assertEqual(s['top_products'][0]['qty'], Decimal('6'))

    def test_page_shows_period_presets_and_days_link_to_daily_report(self):
        self.client.force_login(self.manager)
        first, last = self.today - timedelta(days=6), self.today
        res = self.client.get('/report/period/?' + self.q(first, last))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['s']['receipts'], 3)
        self.assertContains(res, 'Last 7 days')
        self.assertContains(res, f'/report/?day={self.today - timedelta(days=3):%Y-%m-%d}')

    def test_swapped_future_and_bad_dates_are_fixed(self):
        self.client.force_login(self.manager)
        future = self.today + timedelta(days=5)
        s = self.client.get('/report/period/?' + self.q(future, self.today - timedelta(days=6))).context['s']
        self.assertEqual((s['first'], s['last']), (self.today - timedelta(days=6), self.today))
        s = self.client.get('/report/period/?from=oops&to=').context['s']
        self.assertEqual((s['first'], s['last']), (self.today.replace(day=1), self.today))  # this month so far
        s = self.client.get('/report/period/?from=2000-01-01&to=' + f'{self.today:%Y-%m-%d}').context['s']
        self.assertEqual((s['last'] - s['first']).days, 365)  # at most a year

    def test_period_supports_the_earliest_valid_date(self):
        self.client.force_login(self.manager)
        response = self.client.get('/report/period/?from=0001-01-01&to=0001-01-01')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['s']['first'], date.min)
        self.assertEqual(response.context['s']['receipts'], 0)

    def test_excel_has_by_day_sheet_and_csv_has_dates(self):
        self.client.force_login(self.manager)
        q = self.q(self.today - timedelta(days=29), self.today)
        wb = load_workbook(io.BytesIO(self.client.get('/report/period/xlsx/?' + q).content))
        self.assertIn('By day', wb.sheetnames)
        self.assertIn('period', wb['Summary']['A1'].value)
        rows = list(csv.reader(io.StringIO(self.client.get('/report/period/csv/?' + q).content.decode('utf-8-sig'))))
        self.assertEqual(rows[0][1], 'date_time')
        self.assertEqual(len(rows), 4)  # header + 3 sale lines in the last 30 days

    def test_phone_period_report_and_cashier_is_denied(self):
        self.client.force_login(self.manager)
        res = self.client.get('/app/report/period/?' + self.q(self.today - timedelta(days=6), self.today))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Sales by day')
        self.assertContains(self.client.get('/app/report/'), '/app/report/period/')
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get('/report/period/').status_code, 403)
        self.assertEqual(self.client.get('/app/report/period/').status_code, 403)
