import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { api } from "../../lib/api";
import i18n from "../../lib/i18n";
import adminRu from "../../locales/ru/admin.json";
import { TelegramBotPanel } from "./TelegramBotPanel";
import type { TelegramBot } from "./useTelegramBot";

vi.mock("../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api")>();
  return {
    ...actual,
    api: { GET: vi.fn(), PUT: vi.fn(), POST: vi.fn(), DELETE: vi.fn() },
  };
});

i18n.addResourceBundle("ru", "admin", adminRu, true, true);

const TOKEN = "123456789:" + "A".repeat(35);

const NONE: TelegramBot = {
  source: null,
  username: null,
  stored: false,
  stored_unreadable: false,
  hint: null,
  updated_at: null,
  updated_by_name: null,
  env_configured: false,
};

const FROM_ENV: TelegramBot = {
  ...NONE,
  source: "env",
  username: "beta_ketocare_bot",
  env_configured: true,
};

const FROM_CABINET: TelegramBot = {
  ...FROM_ENV,
  source: "admin",
  username: "ketocare_new_bot",
  stored: true,
  hint: "…AAAA",
  updated_at: "2026-11-30T10:00:00Z",
  updated_by_name: "Админ Тестовый",
};

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function serve(bot: TelegramBot) {
  (api.GET as Mock).mockResolvedValue({ data: bot });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("TelegramBotPanel", () => {
  it("says what stops working while there is no bot", async () => {
    serve(NONE);
    render(<TelegramBotPanel />, { wrapper });

    expect(await screen.findByText("Бот не подключён")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Подключить бота" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Убрать из кабинета" }),
    ).not.toBeInTheDocument();
  });

  it("names the bot and where its token lives", async () => {
    serve(FROM_CABINET);
    render(<TelegramBotPanel />, { wrapper });

    const link = await screen.findByRole("link", { name: "@ketocare_new_bot" });
    expect(link).toHaveAttribute("href", "https://t.me/ketocare_new_bot");
    expect(
      screen.getByText("введён в кабинете, заканчивается на …AAAA"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Админ Тестовый/)).toBeInTheDocument();
  });

  it("offers to move a server token into the cabinet", async () => {
    serve(FROM_ENV);
    render(<TelegramBotPanel />, { wrapper });

    expect(
      await screen.findByText("задан при установке системы"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Введите его здесь/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Заменить бота" }),
    ).toBeInTheDocument();
  });

  it("does not send what is not a token", async () => {
    serve(NONE);
    const user = userEvent.setup();
    render(<TelegramBotPanel />, { wrapper });

    await user.click(
      await screen.findByRole("button", { name: "Подключить бота" }),
    );
    await user.type(screen.getByLabelText("Ключ от BotFather"), "hello");
    await user.click(
      screen.getByRole("button", { name: "Проверить и сохранить" }),
    );

    expect(
      (await screen.findAllByText(/Вставьте ключ целиком/)).length,
    ).toBeGreaterThan(0);
    expect(api.PUT).not.toHaveBeenCalled();
  });

  it("saves the token and shows the bot Telegram named", async () => {
    serve(NONE);
    (api.PUT as Mock).mockResolvedValue({ data: FROM_CABINET });
    const user = userEvent.setup();
    render(<TelegramBotPanel />, { wrapper });

    await user.click(
      await screen.findByRole("button", { name: "Подключить бота" }),
    );
    await user.type(screen.getByLabelText("Ключ от BotFather"), ` ${TOKEN} `);
    await user.click(
      screen.getByRole("button", { name: "Проверить и сохранить" }),
    );

    await waitFor(() => expect(api.PUT).toHaveBeenCalled());
    const [path, options] = (api.PUT as Mock).mock.calls[0]!;
    expect(path).toBe("/api/v1/admin/integrations/telegram");
    expect(options.body).toEqual({ token: TOKEN });
    expect(
      await screen.findByRole("link", { name: "@ketocare_new_bot" }),
    ).toBeInTheDocument();
  });

  it("warns that families must press Start in a replacement bot", async () => {
    serve(FROM_ENV);
    const user = userEvent.setup();
    render(<TelegramBotPanel />, { wrapper });

    await user.click(
      await screen.findByRole("button", { name: "Заменить бота" }),
    );

    expect(screen.getByText(/нажать «Старт» в новом боте/)).toBeInTheDocument();
  });

  it("removes the cabinet token after naming the fallback", async () => {
    serve(FROM_CABINET);
    (api.DELETE as Mock).mockResolvedValue({ data: FROM_ENV });
    const user = userEvent.setup();
    render(<TelegramBotPanel />, { wrapper });

    await user.click(
      await screen.findByRole("button", { name: "Убрать из кабинета" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText(
        "Система вернётся к ключу, записанному при установке.",
      ),
    ).toBeInTheDocument();
    await user.click(
      within(dialog).getByRole("button", { name: "Убрать из кабинета" }),
    );

    await waitFor(() => expect(api.DELETE).toHaveBeenCalled());
    expect(
      await screen.findByText("задан при установке системы"),
    ).toBeInTheDocument();
  });
});
