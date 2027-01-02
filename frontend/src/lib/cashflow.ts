import { isIsoDate } from "@/lib/dateFormat";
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

/** A sender as a Cash-Flow tag, "Zürich Versicherung" as "#zürich-versicherung". Cash-Flow
 * ends a tag at the first character that is not a letter, digit, "_" or "-", so anything
 * else would cut it short. Null when nothing usable is left. */
export function senderTag(sender: string): string | null {
  const name = sender
    .normalize("NFC")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}_]+/gu, "-")
    .replace(/^-+|-+$/g, "");
  return name ? `#${name}` : null;
}

/** Cash-Flow's form for a new transaction, filled in from the document. It has no field for
 * tags: it reads them out of the note, which also takes the given text, without any
 * "#" of its own, which would make it a tag. Nothing is booked until the form is saved there. */
export function newTransactionUrl(
  baseUrl: string,
  prefill: {
    amount: string;
    description: string;
    note: string;
    sender: string;
    documentDate: string | null;
  },
  returnTo: { origin: string; documentId: string },
): string {
  const params = new URLSearchParams({ type: "expense", amount: prefill.amount });
  if (prefill.description) params.set("description", prefill.description);
  const text = prefill.note.replaceAll("#", "").trim();
  const note = [text, senderTag(prefill.sender)].filter(Boolean).join(" ");
  if (note) params.set("note", note);
  if (prefill.documentDate) params.set("occurred_on", prefill.documentDate);
  params.set("return_to", returnTo.origin);
  params.set("return_ref", returnTo.documentId);
  return `${baseUrl.replace(/\/+$/, "")}/add?${params}`;
}

/** What Cash-Flow says once the transaction from newTransactionUrl is saved, just before its
 * tab closes. Null for any other message: every page and extension can send one, so the
 * sender must be the connected Cash-Flow and the document the one on screen. */
export function createdTransaction(
  event: Pick<MessageEvent<unknown>, "origin" | "data">,
  baseUrl: string,
  documentId: string,
): { id: string; occurredOn: string } | null {
  if (!URL.canParse(baseUrl) || event.origin !== new URL(baseUrl).origin) return null;
  const data = event.data;
  if (typeof data !== "object" || data === null) return null;
  if (!("type" in data) || data.type !== "cashflow:transaction-created") return null;
  if (!("ref" in data) || data.ref !== documentId) return null;
  if (!("transaction_id" in data) || typeof data.transaction_id !== "string") return null;
  if (!("occurred_on" in data) || typeof data.occurred_on !== "string") return null;
  if (!isIsoDate(data.occurred_on)) return null;
  return { id: data.transaction_id, occurredOn: data.occurred_on };
}
