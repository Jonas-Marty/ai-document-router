import { describe, expect, it } from "vitest";
import { createdTransaction, newTransactionUrl, senderTag } from "./cashflow";

describe("senderTag", () => {
  it.each([
    ["Swisscom", "#swisscom"],
    ["Zürich Versicherung", "#zürich-versicherung"],
    ["Zu\u0308rich", "#zürich"],
    ["Müller & Co. AG", "#müller-co-ag"],
    ["  ", null],
    ["&", null],
  ])("turns %j into %j", (sender, tag) => {
    expect(senderTag(sender)).toBe(tag);
  });
});

describe("newTransactionUrl", () => {
  it("leaves out what the document does not have, and keeps special characters", () => {
    const url = new URL(
      newTransactionUrl(
        "https://cash.example.com/",
        {
          amount: "5.00",
          description: "A & B #1 50%",
          note: "",
          sender: "",
          documentDate: null,
        },
        { origin: "https://docs.example.com", documentId: "doc-1" },
      ),
    );
    expect(url.pathname).toBe("/add");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      type: "expense",
      amount: "5.00",
      description: "A & B #1 50%",
      return_to: "https://docs.example.com",
      return_ref: "doc-1",
    });
  });
});

describe("the note of a new transaction", () => {
  const note = (text: string, sender: string) =>
    new URL(
      newTransactionUrl(
        "https://cash.example.com",
        { amount: "5.00", description: "", note: text, sender, documentDate: null },
        { origin: "https://docs.example.com", documentId: "doc-1" },
      ),
    ).searchParams.get("note");

  it.each([
    ["2026.10, 4711", "Swisscom", "2026.10, 4711 #swisscom"],
    ["4711", "", "4711"],
    ["#4711", "Swisscom", "4711 #swisscom"],
  ])("turns %j from %j into %j", (text, sender, expected) => {
    expect(note(text, sender)).toBe(expected);
  });
});

describe("createdTransaction", () => {
  const origin = "https://cash.example.com";
  const data = {
    type: "cashflow:transaction-created",
    ref: "doc-1",
    transaction_id: "t9",
    occurred_on: "2026-10-30",
  };
  const read = (event: { origin: string; data: unknown }) =>
    createdTransaction(event, "https://cash.example.com/", "doc-1");

  it("reads what Cash-Flow reports for this document", () => {
    expect(read({ origin, data })).toEqual({ id: "t9", occurredOn: "2026-10-30" });
  });

  it.each([
    ["another site", { origin: "https://evil.example.com", data }],
    ["another document", { origin, data: { ...data, ref: "doc-2" } }],
    ["another message", { origin, data: { ...data, type: "hello" } }],
    ["no id", { origin, data: { ...data, transaction_id: 5 } }],
    ["no real date", { origin, data: { ...data, occurred_on: "soon" } }],
    ["plain text", { origin, data: "hello" }],
  ])("ignores %s", (_, event) => {
    expect(read(event)).toBeNull();
  });
});
