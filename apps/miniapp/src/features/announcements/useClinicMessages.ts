import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { components } from "@ketocare/api-client";

import { api } from "../../lib/api";

export type ClinicMessages = components["schemas"]["FamilyAnnouncements"];
export type ClinicMessage = components["schemas"]["FamilyAnnouncement"];
export type NotificationSettings =
  components["schemas"]["NotificationSettings"];

const MESSAGES_KEY = ["me", "announcements"] as const;
const NOTIFICATIONS_KEY = ["me", "notifications"] as const;

/**
 * Сообщения клиники семье (ADR-0097, этап 2) — на языке человека, новые
 * первыми. Сообщение в чате теряется при смене бота и тонет среди
 * напоминаний; здесь оно остаётся на полгода.
 */
export function useClinicMessages() {
  return useQuery({
    queryKey: MESSAGES_KEY,
    staleTime: 60_000,
    queryFn: async (): Promise<ClinicMessages> => {
      const { data, error } = await api.GET("/api/v1/users/me/announcements");
      if (error || !data) throw error ?? new Error("Empty announcements");
      return data;
    },
  });
}

/** Прочитано всё, что пришло до этой минуты; ответ — тот же список. */
export function useMarkMessagesSeen() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (): Promise<ClinicMessages> => {
      const { data, error } = await api.POST(
        "/api/v1/users/me/announcements/seen",
      );
      if (error || !data) throw error ?? new Error("Empty announcements");
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(MESSAGES_KEY, data);
    },
  });
}

/** Получать ли новости клиники в Telegram. Важное приходит всегда. */
export function useNotificationSettings() {
  return useQuery({
    queryKey: NOTIFICATIONS_KEY,
    queryFn: async (): Promise<NotificationSettings> => {
      const { data, error } = await api.GET("/api/v1/users/me/notifications");
      if (error || !data) throw error ?? new Error("Empty notifications");
      return data;
    },
  });
}

export function useUpdateNotificationSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (
      body: NotificationSettings,
    ): Promise<NotificationSettings> => {
      const { data, error } = await api.PUT("/api/v1/users/me/notifications", {
        body,
      });
      if (error || !data) throw error ?? new Error("Empty notifications");
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(NOTIFICATIONS_KEY, data);
      // Отключённые новости больше не считаются непрочитанными.
      void queryClient.invalidateQueries({ queryKey: MESSAGES_KEY });
    },
  });
}
