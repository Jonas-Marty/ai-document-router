import { Check, Copy, Loader2, Plus, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { toast } from "sonner";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgentTokens, useCreateAgentToken, useRevokeAgentToken } from "@/hooks/useAgentTokens";
import { useDateFormat } from "@/hooks/useDateFormat";
import { relativeTime } from "@/lib/relativeTime";
import { ApiError } from "@/services/api/errors";
import { AGENT_ACCESS_LEVELS, type AgentAccess, type AgentToken } from "@/services/api/types";

const ACCESS: Record<AgentAccess, { label: string; hint: string }> = {
  read: {
    label: "Read",
    hint: "See your documents, their suggestions and your folders.",
  },
  upload: {
    label: "Read and upload",
    hint: "Also put documents in the watch folder. Each one is analysed right away.",
  },
  file: {
    label: "Read, upload and file",
    hint: "Also rename and move documents to their folder, and link them to Cash-Flow.",
  },
};

const LIFETIMES = [
  { value: "90", label: "90 days" },
  { value: "365", label: "1 year" },
  { value: "never", label: "Until revoked" },
];

/** Access for the owner's own agent, such as OpenCode (SPEC 6.5b, 8.7): tokens, each with what
 * it may do. Not a SectionCard: a token is made and revoked on its own, there is no form to
 * save. A new token is shown once and kept nowhere but in this component while it is open. */
