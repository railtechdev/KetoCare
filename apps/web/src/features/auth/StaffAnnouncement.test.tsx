import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { api } from "../../lib/api";
import i18n from "../../lib/i18n";
import authRu from "../../locales/ru/auth.json";
import { StaffAnnouncement } from "./StaffAnnouncement";

vi.mock("../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api")>();
  return {
    ...actual,
    api: { GET: vi.fn(), PUT: vi.fn(), POST: vi.fn(), DELETE: vi.fn() },
  };
});

i18n.addResourceBundle("ru", "auth", authRu, true, true);

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const BANNER = {
  id: "b1",
  text: "С понедельника новый раздел «Объявления».",
  button_url: "https://t.me/ketocare_news",
  button_label: "Канал клиники",
  sent_at: "2026-12-01T05:00:00Z",
  author_name: "Админ Тестовый",
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe("StaffAnnouncement", () => {
  it("shows the newest announcement and closes it on the server", async () => {
    (api.GET as Mock).mockResolvedValue({ data: { banner: BANNER } });
    (api.POST as Mock).mockResolvedValue({ data: { banner: null } });
    const user = userEvent.setup();
    render(<StaffAnnouncement />, { wrapper });

    expect(
      await screen.findByText("С понедельника новый раздел «Объявления»."),
    ).toBeInTheDocument();
    expect(screen.getByText("Написал(а): Админ Тестовый")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Канал клиники" });
    expect(link).toHaveAttribute("target", "_blank");

    await user.click(
      screen.getByRole("button", { name: "Прочитано, закрыть" }),
    );
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/users/me/staff-announcement/seen",
    );
    await waitFor(() =>
      expect(
        screen.queryByText("С понедельника новый раздел «Объявления»."),
      ).not.toBeInTheDocument(),
    );
  });

  it("is silent when there is nothing to show", async () => {
    (api.GET as Mock).mockResolvedValue({ data: { banner: null } });
    const { container } = render(<StaffAnnouncement />, { wrapper });
    await waitFor(() => expect(api.GET).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
