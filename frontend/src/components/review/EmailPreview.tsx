import { Paperclip } from "lucide-react";
import { useMemo } from "react";
import { ErrorState } from "@/components/shared/ErrorState";
import { LoadingState } from "@/components/shared/LoadingState";
import { useDateFormat } from "@/hooks/useDateFormat";
import { useDocumentEmail } from "@/hooks/useDocument";
import { emailFrameDocument, hasRemoteImages } from "@/lib/email";
import { formatSize } from "@/lib/fileSize";
import type { EmailContent } from "@/services/api/types";

/** SPEC 8.3: an email in the document viewer, on desktop and phone alike -- its headers, its
 * attachments by name, and its body as it was sent, in a frame that runs and loads nothing. */
export function EmailPreview({ documentId }: { documentId: string }) {
  const { data, error, refetch } = useDocumentEmail(documentId);
  if (data) return <EmailView email={data} />;
  if (error) return <ErrorState message={error.message} onRetry={() => refetch()} />;
  return <LoadingState />;
}

function EmailView({ email }: { email: EmailContent }) {
  const { dateTime } = useDateFormat();
  const frame = useMemo(() => (email.html ? emailFrameDocument(email.html) : null), [email.html]);
  const people = [
    ["From", email.sender],
    ["To", email.to],
    ["Cc", email.cc],
  ].filter(([, value]) => value);

  return (
    <div className="flex h-full w-full flex-col">
      <div className="max-h-[45%] shrink-0 space-y-2 overflow-y-auto border-b border-border p-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          <h2 className="min-w-0 break-words font-medium">{email.subject || "(no subject)"}</h2>
          {email.sent_at && (
            <p className="text-xs tabular-nums text-muted-foreground">{dateTime(email.sent_at)}</p>
          )}
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm">
          {people.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="line-clamp-3 min-w-0 break-words">{value}</dd>
            </div>
          ))}
        </dl>
        {email.attachments.length > 0 && (
          <ul aria-label="Attachments" className="flex flex-wrap gap-1.5">
            {email.attachments.map((attachment, index) => (
              <li
                // biome-ignore lint/suspicious/noArrayIndexKey: two attachments can share a name, and the list never changes
                key={index}
                className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-border bg-muted px-2 py-1 text-xs"
              >
                <Paperclip className="size-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{attachment.name}</span>
                {attachment.size_bytes > 0 && (
                  <span className="shrink-0 text-muted-foreground">
                    {formatSize(attachment.size_bytes)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {email.html && hasRemoteImages(email.html) && (
          <p className="text-xs text-muted-foreground">
            Pictures from the internet are not loaded.
          </p>
        )}
      </div>
      {frame ? (
        <iframe
          title="Email body"
          // No allow-scripts and no allow-same-origin, ever: this is whatever a stranger sent.
          // Links may open a tab of their own, as in any mail program.
          sandbox="allow-popups allow-popups-to-escape-sandbox"
          referrerPolicy="no-referrer"
          srcDoc={frame}
          className="min-h-0 w-full flex-1 bg-white"
        />
      ) : (
        <p className="min-h-0 flex-1 overflow-y-auto whitespace-pre-wrap break-words p-3 text-sm">
          {email.text.trim() || "This email has no text."}
        </p>
      )}
    </div>
  );
}
