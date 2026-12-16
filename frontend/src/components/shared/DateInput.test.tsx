import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DateInput } from "./DateInput";

vi.mock("@/services/api/client", () => ({
  apiClient: { getSettings: vi.fn() },
}));

import { apiClient } from "@/services/api/client";

let latest = "";

function Harness() {
  const [value, setValue] = useState("");
  latest = value;
  return (
    <>
      <DateInput id="date" value={value} onChange={setValue} />
      <button type="button">elsewhere</button>
    </>
  );
}

async function renderInput() {
  vi.mocked(apiClient.getSettings).mockResolvedValue({
    allowed_root_folders: [],
    trash_folder_path: "",
    watch_folder_path: "",
    filename_pattern: null,
    filename_pattern_hint: null,
    store_ocr_text: true,
    proposal_batch_size: 10,
    auto_analyse: true,
    date_format: "dd.MM.yyyy",
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Harness />
    </QueryClientProvider>,
  );
  const input = screen.getByRole("textbox");
  await waitFor(() => expect(input).toHaveAttribute("placeholder", "dd.MM.yyyy"));
  return input;
}

afterEach(() => {
  vi.clearAllMocks();
  latest = "";
});

describe("DateInput", () => {
  it.each([
    ["5.3.26", "05.03.2026"],
    ["5.3.2026", "05.03.2026"],
    ["31.12.26", "31.12.2026"],
  ])("reads %j and shows it as %j on leaving the field", async (typed, shown) => {
    const user = userEvent.setup();
    const input = await renderInput();
    await user.type(input, typed);
    expect(input).toHaveValue(typed);
    await user.click(screen.getByRole("button", { name: "elsewhere" }));
    expect(input).toHaveValue(shown);
    expect(input).not.toHaveAttribute("aria-invalid");
  });

  it("keeps an unreadable date as typed and marks it invalid", async () => {
    const user = userEvent.setup();
    const input = await renderInput();
    await user.type(input, "31.2.26");
    await user.click(screen.getByRole("button", { name: "elsewhere" }));
    expect(input).toHaveValue("31.2.26");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(latest).toBe("31.2.26");
  });
});
