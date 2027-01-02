import { z } from "zod";
import { DEFAULT_DATE_FORMAT, isIsoDate } from "@/lib/dateFormat";
import { tidyFolderPath } from "@/lib/folderPath";
import {
  assembleName,
  DEFAULT_TEMPLATE,
  NAME_FIELDS,
  normaliseForMatching,
  type TemplateField,
  validateField,
  validateStem,
} from "@/lib/naming";
import type {
  AIProposal,
  ApproveRequest,
  KnownSender,
  LastFiled,
  StatementImportRequest,
} from "@/services/api/types";

// SPEC 8.3's field order 2-4b: the name (typed, or assembled from the fields), document date,
// the name's fields, target folder path. The extension is a fixed chip, never editable (7.1).
//
// The `useForm()` that uses this schema (ReviewPage) MUST pass `mode: "onChange"`. The
// action bar disables Approve on `formState.isValid` with no separate submit step -- Approve
// *is* the submit -- and react-hook-form's default "onSubmit" mode doesn't populate
// `formState.errors`/`isValid` until a submit has already happened once, which would leave
// Approve enabled on an invalid form until the user tries it and fails. Confirmed against a
// real browser: with the default mode, typing a forbidden character showed no error at all
// until submit.
export function makeReviewFormSchema(
  template: readonly TemplateField[] = DEFAULT_TEMPLATE,
  dateFormat: string = DEFAULT_DATE_FORMAT,
) {
  return z
    .object({
      // "YYYY-MM-DD"; "" means null. While what was typed does not read as a date in the
      // owner's format, the text itself (DateInput), which is never a valid date.
      documentDate: z.string(),
      sender: z.string(),
      account: z.string(),
      title: z.string(),
      period: z.string(),
      number: z.string(),
      // SPEC 7.1a: a hand-written name replaces the fields; `name` is only read then.
      handWritten: z.boolean(),
      name: z.string(),
      folderPath: z.string().min(1, "Choose a target folder."),
      // SPEC 8.3 4a: learn the sender / the account with this approval. Only with fields.
      rememberSender: z.boolean(),
      rememberAccount: z.boolean(),
      // What the document asks to be paid; only feeds the Cash-Flow suggestions, never the
      // name. "" means none.
      amount: z.string(),
      currency: z.string(),
      dueDate: z.string(),
      // The Cash-Flow transaction to link once filed; "" links nothing.
      cashflowTransactionId: z.string(),
      cashflowDescription: z.string(),
      // Import into Cash-Flow as a statement once filed (SPEC 6.4e). The account is null until
      // the person picks one, which leaves the suggested one standing (useStatementImport).
      importStatement: z.boolean(),
      statementAccountId: z.string().nullable(),
      removedNumbers: z.array(z.string()),
    })
    .superRefine((values, ctx) => {
      // A hand-written name does not use the date, but it is still saved with the document.
      if (values.documentDate && !isValidDateInput(values.documentDate)) {
        ctx.addIssue({
          code: "custom",
          path: ["documentDate"],
          message: `Enter the date as ${dateFormat}.`,
        });
      }
      if (values.amount.trim() && parseAmount(values.amount) === null) {
        ctx.addIssue({
          code: "custom",
          path: ["amount"],
          message: "Enter the amount like 79.90.",
        });
      }
      if (values.dueDate && !isValidDateInput(values.dueDate)) {
        ctx.addIssue({
          code: "custom",
          path: ["dueDate"],
          message: `Enter the date as ${dateFormat}.`,
        });
      }
      if (values.handWritten) {
        const error = validateStem(values.name);
        if (error) ctx.addIssue({ code: "custom", path: ["name"], message: error });
        return;
      }
      if (!values.documentDate) {
        ctx.addIssue({
          code: "custom",
          path: ["documentDate"],
          message: "Document date is required.",
        });
      }
      let fieldsValid = true;
      for (const key of NAME_FIELDS) {
        const error = validateField(key, values[key]);
        if (error) {
          fieldsValid = false;
          ctx.addIssue({ code: "custom", path: [key], message: error });
        }
      }
      // Only once every field is fine, so one mistake is not reported twice.
      if (fieldsValid) {
        const error = validateStem(effectiveName(values, template));
        if (error) ctx.addIssue({ code: "custom", path: ["name"], message: error });
      }
    });
}

export const reviewFormSchema = makeReviewFormSchema();

export type ReviewFormValues = z.infer<typeof reviewFormSchema>;

/** The name that will be filed: the hand-written one, or the one the fields assemble in the
 * owner's template order. */
export function effectiveName(
  values: ReviewFormValues,
  template: readonly TemplateField[] = DEFAULT_TEMPLATE,
): string {
  return values.handWritten ? values.name : assembleName(values.documentDate, values, template);
}

/** What a transaction created for the document is called and has in its note. The description
 * is the name without its date, since the transaction has one of its own, and without the
 * period and number, which go to the note: bills that recur then share one description. A
 * hand-written name stays whole: the fields are not used then, so nothing says which part of
 * it is which. */
