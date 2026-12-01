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
  kind: "important",
  audience: "families",
  opted_out: 0,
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
  kind: "important",
  audience: "families",
  status: "done",
  scheduled_for: null,
  started_at: "2026-11-30T10:00:00Z",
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
          kind: "important",
          audience: "families",
          scheduled_for: null,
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

  it("schedules news for later and says when it goes", async () => {
    serve();
    (api.POST as Mock).mockImplementation((path: string) =>
      Promise.resolve({
        data: path.endsWith("/check") ? checkResult() : SENT,
      }),
    );
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await user.click(
      await screen.findByRole("button", { name: "Новое объявление" }),
    );
    await user.click(screen.getByRole("radio", { name: "Новости" }));
    expect(
      screen.getByText(/Не получат семьи, отключившие новости/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Запланировать" }));
    const at = screen.getByLabelText("Дата и время отправки");
    await user.clear(at);
    await user.type(at, "2030-01-15T10:30");
    await user.type(screen.getByLabelText("На русском"), "Новый раздел.");
    await user.type(
      screen.getByLabelText("На узбекском (латиницей)"),
      "Yangi bo‘lim.",
    );
    await user.click(
      screen.getByRole("button", { name: "Проверить и отправить" }),
    );

    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText("Запланировать объявление?"),
    ).toBeInTheDocument();
    await user.click(
      within(dialog).getByRole("button", { name: "Запланировать" }),
    );
    await waitFor(() =>
      expect(api.POST).toHaveBeenLastCalledWith(
        "/api/v1/admin/announcements",
        expect.objectContaining({
          body: expect.objectContaining({
            kind: "news",
            scheduled_for: new Date("2030-01-15T10:30").toISOString(),
          }),
        }),
      ),
    );
  });

  it("refuses a time in the past before asking the server", async () => {
    serve();
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await user.click(
      await screen.findByRole("button", { name: "Новое объявление" }),
    );
    await user.click(screen.getByRole("radio", { name: "Запланировать" }));
    const at = screen.getByLabelText("Дата и время отправки");
    await user.clear(at);
    await user.type(at, "2020-01-15T10:30");
    await user.type(screen.getByLabelText("На русском"), "Текст.");
    await user.type(screen.getByLabelText("На узбекском (латиницей)"), "Matn.");
    await user.click(
      screen.getByRole("button", { name: "Проверить и отправить" }),
    );
    expect(
      (await screen.findAllByText("Укажите дату и время в будущем.")).length,
    ).toBeGreaterThan(0);
    expect(api.POST).not.toHaveBeenCalled();
  });

  it("cancels a scheduled announcement", async () => {
    const scheduled: Announcement = {
      ...SENT,
      kind: "news",
      status: "scheduled",
      scheduled_for: "2030-01-15T05:30:00Z",
      started_at: null,
      finished_at: null,
      counts: { ...SENT.counts, total: 0, delivered: 0, blocked: 0 },
    };
    serve(AUDIENCE, [scheduled]);
    (api.POST as Mock).mockResolvedValue({
      data: { ...scheduled, status: "cancelled" },
    });
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });

    expect(await screen.findByText(/Уйдёт .* тем семьям/)).toBeInTheDocument();
    expect(screen.queryByText(/Доставлено/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Отменить" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Отменить объявление" }),
    );
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith(
        "/api/v1/admin/announcements/{announcement_id}/stop",
        { params: { path: { announcement_id: "a1" } } },
      ),
    );
  });

  it("shows how many families turned news off", async () => {
    (api.GET as Mock).mockImplementation(
      (path: string, init?: { params?: { query?: { kind?: string } } }) =>
        Promise.resolve({
          data: path.endsWith("/audience")
            ? init?.params?.query?.kind === "news"
              ? { ...AUDIENCE, kind: "news", total: 20, opted_out: 3 }
              : AUDIENCE
            : { items: [], total: 0 },
        }),
    );
    render(<AnnouncementsPanel />, { wrapper });
    expect(
      await screen.findByText(/Новости отключили: 3\./),
    ).toBeInTheDocument();
  });

  it("shows a banner to staff in Russian only", async () => {
    serve();
    (api.POST as Mock).mockImplementation((path: string) =>
      Promise.resolve({
        data: path.endsWith("/check")
          ? { ...checkResult(), preview_uz: null }
          : { ...SENT, audience: "staff" },
      }),
    );
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await user.click(
      await screen.findByRole("button", { name: "Новое объявление" }),
    );
    await user.click(screen.getByRole("radio", { name: "Персоналу" }));
    expect(
      screen.queryByLabelText("На узбекском (латиницей)"),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Новости" })).toBeNull();
    await user.type(screen.getByLabelText("На русском"), "Новый раздел.");
    await user.click(
      screen.getByRole("button", { name: "Проверить и отправить" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText("Показать объявление персоналу?"),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Показать" }));
    await waitFor(() =>
      expect(api.POST).toHaveBeenLastCalledWith(
        "/api/v1/admin/announcements",
        expect.objectContaining({
          body: expect.objectContaining({
            audience: "staff",
            kind: "important",
            text_uz: null,
          }),
        }),
      ),
    );
  });

  it("drafts the Uzbek text into the field and says to check it", async () => {
    serve();
    (api.POST as Mock).mockImplementation((path: string) =>
      Promise.resolve({
        data: path.endsWith("/translate")
          ? {
              text_uz: "Botni almashtirdik.",
              button_label_uz: null,
              warnings: ["links_differ"],
              ai_job_id: null,
            }
          : checkResult(),
      }),
    );
    const user = userEvent.setup();
    render(<AnnouncementsPanel />, { wrapper });
    await user.click(
      await screen.findByRole("button", { name: "Новое объявление" }),
    );
    await user.type(screen.getByLabelText("На русском"), "Мы сменили бота.");
    await user.click(
      screen.getByRole("button", { name: "Черновик на узбекском" }),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("На узбекском (латиницей)")).toHaveValue(
        "Botni almashtirdik.",
      ),
    );
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/admin/announcements/translate",
      { body: { text_ru: "Мы сменили бота.", button_label_ru: null } },
    );
    expect(
      screen.getByText(/Ссылки в переводе не совпадают/),
    ).toBeInTheDocument();
  });
});
