/** A rupee or other currency amount in short form: ₹1.2Cr, ₹3.4L, ₹9,500, $2.1M. Used on the owner dashboard. */
export function formatMoney(value: number | null | undefined, currency?: string | null): string {
  if (value == null || Number.isNaN(value)) return "—";
  const sign = value < 0 ? "-" : "";
  const n = Math.abs(value);
  const code = (currency || "").toUpperCase();
  if (code === "INR") {
    if (n >= 10000000) return `${sign}₹${(n / 10000000).toFixed(2).replace(/\.?0+$/, "")}Cr`;
    if (n >= 100000) return `${sign}₹${(n / 100000).toFixed(2).replace(/\.?0+$/, "")}L`;
    return `${sign}₹${Math.round(n).toLocaleString("en-IN")}`;
  }
  if (code) {
    try {
      return `${sign}${new Intl.NumberFormat("en-US", { style: "currency", currency: code, notation: "compact", maximumFractionDigits: 2 }).format(n)}`;
    } catch {
      /* an unknown currency code: fall through to the plain number */
    }
  }
  return `${sign}${Math.round(n).toLocaleString("en-IN")}`;
}

/** The exact amount, for a tooltip: ₹12,34,567.00 */
export function formatExact(value: number | null | undefined, currency?: string | null): string {
  if (value == null || Number.isNaN(value)) return "";
  const code = (currency || "").toUpperCase();
  try {
    return new Intl.NumberFormat(code === "INR" ? "en-IN" : "en-US", code ? { style: "currency", currency: code } : { maximumFractionDigits: 2 }).format(value);
  } catch {
    return String(value);
  }
}

/** Change against the previous period as a percentage, or null when there is nothing to compare with. */
export function changePct(current: number, previous: number): number | null {
  if (!previous) return null;
  return ((current - previous) / Math.abs(previous)) * 100;
}
