(() => {
    'use strict';
    const input = document.getElementById('receipt-barcode');
    if (!input) return;
    const products = new Map(JSON.parse(document.getElementById('receipt-scan-products').textContent)
        .map(product => [product.barcode, product]));
    const status = document.getElementById('receipt-scan-status');
    const group = document.getElementById('items-group');
    const rows = () => [...group.querySelectorAll('.inline-related tbody tr.form-row:not(.empty-form)')]
        .filter(row => !row.querySelector('input[name$="-DELETE"]')?.checked);
    const select = row => row.querySelector('select[name$="-product"]');
    const quantity = row => row.querySelector('input[name$="-quantity"]');
    const rejected = message => ({status: 'rejected', message});

    function updateUnit(row) {
        const field = quantity(row);
        const id = select(row)?.value;
        if (!field || !id) return;
        const product = [...products.values()].find(item => String(item.id) === id);
        if (!product) return;
        field.min = field.step = product.unit === 'pcs' ? '1' : '0.01';
        field.title = product.unit;
        let label = field.parentElement.querySelector('.quantity-unit');
        if (!label) {
            label = document.createElement('span');
            label.className = 'quantity-unit';
            field.after(label);
        }
        label.textContent = ' ' + product.unit;
    }
    rows().forEach(updateUnit);
    group.addEventListener('change', event => {
        if (event.target.matches('select[name$="-product"]')) updateUnit(event.target.closest('tr'));
    });

    async function lookup(barcode) {
        const url = new URL(input.dataset.productUrl, window.location.href);
        url.searchParams.set('barcode', barcode);
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
            const response = await fetch(url, {signal: controller.signal});
            if (response.status === 404) return null;
            if (!response.ok) throw new Error();
            const product = await response.json();
            products.set(barcode, product);
            return product;
        } finally {
            clearTimeout(timeout);
        }
    }

    function emptyRow(row) {
        const fields = row.querySelectorAll('input[name$="-quantity"], input[name$="-purchase_price"], input[name$="-expiry_date"]');
        return select(row)?.value === '' && [...fields].every(field => !field.value && !field.validity.badInput);
    }

    async function scan(barcode, isActive = () => true) {
        if (!/^\d{13}$/.test(barcode)) {
            return rejected(gettext('Enter a 13-digit barcode.'));
        }
        const product = products.get(barcode) || await lookup(barcode);
        if (!isActive()) return;
        if (!product) {
            return rejected(gettext('Product not found. Use the + button next to Product to add it to the catalog, then scan again.'));
        }
        const productId = String(product.id);
        let row = rows().find(row => select(row)?.value === productId);
        if (row) {
            const field = quantity(row);
            const value = Number(field.value);
            if (field.validity.stepMismatch || field.validity.badInput || !Number.isFinite(value) || value < 0 || value + 1 > 99999999.99) {
                return rejected(gettext('Correct the quantity on the product line before scanning again.'));
            }
            field.value = (Math.round(value * 100) + 100) / 100;
        } else {
            row = rows().find(emptyRow);
            if (!row) {
                const addRow = group.querySelector('.add-row a');
                if (addRow?.getClientRects().length) {
                    addRow.click();
                    row = rows().find(emptyRow);
                }
            }
            if (!row) {
                return rejected(gettext('Could not add a receipt line. Check the line limit.'));
            }
            const field = select(row);
            if (![...field.options].some(option => option.value === productId)) {
                field.add(new Option(`${product.name} (${barcode})`, productId));
            }
            field.value = productId;
            field.dispatchEvent(new Event('change', {bubbles: true}));
            quantity(row).value = '1';
        }
        quantity(row).dispatchEvent(new Event('change', {bubbles: true}));
        return {status: 'applied', message: interpolate(gettext('Receipt quantity for %(name)s is now %(qty)s. Check the purchase price.'),
            {name: product.name, qty: quantity(row).value}, true)};
    }

    let lastEntry = 0;
    async function scanFromInput() {
        const barcode = input.value.trim();
        const entry = ++lastEntry;
        input.value = '';
        input.focus();
        let result;
        try {
            result = await scan(barcode);
        } catch {
            result = rejected(gettext('Could not look up the barcode. Scan again.'));
        }
        if (entry !== lastEntry) return;
        status.textContent = result.message;
        if (result.status === 'rejected' && !input.value) {
            input.value = barcode;
            if (document.activeElement === input) input.select();
        }
    }

    window.qoymaScanBarcode = scan;
    input.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.isComposing) {
            event.preventDefault();
            if (!event.repeat && input.value) scanFromInput();
        }
    });
    document.getElementById('receipt-scan').addEventListener('click', scanFromInput);
})();
