import { CalendarDays } from "lucide-react";
import { forwardRef, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useDateFormat } from "@/hooks/useDateFormat";
import { isIsoDate } from "@/lib/dateFormat";
import { cn } from "@/lib/utils";

export interface DateInputProps {
  id?: string;
  /** "YYYY-MM-DD", "" for no date, or -- while it does not read as a date -- what was typed. */
  value: string;
  onChange: (value: string) => void;
  onBlur?: () => void;
  disabled?: boolean;
  className?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
}

/** A date typed in the owner's format (SPEC 8.7) instead of a native date input, which only
 * ever shows the browser's locale. The calendar button still opens the browser's own picker,
 * whose choice comes back as a date and is shown in the owner's format.
 *
 * While focused, the text is left exactly as typed: reformatting "2026.12.3" to "2026.12.03"
 * mid-typing would turn a following "1" into a different date. It is tidied on blur. */
export const DateInput = forwardRef<HTMLInputElement, DateInputProps>(function DateInput(
  { id, value, onChange, onBlur, disabled, className, ...aria },
  ref,
) {
  const format = useDateFormat();
  const pickerRef = useRef<HTMLInputElement>(null);
  const [typing, setTyping] = useState<string | null>(null);

  const shown = typing ?? (isIsoDate(value) ? format.date(value) : value);
  const unreadable = value !== "" && !isIsoDate(value);

  function openPicker() {
    const picker = pickerRef.current;
    if (!picker) return;
    try {
      picker.showPicker();
    } catch {
      // No showPicker (an older browser, or jsdom): focusing the field is the next best thing.
      picker.focus();
    }
  }

  return (
    <div className={cn("relative flex items-center gap-1", className)}>
      <Input
        ref={ref}
        id={id}
        inputMode="numeric"
        autoComplete="off"
        placeholder={format.pattern}
        disabled={disabled}
        value={shown}
        aria-invalid={aria["aria-invalid"] || unreadable || undefined}
        aria-describedby={aria["aria-describedby"]}
        onFocus={() => setTyping(shown)}
        onChange={(e) => {
          const text = e.target.value;
          setTyping(text);
          onChange(text.trim() === "" ? "" : (format.parse(text) ?? text));
        }}
        onBlur={() => {
          setTyping(null);
          onBlur?.();
        }}
      />
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="size-11 shrink-0 text-muted-foreground sm:size-8"
        aria-label="Choose a date"
        disabled={disabled}
        onClick={openPicker}
      >
        <CalendarDays aria-hidden="true" />
      </Button>
      {/* Only ever opened by the button; kept in the layout at the button's corner so the
          browser places its picker there. */}
      <input
        ref={pickerRef}
        type="date"
        tabIndex={-1}
        aria-hidden="true"
        className="pointer-events-none absolute right-0 bottom-0 size-px opacity-0"
        value={isIsoDate(value) ? value : ""}
        onChange={(e) => {
          if (isIsoDate(e.target.value)) {
            setTyping(null);
            onChange(e.target.value);
          }
        }}
      />
    </div>
  );
});
