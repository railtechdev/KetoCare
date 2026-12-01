import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import "../../lib/i18n";
import { api } from "../../lib/api";
import { ClinicMessagesButton } from "./ClinicMessagesButton";
import { ClinicMessagesScreen } from "./ClinicMessagesScreen";
import { NewsSettingsBlock } from "./NewsSettingsBlock";
import type { ClinicMessages } from "./useClinicMessages";

vi.mock("../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api")>();
  return {
    ...actual,
    api: { GET: vi.fn(), POST: vi.fn(), PUT: vi.fn(), DELETE: vi.fn() },
  };
});

const MESSAGES: ClinicMessages = {
  unread: 1,
  items: [
    {
      id: "m2",
      kind: "important",
      text: "Мы сменили бота. Нажмите кнопку и «Старт».",
      button_url: "https://t.me/ketocare_new_bot",
      button_label: "Открыть нового бота",
      sent_at: "2026-12-01T05:00:00Z",
      unread: true,
    },
    {
      id: "m1",
      kind: "news",
      text: "Новый раздел рецептов.",
      button_url: null,
      button_label: null,
      sent_at: "2026-11-20T05:00:00Z",
      unread: false,
    },
  ],
};

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function serve(messages: ClinicMessages, news = true) {
  (api.GET as Mock).mockImplementation(async (path: string) => ({
    data: path.endsWith("/notifications") ? { news } : messages,
    response: { status: 200 },
  }));
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ClinicMessagesButton", () => {
  it("shows how many are new", async () => {
    serve({ ...MESSAGES, unread: 2 });
    const onOpen = vi.fn();
    render(<ClinicMessagesButton onOpen={onOpen} />, { wrapper });
    const button = await screen.findByRole("button", {
      name: "Сообщения клиники, новых: 2",
    });
    expect(button).toHaveTextContent("2");
    await userEvent.setup().click(button);
    expect(onOpen).toHaveBeenCalled();
  });

  it("is not there until the clinic has written", async () => {
    serve({ unread: 0, items: [] });
    const { container } = render(<ClinicMessagesButton onOpen={vi.fn()} />, {
      wrapper,
    });
    await waitFor(() => expect(api.GET).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});

describe("ClinicMessagesScreen", () => {
  it("lists messages, keeps new ones marked here and marks them read", async () => {
    serve(MESSAGES);
    (api.POST as Mock).mockResolvedValue({
      data: {
        unread: 0,
        items: MESSAGES.items.map((item) => ({ ...item, unread: false })),
      },
      response: { status: 200 },
    });
    render(<ClinicMessagesScreen onClose={vi.fn()} />, { wrapper });

    expect(
      await screen.findByText("Мы сменили бота. Нажмите кнопку и «Старт»."),
    ).toBeInTheDocument();
    expect(screen.getByText("Новый раздел рецептов.")).toBeInTheDocument();
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith(
        "/api/v1/users/me/announcements/seen",
      ),
    );
    // Marked on the server, still shown as new on this screen.
    expect(screen.getAllByText("Новое")).toHaveLength(1);
    expect(screen.getByText("Новости")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Открыть нового бота" }),
    ).toBeInTheDocument();
  });

  it("does not mark anything when nothing is new", async () => {
    serve({
      unread: 0,
      items: MESSAGES.items.map((item) => ({ ...item, unread: false })),
    });
    render(<ClinicMessagesScreen onClose={vi.fn()} />, { wrapper });
    await screen.findByText("Новый раздел рецептов.");
    expect(api.POST).not.toHaveBeenCalled();
    expect(screen.queryByText("Новое")).not.toBeInTheDocument();
  });

  it("says so when the clinic has not written yet", async () => {
    serve({ unread: 0, items: [] });
    render(<ClinicMessagesScreen onClose={vi.fn()} />, { wrapper });
    expect(
      await screen.findByText("Клиника ещё ничего не писала"),
    ).toBeInTheDocument();
  });
});

describe("NewsSettingsBlock", () => {
  it("turns news off; important messages stay", async () => {
    serve(MESSAGES, true);
    (api.PUT as Mock).mockResolvedValue({
      data: { news: false },
      response: { status: 200 },
    });
    render(<NewsSettingsBlock />, { wrapper });
    const toggle = await screen.findByRole("switch", {
      name: "Новости клиники в Telegram",
    });
    expect(toggle).toBeChecked();
    expect(screen.getByText(/Важные сообщения/)).toBeInTheDocument();

    await userEvent.setup().click(toggle);
    await waitFor(() =>
      expect(api.PUT).toHaveBeenCalledWith("/api/v1/users/me/notifications", {
        body: { news: false },
      }),
    );
    await waitFor(() => expect(toggle).not.toBeChecked());
  });
});
