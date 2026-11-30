import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { components } from "@ketocare/api-client";

import { api } from "../../lib/api";

export type TelegramBot = components["schemas"]["TelegramBotView"];

const KEY = ["admin", "telegram-bot"] as const;

/** «Интеграции → Telegram-бот» (ADR-0096): какой бот подключён и откуда токен. */
export function useTelegramBot() {
  return useQuery({
    queryKey: KEY,
    queryFn: async (): Promise<TelegramBot> => {
      const { data, error } = await api.GET(
        "/api/v1/admin/integrations/telegram",
      );
      if (error || !data) throw error ?? new Error("Empty Telegram bot");
      return data;
    },
  });
}

/** Ответ правки — раздел целиком: он и становится состоянием экрана. */
function useBotMutation<Input>(
  request: (input: Input) => Promise<TelegramBot>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSuccess: (bot) => queryClient.setQueryData(KEY, bot),
  });
}

export function useReplaceTelegramBot() {
  return useBotMutation(async (token: string) => {
    const { data, error } = await api.PUT(
      "/api/v1/admin/integrations/telegram",
      { body: { token } },
    );
    if (error || !data) throw error ?? new Error("Empty Telegram bot");
    return data;
  });
}

export function useRemoveTelegramBot() {
  return useBotMutation(async () => {
    const { data, error } = await api.DELETE(
      "/api/v1/admin/integrations/telegram",
    );
    if (error || !data) throw error ?? new Error("Empty Telegram bot");
    return data;
  });
}
