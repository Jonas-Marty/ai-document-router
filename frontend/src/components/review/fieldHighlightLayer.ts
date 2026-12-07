import { useMemo } from "react";
import type { FieldMatch, HighlightField } from "@/lib/fieldMatch";
import { markItemHtml, marksByPage } from "@/lib/fieldMatch";
import { FIELD_LABELS } from "@/lib/naming";

/** The argument react-pdf's customTextRenderer receives, as far as this reads it. */
interface TextItemProps {
  pageIndex: number;
  itemIndex: number;
  str: string;
}

export const HIGHLIGHT_LABELS: Record<HighlightField, string> = {
  documentDate: "Date",
  ...FIELD_LABELS,
};

/** A customTextRenderer that marks the matched runs, or undefined when there is nothing to
 * mark so the text layer renders as before. Stable while the matches are, because react-pdf
 * renders the whole layer again whenever this function changes. */
export function useFieldTextRenderer(
  matches: readonly FieldMatch[],
): ((props: TextItemProps) => string) | undefined {
  return useMemo(() => {
    if (matches.length === 0) return undefined;
    const pages = marksByPage(matches);
    return ({ pageIndex, itemIndex, str }: TextItemProps) =>
      markItemHtml(str, pages.get(pageIndex)?.get(itemIndex));
  }, [matches]);
}

/** Bring the field's first mark into view, unless it already is. */
export function scrollToField(container: HTMLElement | null, field: HighlightField): void {
  const mark = container?.querySelector(`.textLayer mark[data-fields~="${field}"]`);
  if (!container || !mark) return;
  const box = mark.getBoundingClientRect();
  const view = container.getBoundingClientRect();
  const visible = box.top >= view.top && box.bottom <= view.bottom;
  if (!visible) mark.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
}
