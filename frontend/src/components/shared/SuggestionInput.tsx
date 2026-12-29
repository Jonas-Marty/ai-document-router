import { forwardRef, useCallback, useRef, useState } from "react";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export interface Suggestion {
  /** The text shown, and unless `insert` says otherwise the text accepted. Unique in a list. */
  value: string;
  insert?: string;
  /** The part of `value` that matches what was typed, shown emphasised. */
  matchStart: number;
  matchEnd: number;
  /** What accepting adds after the cursor, previewed in the field; empty when accepting
   * would change what is already typed. */
  completion: string;
  note?: string;
  /** Accepting leads to further suggestions, so the list stays. */
  keepOpen?: boolean;
}

export interface SuggestionInputProps extends Omit<React.ComponentProps<"input">, "value"> {
  id: string;
  value: string;
  suggestions: Suggestion[];
  /** What the list holds, for screen readers. */
  listLabel: string;
  icon?: React.ReactNode;
  /** Owned by the caller, which keeps other things out of the list's way while it shows. */
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onAccept: (value: string) => void;
  listClassName?: string;
  /** The type style of both the field and its suggestions, which have to match. */
  textClassName?: string;
}

/** A text field with its own suggestion list, in place of a native datalist: that one can't
 * be styled, covers whatever is below it and lets Tab leave the field. This works like an
 * editor's autocomplete: arrows move, Tab or Enter accepts and the cursor stays, so typing
 * can go on straight away. */
export const SuggestionInput = forwardRef<HTMLInputElement, SuggestionInputProps>(
  function SuggestionInput(
    {
      id,
      value,
      suggestions,
      listLabel,
      icon,
      open,
      onOpenChange,
      onAccept,
      listClassName,
      textClassName,
      className,
      onChange,
      onBlur,
      onKeyDown,
      ...inputProps
    },
    forwardedRef,
  ) {
    const [active, setActive] = useState(0);
    // The ghost completion is drawn over the field and can't follow it once the text scrolls.
    const [fits, setFits] = useState(true);
    const inputRef = useRef<HTMLInputElement | null>(null);
    const setRefs = useCallback(
      (node: HTMLInputElement | null) => {
        inputRef.current = node;
        if (typeof forwardedRef === "function") forwardedRef(node);
        else if (forwardedRef) forwardedRef.current = node;
      },
      [forwardedRef],
    );

    const showing = open && suggestions.length > 0;
    const current = Math.min(active, suggestions.length - 1);
    const highlighted = showing ? suggestions[current] : undefined;
    const listId = `${id}-suggestions`;
    const optionId = (index: number) => `${id}-suggestion-${index}`;
    const ghost = highlighted && fits ? highlighted.completion : "";

    const measure = () => {
      const input = inputRef.current;
      if (input) setFits(input.scrollWidth <= input.clientWidth);
    };

    const accept = (suggestion: Suggestion) => {
      onAccept(suggestion.insert ?? suggestion.value);
      setActive(0);
      onOpenChange(suggestion.keepOpen ?? false);
      measure();
    };

    const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
      if (showing && highlighted) {
        const count = suggestions.length;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          setActive((current + (event.key === "ArrowDown" ? 1 : count - 1)) % count);
          return;
        }
        if (event.key === "Enter" || (event.key === "Tab" && !event.shiftKey)) {
          event.preventDefault();
          accept(highlighted);
          return;
        }
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          onOpenChange(false);
          return;
        }
      } else if (event.key === "ArrowDown" && suggestions.length > 0) {
        event.preventDefault();
        setActive(0);
        onOpenChange(true);
        return;
      }
      onKeyDown?.(event);
    };

    return (
      <div className="relative min-w-0 flex-1">
        <Input
          {...inputProps}
          ref={setRefs}
          id={id}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={showing}
          aria-controls={showing ? listId : undefined}
          aria-activedescendant={showing ? optionId(current) : undefined}
          className={cn(textClassName, className)}
          onChange={(event) => {
            setActive(0);
            onOpenChange(true);
            setFits(event.currentTarget.scrollWidth <= event.currentTarget.clientWidth);
            onChange?.(event);
          }}
          onBlur={(event) => {
            onOpenChange(false);
            onBlur?.(event);
          }}
          onKeyDown={handleKeyDown}
        />
        {ghost && (
          <div
            aria-hidden="true"
            className={cn(
              "pointer-events-none absolute inset-0 flex items-center overflow-hidden px-[calc(0.625rem+1px)] text-base whitespace-pre md:text-sm",
              textClassName,
            )}
          >
            <span className="invisible">{value}</span>
            <span className="text-muted-foreground/60">{ghost}</span>
          </div>
        )}
        {showing && (
          <div
            className={cn(
              "@container absolute top-full left-0 z-20 mt-1.5 rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg ring-1 ring-black/5",
              listClassName,
            )}
          >
            <div
              id={listId}
              role="listbox"
              aria-label={listLabel}
              className="max-h-72 space-y-0.5 overflow-y-auto"
            >
              {suggestions.map((suggestion, index) => (
                <div
                  key={suggestion.value}
                  id={optionId(index)}
                  role="option"
                  aria-selected={index === current}
                  // Focus stays in the field, which points at this row with
                  // aria-activedescendant; -1 keeps it out of the Tab order.
                  tabIndex={-1}
                  // Picked on mouse down so the field keeps focus and the list isn't closed
                  // by the blur first.
                  onMouseDown={(event) => {
                    event.preventDefault();
                    accept(suggestion);
                  }}
                  onMouseEnter={() => setActive(index)}
                  className={cn(
                    "flex min-h-11 cursor-pointer items-center gap-2.5 rounded-md px-2.5 sm:min-h-9",
                    index === current && "bg-accent text-accent-foreground",
                  )}
                >
                  {icon}
                  <span className={cn("min-w-0 flex-1 truncate text-sm", textClassName)}>
                    <span className="text-muted-foreground">
                      {suggestion.value.slice(0, suggestion.matchStart)}
                    </span>
                    <span className="font-semibold">
                      {suggestion.value.slice(suggestion.matchStart, suggestion.matchEnd)}
                    </span>
                    <span className="text-muted-foreground">
                      {suggestion.value.slice(suggestion.matchEnd)}
                    </span>
                  </span>
                  {suggestion.note && (
                    <span className="shrink-0 text-xs text-muted-foreground">
                      {suggestion.note}
                    </span>
                  )}
                </div>
              ))}
            </div>
            {/* Left out of a half-width field's list, where the hints would outweigh it. */}
            <p className="mt-1 hidden gap-3 border-t border-border px-2.5 pt-2 pb-1 text-xs text-muted-foreground md:@sm:flex">
              <span>
                <Kbd>↑</Kbd> <Kbd>↓</Kbd> move
              </span>
              <span>
                <Kbd>Tab</Kbd> or <Kbd>Enter</Kbd> accept
              </span>
              <span>
                <Kbd>Esc</Kbd> close
              </span>
            </p>
          </div>
        )}
      </div>
    );
  },
);

function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="rounded bg-muted px-1.5 py-px font-sans text-[11px] text-foreground/80">
      {children}
    </kbd>
  );
}
