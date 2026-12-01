import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  formatDayTime,
} from "@ketocare/ui";
import type { components } from "@ketocare/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Megaphone } from "lucide-react";
import { useTranslation } from "react-i18next";

import { api } from "../../lib/api";

export type StaffBannerState = components["schemas"]["StaffBannerState"];

const KEY = ["me", "staff-announcement"] as const;

/**
 * Объявление клиники для персонала — плашкой над разделом (ADR-0097, этап 3).
 *
 * У врачей и диетологов нет Telegram в системе: объявление «всем сотрудникам»
 * доходит только сюда. Закрытое закрыто на сервере — на другом компьютере
 * клиники оно уже не всплывёт. Ошибка загрузки молчит, как у сообщений об
 * учётной записи: плашка вспомогательная.
 */
export function StaffAnnouncement() {
  const { t } = useTranslation("auth");
  const queryClient = useQueryClient();
  const state = useQuery({
    queryKey: KEY,
    staleTime: 5 * 60_000,
    queryFn: async (): Promise<StaffBannerState> => {
      const { data, error } = await api.GET(
        "/api/v1/users/me/staff-announcement",
      );
      if (error || !data) throw error ?? new Error("Empty staff banner");
      return data;
    },
  });
  const close = useMutation({
    mutationFn: async (): Promise<StaffBannerState> => {
      const { data, error } = await api.POST(
        "/api/v1/users/me/staff-announcement/seen",
      );
      if (error || !data) throw error ?? new Error("Empty staff banner");
      return data;
    },
    onSuccess: (data) => queryClient.setQueryData(KEY, data),
  });

  const banner = state.data?.banner;
  if (!banner) return null;
  const sameSite =
    banner.button_url !== null &&
    new URL(banner.button_url, window.location.href).origin ===
      window.location.origin;

  return (
    <Alert className="mb-4" role="status">
      <Megaphone aria-hidden="true" />
      <AlertTitle>
        {t("staffAnnouncement.title", {
          when: formatDayTime(new Date(banner.sent_at)),
        })}
      </AlertTitle>
      <AlertDescription>
        <p className="m-0 whitespace-pre-wrap">{banner.text}</p>
        {banner.author_name && (
          <p className="m-0 text-muted-foreground">
            {t("staffAnnouncement.author", { name: banner.author_name })}
          </p>
        )}
        <div className="mt-2 flex flex-wrap gap-2">
          {banner.button_url && banner.button_label && (
            <Button asChild variant="outline" size="sm">
              <a
                href={banner.button_url}
                {...(sameSite
                  ? {}
                  : { target: "_blank", rel: "noopener noreferrer" })}
              >
                {!sameSite && (
                  <ExternalLink aria-hidden="true" className="size-4" />
                )}
                {banner.button_label}
              </a>
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={close.isPending}
            onClick={() => close.mutate()}
          >
            {t("staffAnnouncement.close")}
          </Button>
        </div>
      </AlertDescription>
    </Alert>
  );
}
