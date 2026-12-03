import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Settings } from "@/services/api/types";
import { DisplaySection } from "./DisplaySection";

vi.mock("@/services/api/client", () => ({
  apiClient: { updateSettings: vi.fn() },
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { apiClient } from "@/services/api/client";

const SETTINGS: Settings = {
  allowed_root_folders: ["/Documents"],
  trash_folder_path: "/Trash",
  watch_folder_path: "/Scans/Inbox",
  filename_pattern: null,
  filename_pattern_hint: null,
  store_ocr_text: true,
  proposal_batch_size: 10,
  auto_analyse: true,
  date_format: "yyyy-MM-dd",
};

function renderSection() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <DisplaySection settings={SETTINGS} onDirtyChange={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe("DisplaySection", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("saves a typed date format", async () => {
    vi.mocked(apiClient.updateSettings).mockImplementation(async (body) => body);
    const user = userEvent.setup();
    renderSection();
    const field = screen.getByLabelText("Date format");

    await user.clear(field);
    await user.type(field, "yyyy.MM.dd");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(apiClient.updateSettings).toHaveBeenCalledWith({
        ...SETTINGS,
        date_format: "yyyy.MM.dd",
      }),
    );
  });

  it("keeps Save off while the format cannot be used, and says why", async () => {
    const user = userEvent.setup();
    renderSection();
    const field = screen.getByLabelText("Date format");

    await user.clear(field);
    await user.type(field, "yyyy.MM");

    expect(await screen.findByText(/needs a day/)).toBeInTheDocument();
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("offers common formats in a menu", async () => {
    vi.mocked(apiClient.updateSettings).mockImplementation(async (body) => body);
    const user = userEvent.setup();
    renderSection();

    await user.click(screen.getByRole("button", { name: "Common date formats" }));
    await user.click(await screen.findByRole("menuitem", { name: /dd\.MM\.yyyy/ }));

    expect(screen.getByLabelText("Date format")).toHaveValue("dd.MM.yyyy");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(apiClient.updateSettings).toHaveBeenCalledWith({
        ...SETTINGS,
        date_format: "dd.MM.yyyy",
      }),
    );
  });
});
