const adjustmentForm = document.querySelector('#adjustment-form');
const quantity = adjustmentForm.elements.counted;
const preview = document.querySelector('#adjustment-preview');

function updatePreview() {
  // Use hundredths so fractional stock has the same precision as the ledger.
  if (!quantity.value || !quantity.validity.valid) {
    preview.textContent = '';
    return;
  }
  const mode = adjustmentForm.dataset.mode;
  const before = Math.round(Number(adjustmentForm.elements.expected.value) * 100);
  const amount = Math.round(quantity.valueAsNumber * 100);
  let after = amount;
  if (mode === 'remove') after = before - amount;
  if (mode === 'add') after = before + amount;
  const difference = after - before;

  if (after < 0) {
    preview.textContent = 'The quantity to remove exceeds the stock on hand.';
  } else if (after > 9999999999) {
    preview.textContent = 'The resulting balance exceeds the stock limit.';
  } else if (difference === 0) {
    preview.textContent = 'The count matches the recorded balance. No adjustment is needed.';
  } else {
    const change = (difference > 0 ? '+' : '') + (difference / 100).toFixed(2);
    preview.textContent = `Change ${change} · Stock after posting ${(after / 100).toFixed(2)}`;
  }
}

quantity.addEventListener('input', updatePreview);
updatePreview();