export function transactionTextFor(
  values: ReviewFormValues,
  template: readonly TemplateField[] = DEFAULT_TEMPLATE,
): { description: string; note: string } {
  if (values.handWritten) {
    return {
      description: values.name.replace(/^\s*\d{4}([.\-_]?)\d{2}\1\d{2}(?!\d)[\s._-]*/, "").trim(),
      note: "",
    };
  }
  const inNote = template.filter((key) => key === "period" || key === "number");
  return {
    description: assembleName(
      "",
      values,
      template.filter((key) => key !== "date" && key !== "period" && key !== "number"),
    ),
    note: inNote
      .map((key) => values[key].trim())
      .filter(Boolean)
      .join(", "),
  };
}

/** The form as a proposal fills it. A proposal from before name fields existed opens
 * hand-written, with its whole name; no proposal opens on empty fields. A document put back
 * for review opens on how it was filed instead -- the folder, and the fields or the
 * hand-written name -- so changing one word does not mean redoing the rest. The date is the
 * proposal's either way: approve already wrote the filed date onto it. */
export function formValuesFor(
  proposal: AIProposal | null,
  lastFiled: LastFiled | null = null,
): ReviewFormValues {
  const fields = lastFiled ? lastFiled.name_fields : (proposal?.fields ?? null);
  return {
    documentDate: proposal?.document_date ?? "",
    sender: fields?.sender ?? "",
    account: fields?.account ?? "",
    title: fields?.title ?? "",
    period: fields?.period ?? "",
    number: fields?.number ?? "",
    handWritten: lastFiled ? fields === null : proposal !== null && fields === null,
    name: lastFiled?.final_name ?? proposal?.suggested_name ?? "",
    folderPath: lastFiled?.final_folder_path ?? proposal?.target_folder_path ?? "",
    rememberSender: false,
    rememberAccount: false,
    amount: proposal?.payment?.amount ?? "",
    currency: proposal?.payment?.currency ?? "",
    dueDate: proposal?.payment?.due_date ?? "",
    cashflowTransactionId: "",
    cashflowDescription: "",
    importStatement: !!proposal?.statement,
    statementAccountId: null,
    removedNumbers: [],
  };
}

/** An amount as typed, as the decimal string the API takes ("79.90"), or null when it does
 * not read as one. Swiss prints ("1'234.50", "79.--") and a decimal comma are accepted. */
export function parseAmount(value: string): string | null {
  let text = value.trim().replace(/['\u2019\s]/g, "");
  text = text.replace(/[.,]-+$/, "");
  if (/^\d+,\d{1,2}$/.test(text)) text = text.replace(",", ".");
  if (!/^\d{1,12}(\.\d{1,2})?$/.test(text)) return null;
  const amount = Number(text);
  if (!(amount > 0)) return null;
  return amount.toFixed(2);
}

/** Which "Remember …" questions the form asks (SPEC 8.3 4a): a sender that is not a known
 * short name, and an account not yet known for that sender. Compared the way the backend
 * compares (knowledge.remember), so neither side learns what the other thinks it knows.
 * `senders` undefined (still loading) asks nothing rather than something wrong. */
export function rememberPrompts(
  values: ReviewFormValues,
  senders: KnownSender[] | undefined,
): { sender: boolean; account: boolean } {
  const sender = values.sender.trim();
  if (values.handWritten || !sender || senders === undefined) {
    return { sender: false, account: false };
  }
  const known = senders.find((s) => s.short_name.toLowerCase() === sender.toLowerCase());
  const account = normaliseForMatching(values.account);
  const accountKnown =
    known?.accounts.some((a) => normaliseForMatching(a.value) === account) ?? false;
  return { sender: known === undefined, account: account !== "" && !accountKnown };
}

/** What approve sends: the fields for the backend to assemble, or the hand-written name.
 * A remember flag goes only with the question it answers, so a box ticked for one sender
 * and then left hidden by an edit cannot teach something else. */
export function approveRequestFor(
  values: ReviewFormValues,
  asked: { sender: boolean; account: boolean } = { sender: false, account: false },
  statementImport: StatementImportRequest | null = null,
): ApproveRequest {
  const link = values.cashflowTransactionId
    ? {
        cashflow_transaction_id: values.cashflowTransactionId,
        cashflow_description: values.cashflowDescription || null,
      }
    : {};
  const base = {
    final_folder_path: tidyFolderPath(values.folderPath),
    document_date: values.documentDate || null,
    ...link,
    ...(statementImport ? { statement_import: statementImport } : {}),
  };
  if (values.handWritten) return { ...base, final_name: values.name };
  const optional = (value: string) => value.trim() || null;
  return {
    ...base,
    name_fields: {
      sender: values.sender.trim(),
      account: optional(values.account),
      title: values.title.trim(),
      period: optional(values.period),
      number: optional(values.number),
    },
    remember_sender: asked.sender && values.rememberSender,
    remember_account: asked.account && values.rememberAccount,
  };
}

// YYYY-MM-DD, matching what the backend accepts (AIProposal.document_date / SPEC 4.2).
export function isValidDateInput(value: string): boolean {
  return value === "" || isIsoDate(value);
}
