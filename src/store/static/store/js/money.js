// Prices and quantities each have at most two decimal places. Match the
// server's ROUND_HALF_UP per line before summing the receipt in cents.
function lineCents(quantity, price) {
  const hundredths = Math.round(Number(quantity) * 100);
  const cents = Math.round(Number(price) * 100);
  return Math.round(hundredths * cents / 100);
}