export function AgentSection({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const tokens = useAgentTokens();
  const [adding, setAdding] = useState(false);
  const [created, setCreated] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<AgentToken | null>(null);
  const revoke = useRevokeAgentToken();

  // A token not copied yet is gone for good once the page is left.
  useEffect(() => {
    onDirtyChange(adding || created !== null);
  }, [adding, created, onDirtyChange]);

  function onRevoke(token: AgentToken) {
    revoke.mutate(token.id, {
      onSuccess: () => toast.success(`Revoked ${token.name}`),
      onError: (error) =>
        toast.error(error instanceof ApiError ? error.message : "Couldn't revoke that token."),
      onSettled: () => setRevoking(null),
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Agent access</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Let your own AI agent, such as OpenCode, upload and file documents for you. What it does
          shows in Activity under the token's name.
        </p>

        {tokens.isLoading ? (
          <Skeleton className="h-16 w-full" />
        ) : tokens.isError || !tokens.data ? (
          <ErrorState
            message={
              tokens.error instanceof ApiError ? tokens.error.message : "Couldn't load the tokens."
            }
            onRetry={() => tokens.refetch()}
          />
        ) : (
          <>
            {tokens.data.tokens.map((token) => (
              <TokenRow key={token.id} token={token} onRevoke={() => setRevoking(token)} />
            ))}
            {created !== null ? (
              <NewToken
                token={created}
                mcpUrl={tokens.data.mcp_url}
                onDone={() => setCreated(null)}
              />
            ) : adding ? (
              <TokenForm
                onCreated={(token) => {
                  setAdding(false);
                  setCreated(token);
                }}
                onCancel={() => setAdding(false)}
              />
            ) : (
              <Button type="button" variant="outline" size="sm" onClick={() => setAdding(true)}>
                <Plus aria-hidden="true" />
                New token
              </Button>
            )}
          </>
        )}
      </CardContent>

      <Dialog open={revoking !== null} onOpenChange={(open) => !open && setRevoking(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Revoke {revoking?.name}?</DialogTitle>
            <DialogDescription>
              The agent using this token loses access at once. What it has filed stays.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRevoking(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={revoke.isPending}
              onClick={() => revoking && onRevoke(revoking)}
            >
              {revoke.isPending && <Loader2 className="animate-spin" />}
              Revoke
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

function TokenRow({ token, onRevoke }: { token: AgentToken; onRevoke: () => void }) {
  const { dayOf, dateTime } = useDateFormat();
  const expired = token.expires_at !== null && new Date(token.expires_at) <= new Date();
  return (
    <div className="flex items-start justify-between gap-2 rounded-md border border-border p-3">
      <div className="min-w-0 space-y-1">
        <p className="break-words font-medium">{token.name}</p>
        <div className="flex flex-wrap gap-1">
          <Badge variant="secondary">{ACCESS[token.access].label}</Badge>
          {expired && <Badge variant="destructive">Expired</Badge>}
        </div>
        <p className="text-sm text-muted-foreground">
          {token.last_used_at ? (
            <span title={dateTime(token.last_used_at)}>
              Last used {relativeTime(token.last_used_at)}
            </span>
          ) : (
            "Never used"
          )}
          {token.expires_at !== null && !expired && ` · expires ${dayOf(token.expires_at)}`}
        </p>
      </div>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="shrink-0 text-destructive hover:bg-destructive/10 hover:text-destructive"
        aria-label={`Revoke ${token.name}`}
        onClick={onRevoke}
      >
        <Trash2 aria-hidden="true" />
      </Button>
    </div>
  );
}

function TokenForm({
  onCreated,
  onCancel,
}: {
  onCreated: (token: string) => void;
  onCancel: () => void;
}) {
  const create = useCreateAgentToken();
  const [name, setName] = useState("");
  const [access, setAccess] = useState<AgentAccess>("file");
  const [lifetime, setLifetime] = useState("365");

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    create.mutate(
      {
        name: name.trim(),
        access,
        expires_in_days: lifetime === "never" ? null : Number(lifetime),
      },
      {
        onSuccess: (made) => onCreated(made.token),
        onError: (error) =>
          toast.error(error instanceof ApiError ? error.message : "Couldn't make the token."),
      },
    );
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4 rounded-md border border-border p-3">
      <div className="space-y-1.5">
        <Label htmlFor="agent-token-name">Name</Label>
        <Input
          id="agent-token-name"
          placeholder="OpenCode"
          autoComplete="off"
          maxLength={60}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="agent-token-access">It may</Label>
        <Select value={access} onValueChange={(value) => setAccess(value as AgentAccess)}>
          <SelectTrigger id="agent-token-access" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {AGENT_ACCESS_LEVELS.map((level) => (
              <SelectItem key={level} value={level}>
                {ACCESS[level].label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-sm text-muted-foreground">{ACCESS[access].hint}</p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="agent-token-lifetime">Valid for</Label>
        <Select value={lifetime} onValueChange={setLifetime}>
          <SelectTrigger id="agent-token-lifetime" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {LIFETIMES.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" disabled={!name.trim() || create.isPending}>
          {create.isPending && <Loader2 className="animate-spin" />}
          Create token
        </Button>
      </div>
    </form>
  );
}

function NewToken({
  token,
  mcpUrl,
  onDone,
}: {
  token: string;
  mcpUrl: string;
  onDone: () => void;
}) {
  // Double quotes work in bash, PowerShell and cmd alike.
  const command = `opencode mcp add document-router --url ${mcpUrl} --header "Authorization=Bearer ${token}"`;
  return (
    <div className="space-y-4 rounded-md border border-border p-3">
      <p className="text-sm">Copy this now. The token is not shown again.</p>
      <CopyField label="For OpenCode, run this in a terminal" value={command} />
      <CopyField label="For another agent: server URL" value={mcpUrl} />
      <CopyField label="Token, sent as “Authorization: Bearer …”" value={token} />
      <div className="flex justify-end">
        <Button type="button" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  );
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch {
      // No clipboard on plain http; the text is there to select by hand.
      toast.error("Couldn't copy. Select the text instead.");
    }
  }

  return (
    <div className="space-y-1.5">
      <p className="text-sm font-medium">{label}</p>
      <div className="flex items-start gap-2">
        <code className="min-w-0 flex-1 select-all break-all rounded-md bg-muted p-2 font-mono text-xs">
          {value}
        </code>
        <Button
          type="button"
          variant="outline"
          size="icon"
          aria-label={`Copy: ${label}`}
          onClick={onCopy}
        >
          {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
        </Button>
      </div>
    </div>
  );
}
