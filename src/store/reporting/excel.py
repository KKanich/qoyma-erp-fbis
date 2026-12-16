
"""Daily and period sales reports as formatted Excel workbooks (.xlsx).

The daily workbook has three sheets with styled tables and charts:
  Summary      — key numbers, payment methods (+ bar chart), low stock
  Sales        — every sold item, filter, totals row
  Top products — top 5 products (+ chart)

Period workbooks also include a By day sheet.
"""
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from django.utils import timezone

MONEY = '#,##0.00 "₸"'
QTY = 'General'  # 2 stays 2 (no trailing comma in Russian Excel)
DARK = '1F3B57'
LIGHT = 'EAF1F8'
ACCENT = '2FBF71'

HEADER_FONT = Font(bold=True, color='FFFFFF')
HEADER_FILL = PatternFill('solid', fgColor=DARK)
ZEBRA_FILL = PatternFill('solid', fgColor=LIGHT)
THIN = Side(style='thin', color='C9D3DD')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _num(value):
    return float(value) if value is not None else 0.0


def _table(ws, top, left, headers, rows, formats=None):
    """Write a styled table. Returns the last row number."""
    for i, title in enumerate(headers):
        cell = ws.cell(row=top, column=left + i, value=title)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = BORDER
    for r, row in enumerate(rows, start=1):
        for i, value in enumerate(row):
            cell = ws.cell(row=top + r, column=left + i, value=value)
            cell.border = BORDER
            if r % 2 == 0:
                cell.fill = ZEBRA_FILL
            if formats and formats[i]:
                cell.number_format = formats[i]
    return top + len(rows)


def _widths(ws, widths):
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width


