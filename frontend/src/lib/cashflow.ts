import type { CashflowTransaction } from "@/services/api/types";

/** "Same day", "13 days later", "2 days before": when it was paid, from the document's date. */
export function timing(days: number | null): string | null {
  if (days === null) return null;
  if (days === 0) return "Same day";
  const count = Math.abs(days);
  const unit = count === 1 ? "day" : "days";
  return days > 0 ? `${count} ${unit} later` : `${count} ${unit} before`;
}

/** Money out reads as negative, as Cash-Flow shows it. */
export function signedAmount(transaction: CashflowTransaction): string {
  if (transaction.type === "expense") return `−${transaction.amount}`;
  if (transaction.type === "income") return `+${transaction.amount}`;
  return transaction.amount;
}
