import { useQuery } from "@tanstack/react-query";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { useMemo } from "react";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import {
  type FieldMatch,
  fieldCandidates,
  findFieldMatches,
  HIGHLIGHT_FIELDS,
  type HighlightField,
  type PageTextItem,
  type SenderAliases,
} from "@/lib/fieldMatch";
import { queryKeys } from "./queryKeys";

/** Every page's text items, as the text layer will show them. Read from the PDF the viewer
 * already loaded, so the file isn't fetched twice. */
export function usePdfText(documentId: string, pdf: PDFDocumentProxy | null) {
  return useQuery({
    queryKey: queryKeys.pdfText(documentId, pdf?.fingerprints[0] ?? ""),
    enabled: pdf !== null,
    staleTime: Number.POSITIVE_INFINITY,
    queryFn: async (): Promise<PageTextItem[][]> => {
      if (!pdf) return [];
      const pages: PageTextItem[][] = [];
      for (let n = 1; n <= pdf.numPages; n++) {
        const content = await (await pdf.getPage(n)).getTextContent();
        // Marked-content entries have no `str`; getTextContent leaves them out by default,
        // but the item indexes must line up with react-pdf's, so filter nothing else.
        pages.push(
          content.items.map((item) =>
            "str" in item ? { str: item.str, hasEOL: item.hasEOL } : { str: "", hasEOL: false },
          ),
        );
      }
      return pages;
    },
  });
}

export interface FieldHighlights {
  matches: FieldMatch[];
  /** Whether each filled-in field was found; null while the text is unknown or the file has
   * none (an image, a scan not yet made searchable), when "not on page" would be noise. */
  found: Partial<Record<HighlightField, boolean>> | null;
}

/** Where the form's current values appear in the document. Follows edits after a short
 * pause, since every change renders the text layer again. */
export function useFieldHighlights(
  pages: PageTextItem[][] | undefined,
  values: Record<HighlightField, string>,
  knownSenders: readonly SenderAliases[] | undefined,
): FieldHighlights {
  const key = JSON.stringify(HIGHLIGHT_FIELDS.map((field) => values[field]));
  const debouncedKey = useDebouncedValue(key, 250);

  return useMemo(() => {
    if (!pages) return { matches: [], found: null };
    const settled = JSON.parse(debouncedKey) as string[];
    const settledValues = Object.fromEntries(
      HIGHLIGHT_FIELDS.map((field, i) => [field, settled[i] ?? ""]),
    ) as Record<HighlightField, string>;
    const candidates = fieldCandidates(settledValues, knownSenders);
    const matches = findFieldMatches(pages, candidates);
    const hasText = pages.some((items) => items.some((item) => item.str.trim()));
    if (!hasText) return { matches, found: null };
    const found: Partial<Record<HighlightField, boolean>> = {};
    for (const field of candidates.keys()) {
      found[field] = matches.some((match) => match.field === field);
    }
    return { matches, found };
  }, [pages, debouncedKey, knownSenders]);
}