def build_sales_workbook(summary, items, payment_labels, store_name='Bereke Grocery Store'):
    """Build the sales workbook using a daily or period summary and export rows."""
    period = 'days' in summary
    wb = Workbook()

    # ---------- Sheet 1: Summary ----------
    ws = wb.active
    ws.title = 'Summary'
    if period:
        ws['A1'] = f'Sales report for a period — {store_name}'
        ws['A2'] = f'Period: {summary["first"]:%d.%m.%Y} – {summary["last"]:%d.%m.%Y}'
    else:
        ws['A1'] = f'Daily sales report — {store_name}'
        ws['A2'] = f'Date: {summary["day"]:%d.%m.%Y}'
    ws['A1'].font = Font(bold=True, size=16, color=DARK)
    ws['A2'].font = Font(italic=True, color='667788')

    kpis = [('Total sales', _num(summary['total']), MONEY),
            ('Receipts', summary['receipts'], '0'),
            ('Average receipt', _num(summary['average']), MONEY)]
    for i, (label, value, fmt) in enumerate(kpis):
        col = 1 + i * 2
        top = ws.cell(row=4, column=col, value=label)
        top.font = Font(color='667788')
        val = ws.cell(row=5, column=col, value=value)
        val.font = Font(bold=True, size=18, color=DARK)
        val.number_format = fmt

    ws['A7'] = 'By payment method'
    ws['A7'].font = Font(bold=True, size=12, color=DARK)
    total = _num(summary['total'])
    # Resolve lazy choice labels before passing them to openpyxl.
    payment_labels = {code: str(label) for code, label in payment_labels.items()}
    pay_rows = [(payment_labels.get(code, code), _num(amount),
                 (_num(amount) / total) if total else 0)
                for code, amount in summary['by_payment'].items()]
    last = _table(ws, 8, 1, ['Method', 'Amount, ₸', 'Share'], pay_rows, [None, MONEY, '0%'])
    total_row = last + 1
    ws.cell(row=total_row, column=1, value='Total').font = Font(bold=True)
    cell = ws.cell(row=total_row, column=2, value=f'=SUM(B9:B{last})')
    cell.font = Font(bold=True)
    cell.number_format = MONEY

    if total:
        chart = BarChart()
        chart.type = 'col'
        chart.title = 'Sales by payment method, ₸'
        chart.legend = None
        chart.add_data(Reference(ws, min_col=2, min_row=8, max_row=last), titles_from_data=True)
        chart.set_categories(Reference(ws, min_col=1, min_row=9, max_row=last))
        chart.series[0].graphicalProperties.solidFill = DARK
        chart.dataLabels = DataLabelList()
        chart.dataLabels.showVal = True
        chart.dataLabels.showCatName = False
        chart.dataLabels.showSerName = False
        chart.dataLabels.showLegendKey = False
        chart.x_axis.delete = False
        chart.y_axis.delete = False
        chart.y_axis.numFmt = '#,##0'
        chart.height, chart.width = 7.5, 11
        ws.add_chart(chart, 'E7')

    low_top = total_row + 3
    ws.cell(row=low_top - 1, column=1, value='Low stock (at or below minimum)').font = Font(bold=True, size=12, color=DARK)
    low_rows = [(p['name'], _num(p['quantity']), _num(p['min_quantity']), p['unit']) for p in summary['low_stock']]
    if low_rows:
        _table(ws, low_top, 1, ['Product', 'In stock', 'Minimum', 'Unit'], low_rows, [None, QTY, QTY, None])
    else:
        ws.cell(row=low_top, column=1, value='All products are above minimum')
    _widths(ws, [30, 16, 16, 9, 16, 4])

    # ---------- Sheet 2: Sales ----------
    ws2 = wb.create_sheet('Sales')
    headers = ['Receipt #', 'Date and time' if period else 'Time', 'Cashier', 'Product',
               'Qty', 'Unit price, ₸', 'Subtotal, ₸', 'Payment', 'Unit']
    rows = [(i['sale_id'], i['time'], i['cashier'], i['product'], _num(i['qty']),
             _num(i['unit_price']), _num(i['subtotal']), payment_labels.get(i['payment'], i['payment']), i['unit'])
            for i in items]
    last = _table(ws2, 1, 1, headers, rows, [None, None, None, None, QTY, MONEY, MONEY, None, None])
    if rows:
        tr = last + 1
        ws2.cell(row=tr, column=4, value='Total').font = Font(bold=True)
        units = summary['unit_totals']
        if len(units) == 1:
            ws2.cell(row=tr, column=9, value=next(iter(units)))
        else:
            for index, unit in enumerate(units, start=tr):
                ws2.cell(index, 9, unit)
                ws2.cell(index, 5, f'=SUMIF(I2:I{last},I{index},E2:E{last})').number_format = QTY
        for col, fmt in ([(5, QTY)] if len(units) == 1 else []) + [(7, MONEY)]:
            letter = get_column_letter(col)
            cell = ws2.cell(row=tr, column=col, value=f'=SUM({letter}2:{letter}{last})')
            cell.font = Font(bold=True)
            cell.number_format = fmt
        ws2.auto_filter.ref = f'A1:I{last}'
    else:
        ws2.cell(row=2, column=1, value='No sales in this period' if period else 'No sales today')
    ws2.freeze_panes = 'A2'
    _widths(ws2, [11, 20 if period else 9, 14, 30, 10, 15, 15, 12, 9])

    # ---------- Sheet 3: Top products ----------
    ws3 = wb.create_sheet('Top products')
    top_rows = [(p['product__name'], _num(p['qty']), _num(p['amount']), p['product__unit']) for p in summary['top_products']]
    last = _table(ws3, 1, 1, ['Product', 'Qty sold', 'Amount, ₸', 'Unit'], top_rows, [None, QTY, MONEY, None])
    if top_rows:
        bar = BarChart()
        bar.type = 'bar'
        mixed = len(summary['unit_totals']) > 1
        bar.title = 'Top products by revenue' if mixed else 'Top products by quantity'
        bar.legend = None
        bar.add_data(Reference(ws3, min_col=3 if mixed else 2, min_row=1, max_row=last), titles_from_data=True)
        bar.set_categories(Reference(ws3, min_col=1, min_row=2, max_row=last))
        bar.series[0].graphicalProperties.solidFill = ACCENT
        bar.dataLabels = DataLabelList()
        bar.dataLabels.showVal = True
        bar.dataLabels.showCatName = False
        bar.dataLabels.showSerName = False
        bar.dataLabels.showLegendKey = False
        bar.x_axis.scaling.orientation = 'maxMin'  # biggest seller on top
        bar.y_axis.crosses = 'max'  # value axis at the bottom
        bar.x_axis.delete = False
        bar.y_axis.delete = False
        bar.height, bar.width = 7.5, 14
        ws3.add_chart(bar, 'E2')
    else:
        ws3.cell(row=2, column=1, value='No sales in this period' if period else 'No sales today')
    _widths(ws3, [30, 12, 15, 9])

    if period:
        ws4 = wb.create_sheet('By day')
        day_rows = [
            (row['day'].strftime('%d.%m.%Y'), row['receipts'], _num(row['total']))
            for row in summary['days']
        ]
        last = _table(ws4, 1, 1, ['Date', 'Receipts', 'Total, ₸'], day_rows, [None, '0', MONEY])
        if day_rows:
            total_row = last + 1
            ws4.cell(total_row, 1, 'Total').font = Font(bold=True)
            for col, fmt in ((2, '0'), (3, MONEY)):
                letter = get_column_letter(col)
                cell = ws4.cell(total_row, col, f'=SUM({letter}2:{letter}{last})')
                cell.font = Font(bold=True)
                cell.number_format = fmt
            chart = BarChart()
            chart.type = 'col'
            chart.title = 'Sales by day, ₸'
            chart.legend = None
            chart.add_data(Reference(ws4, min_col=3, min_row=1, max_row=last), titles_from_data=True)
            chart.set_categories(Reference(ws4, min_col=1, min_row=2, max_row=last))
            chart.series[0].graphicalProperties.solidFill = DARK
            chart.x_axis.delete = False
            chart.y_axis.delete = False
            chart.y_axis.numFmt = '#,##0'
            chart.height, chart.width = 8, 18
            ws4.add_chart(chart, 'E2')
        ws4.freeze_panes = 'A2'
        _widths(ws4, [14, 10, 15])

    return wb


