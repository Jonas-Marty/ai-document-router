import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "@/services/api/client";
import type { EmailContent } from "@/services/api/types";
import { EmailPreview } from "./EmailPreview";

vi.mock("@/services/api/client", () => ({
  apiClient: { getDocumentEmail: vi.fn(), getSettings: vi.fn(() => new Promise(() => {})) },
}));

const email: EmailContent = {
  subject: "Ihre Rechnung",
  sender: "Swisscom <rechnung@swisscom.example>",
  to: "jo@example.org",
  cc: "",
  sent_at: "2026-12-03T09:15:00Z",
  html: null,
  text: "Guten Tag",
  attachments: [{ name: "Rechnung.pdf", size_bytes: 2048 }],
};

function show(content: EmailContent | Error) {
  const answer = vi.mocked(apiClient.getDocumentEmail);
  if (content instanceof Error) answer.mockRejectedValue(content);
  else answer.mockResolvedValue(content);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <EmailPreview documentId="doc-1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe("EmailPreview", () => {
  it("shows headers, attachments and plain text", async () => {
    show(email);
    expect(await screen.findByRole("heading", { name: "Ihre Rechnung" })).toBeInTheDocument();
    expect(screen.getByText("Swisscom <rechnung@swisscom.example>")).toBeInTheDocument();
    expect(screen.queryByText("Cc")).not.toBeInTheDocument();
    expect(screen.getByText("Rechnung.pdf")).toBeInTheDocument();
    expect(screen.getByText("Guten Tag")).toBeInTheDocument();
  });

  it("shows HTML only in a frame that can neither run scripts nor reach the app", async () => {
    show({ ...email, html: '<p>Hi</p><img src="https://t.example/a.gif">' });
    const frame = await screen.findByTitle("Email body");
    const sandbox = frame.getAttribute("sandbox");
    expect(sandbox).not.toBeNull();
    expect(sandbox).not.toMatch(/allow-scripts|allow-same-origin|allow-top-navigation/);
    expect(frame.getAttribute("srcdoc")).toContain("<p>Hi</p>");
    expect(screen.getByText(/pictures from the internet are not loaded/i)).toBeInTheDocument();
  });

  it("says why an email can't be shown", async () => {
    show(new Error("This email couldn't be read: it is damaged."));
    expect(await screen.findByText(/it is damaged/)).toBeInTheDocument();
  });
});
