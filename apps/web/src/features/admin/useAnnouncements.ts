import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { components } from "@ketocare/api-client";

import { api } from "../../lib/api";

export type Announcement = components["schemas"]["AnnouncementView"];
export type AnnouncementAudience = components["schemas"]["Audience"];
export type AnnouncementDraft = components["schemas"]["AnnouncementDraft"];
export type AnnouncementCheck = components["schemas"]["AnnouncementCheck"];
export type AnnouncementKind = AnnouncementAudience["kind"];
export type AnnouncementTarget = AnnouncementAudience["audience"];
export type TranslationDraft = components["schemas"]["TranslationDraft"];
export type TranslationRequest = components["schemas"]["TranslationRequest"];

const KEY = ["admin", "announcements"] as const;
const AUDIENCE_KEY = ["admin", "announcements", "audience"] as const;

/** Пока объявление уходит, счётчики доставки обновляются сами. */
const SENDING_REFRESH_MS = 3000;

/** Объявления семьям (ADR-0097): тексты и счётчики, без адресатов. */
export function useAnnouncements() {
  return useQuery({
    queryKey: KEY,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/admin/announcements", {
        params: { query: { limit: 20 } },
      });
      if (error || !data) throw error ?? new Error("Empty announcements");
      return data;
    },
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.status === "sending")
        ? SENDING_REFRESH_MS
        : false,
  });
}

/** Кому объявление уйдёт сейчас — по языкам, и можно ли отправлять. */
export function useAnnouncementAudience(kind: AnnouncementKind = "important") {
  return useQuery({
    queryKey: [...AUDIENCE_KEY, kind],
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/v1/admin/announcements/audience",
        { params: { query: { kind } } },
      );
      if (error || !data) throw error ?? new Error("Empty audience");
      return data;
    },
  });
}

/** Проверка без сохранения: получатели, вид в чате, похоже ли на совет врача. */
export function useCheckAnnouncement() {
  return useMutation({
    mutationFn: async (draft: AnnouncementDraft) => {
      const { data, error } = await api.POST(
        "/api/v1/admin/announcements/check",
        { body: draft },
      );
      if (error || !data) throw error ?? new Error("Empty check");
      return data;
    },
  });
}

export function useSendAnnouncement() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (
      input: AnnouncementDraft & { acknowledged_warnings: boolean },
    ) => {
      const { data, error } = await api.POST("/api/v1/admin/announcements", {
        body: input,
      });
      if (error || !data) throw error ?? new Error("Empty announcement");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: KEY });
    },
  });
}

export function useStopAnnouncement() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const { data, error } = await api.POST(
        "/api/v1/admin/announcements/{announcement_id}/stop",
        { params: { path: { announcement_id: id } } },
      );
      if (error || !data) throw error ?? new Error("Empty announcement");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: KEY });
    },
  });
}

/** Черновик узбекского текста от модели — в поле формы, правит человек. */
export function useTranslateAnnouncement() {
  return useMutation({
    mutationFn: async (body: TranslationRequest) => {
      const { data, error } = await api.POST(
        "/api/v1/admin/announcements/translate",
        { body },
      );
      if (error || !data) throw error ?? new Error("Empty translation");
      return data;
    },
  });
}
