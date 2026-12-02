import { FolderX, Loader2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useDismissFormerFolder } from "@/hooks/useInbox";
import { ApiError } from "@/services/api/errors";
import type { FormerFolder } from "@/services/api/types";

const documents = (count: number) => `${count} ${count === 1 ? "document" : "documents"}`;

/** SPEC 6.4c: documents still queued from a folder that is no longer the watch folder, with a
 * way to take them out of the queue. Their files are never touched. */
export function FormerFolderBanner({ folders }: { folders: FormerFolder[] }) {
  const [confirming, setConfirming] = useState<FormerFolder | null>(null);
  const dismiss = useDismissFormerFolder();
  if (folders.length === 0) return null;

  function run(target: FormerFolder) {
    dismiss.mutate(target.folder, {
      onSuccess: ({ dismissed }) => {
        setConfirming(null);
        toast.success(`Removed ${documents(dismissed)} from the queue.`);
      },
      onError: (error) =>
        toast.error(
          error instanceof ApiError ? error.message : "Couldn't remove them from the queue.",
        ),
    });
  }

  return (
    <>
      <ul aria-label="Former watch folders" className="space-y-2">
        {folders.map((former) => (
          <li
            key={former.folder}
            className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-sm dark:border-amber-900 dark:bg-amber-950/40"
          >
            <p className="flex min-w-0 items-start gap-2">
              <FolderX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">
                {documents(former.count)} still queued from{" "}
                <code className="font-medium">{former.folder}</code>, which is no longer the watch
                folder.
              </span>
            </p>
            <Button size="sm" variant="outline" onClick={() => setConfirming(former)}>
              Remove from queue
            </Button>
          </li>
        ))}
      </ul>
      <Dialog open={confirming !== null} onOpenChange={(open) => !open && setConfirming(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Remove {documents(confirming?.count ?? 0)} from the queue?</DialogTitle>
            <DialogDescription>
              The files stay in <code>{confirming?.folder}</code> on your Nextcloud — nothing is
              moved or deleted. Their analyses and costs stay in Activity. If that folder becomes
              the watch folder again, they come back.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirming(null)}>
              Cancel
            </Button>
            <Button disabled={dismiss.isPending} onClick={() => confirming && run(confirming)}>
              {dismiss.isPending && <Loader2 className="animate-spin" />}
              Remove from queue
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
