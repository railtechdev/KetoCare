import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { api } from "../../lib/api";
import i18n from "../../lib/i18n";
import adminRu from "../../locales/ru/admin.json";
import { AnnouncementsPanel } from "./AnnouncementsPanel";
import type {
  Announcement,
  AnnouncementAudience,
  AnnouncementCheck,
} from "./useAnnouncements";

vi.mock("../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api")>();
  return {
    ...actual,
    api: { GET: vi.fn(), PUT: vi.fn(), POST: vi.fn(), DELETE: vi.fn() },
  };
});

i18n.addResourceBundle("ru", "admin", adminRu, true, true);

const AUDIENCE: AnnouncementAudience = {
  total: 23,
  ru: 15,
  uz: 8,
  bot_connected: true,
  sending: false,
  next_allowed_at: null,
};

const SENT: Announcement = {
  id: "a1",
  created_at: "2026-11-30T10:00:00Z",
  created_by_name: "Админ Тестовый",
  text_ru: "Мы сменили бота.",
  text_uz: "Botni almashtirdik.",
  button_url: "https://t.me/ketocare_new_bot",
  button_label_ru: "Открыть",
  button_label_uz: "Ochish",
  status: "done",
  finished_at: "2026-11-30T10:01:00Z",
  stop_reason: null,
  counts: {
    total: 23,
    pending: 0,
    delivered: 21,
    blocked: 2,
    failed: 0,
    skipped: 0,
  },
};

function checkResult(warnings: AnnouncementCheck["warnings"] = []) {
  return {
    audience: AUDIENCE,
    warnings,
    preview_ru: "📢 Сообщение от клиники\n\nМы сменили бота.",
    preview_uz: "📢 Klinikadan xabar\n\nBotni almashtirdik.",
  } satisfies AnnouncementCheck;
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function serve(
  audience: AnnouncementAudience = AUDIENCE,
  items: Announcement[] = [],
) {
  (api.GET as Mock).mockImplementation((path: string) =>
    Promise.resolve({
      data: path.endsWith("/audience")
        ? audience
        : { items, total: items.length },
    }),
  );
}

async function fillAndSubmit(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    await screen.findByRole("button", { name: "Новое объявление" }),
  );
  await user.type(screen.getByLabelText("На русском"), "Мы сменили бота.");
  await user.type(
    screen.getByLabelText("На узбекском (латиницей)"),
    "Botni almashtirdik.",
  );
  await user.click(
    screen.getByRole("button", { name: "Проверить и отправить" }),
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("AnnouncementsPanel", () => {
  it("says how many families get it and in which language", async () => {
    serve();
    render(<AnnouncementsPanel />, { wrapper });
    expect(
      await screen.findByText("Получат 23 — на русском 15, на узбекском 8."),
    ).toBeInTheDocument();
  });

  it("does not let an announcement go without a bot", async () => {
    serve({ ...AUDIENCE, bot_connected: false });
    render(<AnnouncementsPanel />, { wrapper });
    expect(
      await screen.findByText("Telegram-бот не подключён"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Новое объявление" }),
    ).toBeDisabled();
  });

  it("shows what was sent and how far it got, without recipients", async () => {
    serve(AUDIENCE, [SENT]);
    render(<AnnouncementsPanel />, { wrapper });
    expect(await screen.findByText(/Доставлено 21 из 23/)).toBeInTheDocument();
    expect(screen.getByText(/заблокировали бота: 2/)).toBeInTheDocument();
    expect(screen.getByText("Отправлено")).toBeInTheDocument();
  });

  it("stops an announcement still going out", async () => {
    const sending: Announcement = {
      ...SENT,
      status: "sending",
      finished_at: null,
      counts: { ...SENT.counts, pending: 10, delivered: 11, blocked: 2 },
    };
    serve({ ...AUDIENCE, sending: true }, [sending]);
    (api.POST as Mock).mockResolvedValue({
      data: { ...sending, status: "stopped", stop_reason: "admin" },
    });
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });

    await user.click(
      await screen.findByRole("button", { name: "Остановить отправку" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Остановить отправку" }),
    );
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith(
        "/api/v1/admin/announcements/{announcement_id}/stop",
        { params: { path: { announcement_id: "a1" } } },
      ),
    );
  });

  it("says why Telegram stopped an announcement", async () => {
    serve(AUDIENCE, [
      {
        ...SENT,
        status: "stopped",
        stop_reason: "Bad Request: BUTTON_URL_INVALID",
        counts: { ...SENT.counts, delivered: 0, blocked: 0, pending: 23 },
      },
    ]);
    render(<AnnouncementsPanel />, { wrapper });
    expect(
      await screen.findByText(/Telegram не принял сообщение/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/не отправлено после остановки: 23/),
    ).toBeInTheDocument();
  });

  it("asks for the Uzbek text when Uzbek families exist", async () => {
    serve();
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await user.click(
      await screen.findByRole("button", { name: "Новое объявление" }),
    );
    await user.type(screen.getByLabelText("На русском"), "Мы сменили бота.");
    await user.click(
      screen.getByRole("button", { name: "Проверить и отправить" }),
    );

    expect(
      (await screen.findAllByText(/Напишите текст и на узбекском/)).length,
    ).toBeGreaterThan(0);
    expect(api.POST).not.toHaveBeenCalled();
  });

  it("checks, shows the message as the chat will and sends on confirm", async () => {
    serve();
    (api.POST as Mock).mockImplementation((path: string) =>
      Promise.resolve({
        data: path.endsWith("/check") ? checkResult() : SENT,
      }),
    );
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await fillAndSubmit(user);

    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText(/Получат 23 — на русском 15, на узбекском 8/),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/Klinikadan xabar/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Отправить" }));

    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/api/v1/admin/announcements", {
        body: {
          text_ru: "Мы сменили бота.",
          text_uz: "Botni almashtirdik.",
          button_url: null,
          button_label_ru: null,
          button_label_uz: null,
          acknowledged_warnings: false,
        },
      }),
    );
  });

  it("wants a yes before medical-looking wording goes out", async () => {
    serve();
    (api.POST as Mock).mockImplementation((path: string) =>
      Promise.resolve({
        data: path.endsWith("/check") ? checkResult(["dosing"]) : SENT,
      }),
    );
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await fillAndSubmit(user);

    expect(
      await screen.findByText("Текст похож на медицинский совет"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    await user.click(
      screen.getByRole("checkbox", {
        name: "Я проверил(а): это не совет о лечении, отправить",
      }),
    );
    await user.click(
      screen.getByRole("button", { name: "Проверить и отправить" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Отправить" }));

    await waitFor(() =>
      expect(api.POST).toHaveBeenLastCalledWith(
        "/api/v1/admin/announcements",
        expect.objectContaining({
          body: expect.objectContaining({ acknowledged_warnings: true }),
        }),
      ),
    );
  });
});
