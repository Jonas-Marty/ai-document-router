import { useMemo } from "react";
import {
  formatIsoDate,
  formatTimestamp,
  formatTimestampDate,
  parseDate,
  usableDateFormat,
} from "@/lib/dateFormat";
import { useSettings } from "./useSettings";

/** The owner's date format (SPEC 8.7) and the functions that apply it. Every date the app
 * shows or reads goes through here rather than the browser's locale. Until settings load,
 * the default format. */
export function useDateFormat() {
  const { data } = useSettings();
  const pattern = usableDateFormat(data?.date_format);
  return useMemo(
    () => ({
      pattern,
      /** "YYYY-MM-DD" from the API. */
      date: (iso: string) => formatIsoDate(iso, pattern),
      /** The local date of an ISO timestamp. */
      dayOf: (iso: string) => formatTimestampDate(iso, pattern),
      /** The local date and 24-hour time of an ISO timestamp. */
      dateTime: (iso: string) => formatTimestamp(iso, pattern),
      parse: (text: string) => parseDate(text, pattern),
    }),
    [pattern],
  );
}
