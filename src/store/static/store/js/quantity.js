// Keep the numeric input's minimum and step in the product's selling unit.
function setQuantityUnit(input, unit, allowZero = false) {
  input.step = unit === 'pcs' ? '1' : '0.01';
  input.min = allowZero ? '0' : input.step;
  input.inputMode = unit === 'pcs' ? 'numeric' : 'decimal';
  input.title = unit || '';
}

document.addEventListener('DOMContentLoaded', () => {
  const unit = document.getElementById('id_unit');
  if (!unit) return;
  function configure() {
    for (const id of ['id_min_quantity', 'id_quantity']) {
      const input = document.getElementById(id);
      if (input) setQuantityUnit(input, unit.value, true);
    }
  }
  unit.addEventListener('change', configure);
  configure();
});
