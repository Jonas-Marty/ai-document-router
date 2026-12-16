import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api/errors";
import type { AiEndpoint, StepLimit } from "@/services/api/types";
import { AiEndpointsSection } from "./AiEndpointsSection";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    listAiEndpoints: vi.fn(),
    createAiEndpoint: vi.fn(),
    updateAiEndpoint: vi.fn(),
    deleteAiEndpoint: vi.fn(),
    listAiModels: vi.fn(),
    listReplyLimits: vi.fn(),
    setOutputLimit: vi.fn(),
  },
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { apiClient } from "@/services/api/client";

function endpoint(overrides: Partial<AiEndpoint> = {}): AiEndpoint {
  return {
    id: "ep-1",
    name: "Workshop PC",
    base_url: "http://192.168.1.50:11434/v1",
    api_key_set: false,
    timeout_seconds: 120,
    used_by: [],
    context_limit: null,
    json_mode: "auto",
    model_prices: [],
    currency: "USD",
    ...overrides,
  };
}

function stepLimit(overrides: Partial<StepLimit> = {}): StepLimit {
  return {
    configuration_id: "c1",
    configuration_name: "Daily",
    is_default: true,
    step: "filing",
    endpoint_id: "ep-1",
    model_name: "qwen3",
    output_limit: 2048,
    context_limit: 16384,
    typical_prompt: 6000,
    calls: 10,
    ran_out: 9,
    suggested: 8192,
    ...overrides,
  };
}

function renderSection() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onDirtyChange = vi.fn();
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <AiEndpointsSection onDirtyChange={onDirtyChange} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { onDirtyChange };
}

