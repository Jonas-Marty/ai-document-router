import { Cloud, Download, Laptop } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { documentContentUrl, useOpenLocally } from "@/hooks/useDocument";
import { ApiError } from "@/services/api/errors";

/** SPEC 8.3: taking the document out of the app -- as a download, in Nextcloud, or as the copy
 * the Nextcloud desktop client keeps on this computer. */
export function DocumentActions({
  documentId,
  filename,
  nextcloudUrl,
  canOpenLocally = false,
}: {
  documentId: string;
  filename: string;
  nextcloudUrl: string | null;
  /** Only where a desktop client can be expected, so not on a phone. */
  canOpenLocally?: boolean;
}) {
  const openLocally = useOpenLocally();

  return (
    <>
      <Button variant="ghost" size="icon" asChild>
        <a
          href={documentContentUrl(documentId)}
          download={filename}
          aria-label="Download"
          title="Download"
        >
          <Download />
        </a>
      </Button>
      {nextcloudUrl && (
        <Button variant="ghost" size="icon" asChild>
          <a
            href={nextcloudUrl}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open in Nextcloud"
            title="Open in Nextcloud"
          >
            <Cloud />
          </a>
        </Button>
      )}
      {nextcloudUrl && canOpenLocally && (
        <Button
          variant="ghost"
          size="icon"
          aria-label="Open on this computer"
          title="Open on this computer (needs the Nextcloud desktop client)"
          disabled={openLocally.isPending}
          onClick={() =>
            openLocally.mutate(documentId, {
              onError: (error) =>
                toast.error(
                  error instanceof ApiError ? error.message : "Couldn't open it on this computer.",
                ),
            })
          }
        >
          <Laptop />
        </Button>
      )}
    </>
  );
}
