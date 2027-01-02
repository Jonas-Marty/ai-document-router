import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api/errors";
import { DocumentActions } from "./DocumentActions";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    getDocumentContentUrl: (id: string) => `/api/v1/documents/${id}/content`,
    getLocalOpenUrl: vi.fn(),
  },
}));
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

import { toast } from "sonner";
import { apiClient } from "@/services/api/client";

const NEXTCLOUD_URL = "https://cloud.example.com/f/42";

function show(nextcloudUrl: string | null, canOpenLocally = true) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DocumentActions
        documentId="doc-1"
        filename="scan.pdf"
        nextcloudUrl={nextcloudUrl}
        canOpenLocally={canOpenLocally}
      />
    </QueryClientProvider>,
  );
}

const openLocallyButton = () => screen.queryByRole("button", { name: "Open on this computer" });

beforeEach(() => vi.stubGlobal("open", vi.fn()));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("DocumentActions", () => {
  it("downloads the file and links its page in Nextcloud", () => {
    show(NEXTCLOUD_URL);
    const download = screen.getByRole("link", { name: "Download" });
    expect(download).toHaveAttribute("href", "/api/v1/documents/doc-1/content");
    expect(download).toHaveAttribute("download", "scan.pdf");
    const nextcloud = screen.getByRole("link", { name: "Open in Nextcloud" });
    expect(nextcloud).toHaveAttribute("href", NEXTCLOUD_URL);
    expect(nextcloud).toHaveAttribute("target", "_blank");
  });

  it("offers only the download without a page in Nextcloud", () => {
    show(null);
    expect(screen.getByRole("link", { name: "Download" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open in Nextcloud" })).not.toBeInTheDocument();
    expect(openLocallyButton()).not.toBeInTheDocument();
  });

  it("does not offer the computer's copy where there is no desktop client", () => {
    show(NEXTCLOUD_URL, false);
    expect(openLocallyButton()).not.toBeInTheDocument();
  });

  it("hands a fresh link to the desktop client", async () => {
    vi.mocked(apiClient.getLocalOpenUrl).mockResolvedValue({ url: "nc://open/x?token=t" });
    show(NEXTCLOUD_URL);
    await userEvent.click(screen.getByRole("button", { name: "Open on this computer" }));
    await waitFor(() => expect(window.open).toHaveBeenCalledWith("nc://open/x?token=t", "_self"));
    expect(apiClient.getLocalOpenUrl).toHaveBeenCalledWith("doc-1");
  });

  it("says why when Nextcloud gives no link", async () => {
    vi.mocked(apiClient.getLocalOpenUrl).mockRejectedValue(
      new ApiError("not_found", "This file is no longer in Nextcloud.", 404),
    );
    show(NEXTCLOUD_URL);
    await userEvent.click(screen.getByRole("button", { name: "Open on this computer" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("This file is no longer in Nextcloud."),
    );
    expect(window.open).not.toHaveBeenCalled();
  });
});
