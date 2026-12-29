import type { CashflowTransaction } from "@/services/api/types";

/** Further than this from the document's date, a payment may well be another purchase: the
 * backend never preselects it, and the badge says so. Mirrors PRESELECT_MAX_DAYS. */
export const NEAR_DAYS = 3;

export function isDistant(days: number | null): boolean {
  return days !== null && Math.abs(days) > NEAR_DAYS;
}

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

/** What to call a transaction. A split names every part with its amount, "Milk (3.20), Soap
 * (4.50)", since its own description is only one part's. */
export function transactionTitle(transaction: CashflowTransaction): string {
  if (transaction.split_parts.length > 0) {
    return transaction.split_parts
      .map(
        (part) => `${part.description ?? part.category_name ?? "No description"} (${part.amount})`,
      )
      .join(", ");
  }
  return transaction.description ?? "No description";
}

/** Cash-Flow's statements page, opened on one import. */
export function statementImportUrl(baseUrl: string, importId: string): string {
  return `${baseUrl.replace(/\/+$/, "")}/statements?import=${encodeURIComponent(importId)}`;
}

/** Cash-Flow's own page for a transaction, where its documents are listed. For a split it
 * opens the whole split, through the part a document gets attached to. */
export function transactionUrl(baseUrl: string, transactionId: string): string {
  return `${baseUrl.replace(/\/+$/, "")}/edit/${encodeURIComponent(transactionId)}`;
}