def build_inventory_workbook(movements):
    """Export the recorded balances and source of each inventory movement."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'Inventory audit'
    ws.sheet_view.showGridLines = False
    ws['A1'] = 'Inventory audit'
    ws['A1'].font = Font(size=16, bold=True, color=DARK)
    ws['A2'] = 'All recorded movements in posting order. Times are local to the store.'
    headers = ['Entry', 'Recorded at', 'Product', 'Barcode', 'Type', 'Before', 'Change',
               'After', 'User', 'Source or reason', 'Unit']
    _table(ws, 4, 1, headers, [])
    for row, move in enumerate(movements, start=5):
        recorded = timezone.localtime(move.recorded_at).replace(tzinfo=None)
        ws.append([move.pk, recorded, move.product_name, move.barcode, move.kind,
                   move.before, move.change, move.after, move.username, move.reference, move.product.unit])
        ws.cell(row, 2).number_format = 'yyyy-mm-dd hh:mm:ss'
        for col in (3, 4, 5, 9, 10):
            # Preserve text verbatim, including leading zeros and leading equals signs.
            ws.cell(row, col).data_type = 's'
        for col in (6, 7, 8):
            ws.cell(row, col).number_format = '#,##0.00'
        ws.cell(row, 10).alignment = Alignment(wrap_text=True, vertical='center')
        if row % 2 == 0:
            for col in range(1, len(headers) + 1):
                ws.cell(row, col).fill = ZEBRA_FILL
    ws.freeze_panes = 'C5'
    ws.auto_filter.ref = f'A4:K{ws.max_row}'
    _widths(ws, [10, 23, 31, 18, 16, 16, 16, 16, 22, 52, 9])
    return wb