describe("AiEndpointsSection", () => {
  beforeEach(() => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([]);
    vi.mocked(apiClient.listReplyLimits).mockResolvedValue([]);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it("lists each endpoint with whether a key is stored and which configurations use it", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([
      endpoint({ api_key_set: true, used_by: ["Daily", "Careful"] }),
      endpoint({ id: "ep-2", name: "Infomaniak", base_url: "https://api.infomaniak.com/v1" }),
    ]);
    renderSection();

    expect(await screen.findByText("Workshop PC")).toBeInTheDocument();
    expect(screen.getByText("http://192.168.1.50:11434/v1")).toBeInTheDocument();
    expect(screen.getByText("Key saved")).toBeInTheDocument();
    expect(screen.getByText("Daily")).toBeInTheDocument();
    expect(screen.getByText("Careful")).toBeInTheDocument();
    expect(screen.getByText("Infomaniak")).toBeInTheDocument();
  });

  it("adds an endpoint with the typed name, URL and key", async () => {
    const user = userEvent.setup();
    renderSection();
    await screen.findByRole("button", { name: /add endpoint/i });

    await user.click(screen.getByRole("button", { name: /add endpoint/i }));
    await user.type(screen.getByLabelText("Name"), "Workshop PC");
    await user.type(screen.getByLabelText("Endpoint URL"), "http://192.168.1.50:11434/v1");
    await user.type(screen.getByLabelText("API key"), "sk-secret-value");

    vi.mocked(apiClient.createAiEndpoint).mockResolvedValue(endpoint({ api_key_set: true }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.createAiEndpoint).toHaveBeenCalled());
    expect(vi.mocked(apiClient.createAiEndpoint).mock.calls[0]?.[0]).toEqual({
      name: "Workshop PC",
      base_url: "http://192.168.1.50:11434/v1",
      timeout_seconds: 120,
      context_limit: null,
      json_mode: "auto",
      model_prices: [],
      currency: "USD",
      api_key: "sk-secret-value",
    });
  });

  it("saves a longer reply timeout and refuses one out of range", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint()]);
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    const timeout = screen.getByLabelText("Reply timeout (seconds)");
    expect(timeout).toHaveValue(120);

    await user.clear(timeout);
    await user.type(timeout, "5");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Between 10 and 900 seconds.")).toBeInTheDocument();
    expect(apiClient.updateAiEndpoint).not.toHaveBeenCalled();

    vi.mocked(apiClient.updateAiEndpoint).mockResolvedValue(endpoint({ timeout_seconds: 300 }));
    await user.clear(timeout);
    await user.type(timeout, "300");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.updateAiEndpoint).toHaveBeenCalled());
    expect(vi.mocked(apiClient.updateAiEndpoint).mock.calls[0]?.[1]).toMatchObject({
      timeout_seconds: 300,
    });
  });

  it("saves a context limit, and blank clears it back to unknown", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint({ context_limit: 4096 })]);
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    const context = screen.getByLabelText("Context limit (tokens)");
    expect(context).toHaveValue(4096);

    await user.clear(context);
    await user.type(context, "512");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Between 1,024 and 2,000,000 tokens, or blank.")).toBeVisible();
    expect(apiClient.updateAiEndpoint).not.toHaveBeenCalled();

    await user.clear(context);
    vi.mocked(apiClient.updateAiEndpoint).mockResolvedValue(endpoint());
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.updateAiEndpoint).toHaveBeenCalled());
    expect(vi.mocked(apiClient.updateAiEndpoint).mock.calls[0]?.[1]).toMatchObject({
      context_limit: null,
    });
  });

  it("edits prices per model, a blank side sent as null", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([
      endpoint({
        model_prices: [
          { model_name: "gpt-4.1", price_input_per_million: 2, price_output_per_million: 8 },
          { model_name: "old", price_input_per_million: 1, price_output_per_million: 1 },
        ],
      }),
    ]);
    vi.mocked(apiClient.updateAiEndpoint).mockResolvedValue(endpoint());
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    expect(screen.getAllByLabelText("Model")[0]).toHaveTextContent("gpt-4.1");

    await user.click(screen.getByRole("button", { name: "Remove price 2" }));
    await user.click(screen.getByRole("button", { name: "Add a price" }));
    await user.click(
      screen.getAllByRole("button", { name: "Enter a model name manually" })[1] as HTMLElement,
    );
    await user.type(screen.getAllByLabelText("Model")[1] as HTMLElement, "gpt-4.1-mini");
    await user.type(screen.getAllByLabelText("Output")[1] as HTMLElement, "1.6");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.updateAiEndpoint).toHaveBeenCalled());
    expect(vi.mocked(apiClient.updateAiEndpoint).mock.calls[0]?.[1]).toMatchObject({
      model_prices: [
        { model_name: "gpt-4.1", price_input_per_million: 2, price_output_per_million: 8 },
        {
          model_name: "gpt-4.1-mini",
          price_input_per_million: null,
          price_output_per_million: 1.6,
        },
      ],
    });
  });

  it("offers the connection's models, fetched when the picker opens", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint()]);
    vi.mocked(apiClient.listAiModels).mockResolvedValue({ models: ["gemma3", "qwen3:8b"] });
    vi.mocked(apiClient.updateAiEndpoint).mockResolvedValue(endpoint());
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    await user.click(screen.getByRole("button", { name: "Add a price" }));
    expect(apiClient.listAiModels).not.toHaveBeenCalled();
    await user.click(screen.getByRole("combobox", { name: "Model" }));
    await user.click(await screen.findByRole("option", { name: "qwen3:8b" }));
    await user.type(screen.getByLabelText("Input"), "0.2");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.updateAiEndpoint).toHaveBeenCalled());
    expect(apiClient.listAiModels).toHaveBeenCalledWith(
      expect.objectContaining({ endpoint_id: "ep-1" }),
    );
    expect(vi.mocked(apiClient.updateAiEndpoint).mock.calls[0]?.[1]).toMatchObject({
      model_prices: [{ model_name: "qwen3:8b", price_input_per_million: 0.2 }],
    });
  });

  it.each([
    ["", "1", "Name the model."],
    ["a", "", "Enter at least one price, or remove the row."],
    ["gpt-4.1", "1", "This model already has a price."],
  ])("refuses a price row %#", async (model, output, message) => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([
      endpoint({
        model_prices: [
          { model_name: "gpt-4.1", price_input_per_million: null, price_output_per_million: 8 },
        ],
      }),
    ]);
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    await user.click(screen.getByRole("button", { name: "Add a price" }));
    await user.click(
      screen.getAllByRole("button", { name: "Enter a model name manually" })[1] as HTMLElement,
    );
    if (model) await user.type(screen.getAllByLabelText("Model")[1] as HTMLElement, model);
    if (output) await user.type(screen.getAllByLabelText("Output")[1] as HTMLElement, output);
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText(message)).toBeVisible();
    expect(apiClient.updateAiEndpoint).not.toHaveBeenCalled();
  });

  it("shows the context limit and each model's price on the list", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([
      endpoint({
        context_limit: 16384,
        model_prices: [
          {
            model_name: "gpt-4.1-mini",
            price_input_per_million: 0.4,
            price_output_per_million: 1.6,
          },
        ],
      }),
    ]);
    renderSection();

    expect(await screen.findByText(`${(16384).toLocaleString()} tokens context`)).toBeVisible();
    expect(screen.getByText("gpt-4.1-mini: USD 0.4 in · 1.6 out per 1M")).toBeVisible();
  });

  it("shows the connection's currency in the form and saves it back", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint({ currency: "CHF" })]);
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    expect(screen.getByRole("combobox", { name: "Currency" })).toHaveTextContent("CHF");
    vi.mocked(apiClient.updateAiEndpoint).mockResolvedValue(endpoint({ currency: "CHF" }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.updateAiEndpoint).toHaveBeenCalled());
    expect(vi.mocked(apiClient.updateAiEndpoint).mock.calls[0]?.[1]).toMatchObject({
      currency: "CHF",
    });
  });

  it("omits a blank key from an edit, so the stored one survives a rename", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint({ api_key_set: true })]);
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    // The key field starts empty because the API never hands the key back (CLAUDE.md rule 5),
    // so "blank" here can only mean "leave it alone" -- never "clear it".
    expect(screen.getByLabelText("API key")).toHaveValue("");
    await user.clear(screen.getByLabelText("Name"));
    await user.type(screen.getByLabelText("Name"), "Renamed");

    vi.mocked(apiClient.updateAiEndpoint).mockResolvedValue(
      endpoint({ name: "Renamed", api_key_set: true }),
    );
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(apiClient.updateAiEndpoint).toHaveBeenCalled());
    const [id, body] = vi.mocked(apiClient.updateAiEndpoint).mock.calls[0] ?? [];
    expect(id).toBe("ep-1");
    expect(body).toEqual({
      name: "Renamed",
      base_url: "http://192.168.1.50:11434/v1",
      timeout_seconds: 120,
      context_limit: null,
      json_mode: "auto",
      model_prices: [],
      currency: "USD",
    });
    expect(body).not.toHaveProperty("api_key");
  });

  it("tests the saved URL against the saved endpoint's stored key", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint({ api_key_set: true })]);
    vi.mocked(apiClient.listAiModels).mockResolvedValue({ models: ["qwen3", "llama3"] });
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    await user.click(screen.getByRole("button", { name: /test connection/i }));

    await waitFor(() => expect(apiClient.listAiModels).toHaveBeenCalled());
    expect(vi.mocked(apiClient.listAiModels).mock.calls[0]?.[0]).toEqual({
      base_url: "http://192.168.1.50:11434/v1",
      endpoint_id: "ep-1",
    });
  });

  it("asks for the key again before a new URL, so the stored one never goes there", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint({ api_key_set: true })]);
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Edit Workshop PC" }));
    const url = screen.getByLabelText("Endpoint URL");
    await user.clear(url);
    await user.type(url, "http://192.168.1.51:11434/v1");
    await user.click(screen.getByRole("button", { name: /test connection/i }));
    expect(
      await screen.findByText("Enter the API key again for a different endpoint URL."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(apiClient.listAiModels).not.toHaveBeenCalled();
    expect(apiClient.updateAiEndpoint).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("API key"), "new-key");
    await user.click(screen.getByRole("button", { name: /test connection/i }));
    await waitFor(() => expect(apiClient.listAiModels).toHaveBeenCalled());
    expect(vi.mocked(apiClient.listAiModels).mock.calls[0]?.[0]).toEqual({
      base_url: "http://192.168.1.51:11434/v1",
      api_key: "new-key",
      endpoint_id: "ep-1",
    });
  });

  it("refuses to save a URL with no scheme, without calling the API", async () => {
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: /add endpoint/i }));
    await user.type(screen.getByLabelText("Name"), "Workshop PC");
    await user.type(screen.getByLabelText("Endpoint URL"), "192.168.1.50:11434");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Must start with http:// or https://.")).toBeInTheDocument();
    expect(apiClient.createAiEndpoint).not.toHaveBeenCalled();
  });

  it("confirms before removing, and surfaces the backend's refusal when a configuration still uses it", async () => {
    vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([endpoint({ used_by: ["Daily"] })]);
    vi.mocked(apiClient.deleteAiEndpoint).mockRejectedValue(
      new ApiError(
        "validation_error",
        "'Workshop PC' is still used by the configuration 'Daily'. Change or delete that first.",
        422,
      ),
    );
    const { toast } = await import("sonner");
    const user = userEvent.setup();
    renderSection();

    await user.click(await screen.findByRole("button", { name: "Remove Workshop PC" }));
    expect(apiClient.deleteAiEndpoint).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Remove" }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "'Workshop PC' is still used by the configuration 'Daily'. Change or delete that first.",
      ),
    );
    expect(screen.getByText("Workshop PC")).toBeInTheDocument();
  });

  it("reports an open form as unsaved work so the navigation guard arms", async () => {
    const user = userEvent.setup();
    const { onDirtyChange } = renderSection();
    await screen.findByRole("button", { name: /add endpoint/i });

    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    await user.click(screen.getByRole("button", { name: /add endpoint/i }));
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  });

  describe("reply limits", () => {
    beforeEach(() => {
      vi.mocked(apiClient.listAiEndpoints).mockResolvedValue([
        endpoint({ context_limit: 16384 }),
        endpoint({ id: "ep-2", name: "Infomaniak" }),
      ]);
    });

    it("draws each step's output limit inside its own connection's window", async () => {
      vi.mocked(apiClient.listReplyLimits).mockResolvedValue([
        stepLimit({ ran_out: 0, suggested: null }),
        stepLimit({
          configuration_id: "c2",
          configuration_name: "Elsewhere",
          endpoint_id: "ep-2",
          ran_out: 0,
          suggested: null,
        }),
      ]);
      renderSection();

      expect(await screen.findAllByText("≈6,000 prompt · 2,048 output · 8,336 free")).toHaveLength(
        2,
      );
      expect(screen.getAllByText("Context limit 16,384")).toHaveLength(2);
      expect(screen.getByRole("link", { name: "Daily" })).toHaveAttribute(
        "href",
        "/lab/configurations/c1",
      );
      expect(screen.queryByRole("button", { name: /Raise to/ })).toBeNull();
    });

    it("shows an output limit past the window as never sent", async () => {
      vi.mocked(apiClient.listReplyLimits).mockResolvedValue([
        stepLimit({ output_limit: 16000, ran_out: 0, suggested: null }),
      ]);
      renderSection();

      expect(
        await screen.findByText(
          "≈6,000 prompt · 10,384 of 16,000 output sent · 5,616 beyond the window",
        ),
      ).toBeVisible();
      expect(screen.getByText(/replies get about 10,384 here/)).toBeVisible();
    });

    it("raises a step that keeps running out to the suggested limit in one click", async () => {
      vi.mocked(apiClient.listReplyLimits).mockResolvedValue([stepLimit()]);
      vi.mocked(apiClient.setOutputLimit).mockResolvedValue(
        {} as Awaited<ReturnType<typeof apiClient.setOutputLimit>>,
      );
      const user = userEvent.setup();
      renderSection();

      expect(await screen.findByText(/9 replies in the last 7 days used all 2,048/)).toBeVisible();
      expect(screen.getByText(/so up to 10,384 fits/)).toBeVisible();
      await user.click(screen.getByRole("button", { name: "Raise to 8,192" }));

      await waitFor(() =>
        expect(apiClient.setOutputLimit).toHaveBeenCalledWith("c1", "filing", 8192),
      );
      // Refetched, so the row shows the new limit rather than the stale suggestion.
      await waitFor(() => expect(apiClient.listReplyLimits).toHaveBeenCalledTimes(2));
    });

    it("asks for the context limit when the connection has none", async () => {
      vi.mocked(apiClient.listReplyLimits).mockResolvedValue([
        stepLimit({ endpoint_id: "ep-2", context_limit: null, suggested: null, ran_out: 0 }),
      ]);
      renderSection();

      expect(await screen.findByText(/Set this connection's context limit/)).toBeVisible();
      expect(screen.queryByText(/Context limit 16,384/)).toBeNull();
    });
  });
});
