import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { ApiError } from "@/services/api/errors";
import type { RoutedResponse } from "@/services/api/types";
import { useRevertHistoryEntry } from "./useInbox";

/** How long the notice after an approve or trash offers Undo. */
export const UNDO_MS = 10_000;

interface Offer {
  entryId: string;
  toastId: string;
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT" ||
    target.isContentEditable
  );
}

/** Undo for the review (SPEC 8.8): the notice after an approve or trash carries an Undo
 * button, and ⌘/Ctrl+Z does the same while it shows. Undo is the ordinary revert -- the file
 * goes back into the watch folder under its original name -- and then opens the document
 * again, on how it was filed, for a new decision.
 *
 * Lives on the review page rather than on one document's form: by the time the notice shows,
 * the queue has already moved on to the next document. */
export function useUndoFiling() {
  const navigate = useNavigate();
  const revert = useRevertHistoryEntry();
  const [offer, setOffer] = useState<Offer | null>(null);

  // The toast's button keeps the closure it was made with; this keeps it pointed at the
  // current mutation and router.
  const undoRef = useRef<(offer: Offer) => void>(() => {});
  undoRef.current = (target: Offer) => {
    toast.dismiss(target.toastId);
    setOffer(null);
    revert
      .mutateAsync(target.entryId)
      .then((response) => {
        navigate(`/review/${response.document.id}`);
        toast.success("Put back in the watch folder. Choose again.");
      })
      .catch((error: unknown) => {
        toast.error(error instanceof ApiError ? error.message : "Couldn't undo that.");
      });
  };

  function offerUndo(response: RoutedResponse, message: string) {
    const entryId = response.history_entry.id;
    const next: Offer = { entryId, toastId: `undo-${entryId}` };
    const forget = () => setOffer((current) => (current?.entryId === entryId ? null : current));
    toast.success(message, {
      id: next.toastId,
      duration: UNDO_MS,
      action: { label: "Undo", onClick: () => undoRef.current(next) },
      onAutoClose: forget,
      onDismiss: forget,
    });
    setOffer(next);
  }

  useEffect(() => {
    if (offer === null) return;
    const current = offer;
    function onKeyDown(e: KeyboardEvent) {
      // In a text field ⌘/Ctrl+Z is the field's own undo.
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "z" || e.shiftKey) return;
      if (isTypingTarget(e.target)) return;
      e.preventDefault();
      undoRef.current(current);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [offer]);

  return { offerUndo, isUndoing: revert.isPending };
}
