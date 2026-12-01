import { Button } from "@ketocare/ui";
import { Bell } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useClinicMessages } from "./useClinicMessages";

/**
 * Колокольчик в шапке — вход в «Сообщения клиники» с числом непрочитанных.
 *
 * Пока клиника не писала ничего, колокольчика нет: пустой вход на экран,
 * где пусто, только занимает место в шапке телефона.
 */
export function ClinicMessagesButton({ onOpen }: { onOpen: () => void }) {
  const { t } = useTranslation();
  const messages = useClinicMessages();
  const data = messages.data;
  if (data === undefined || data.items.length === 0) return null;
  const unread = data.unread;

  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="relative size-(--spacing-touch) shrink-0"
      aria-label={
        unread > 0
          ? t("clinicMessages.openUnread", { count: unread })
          : t("clinicMessages.title")
      }
      onClick={onOpen}
    >
      <Bell aria-hidden="true" className="size-5" />
      {unread > 0 && (
        <span
          aria-hidden="true"
          className="absolute top-1 right-1 flex min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[0.625rem] leading-4 font-semibold text-destructive-foreground"
        >
          {unread > 9 ? "9+" : unread}
        </span>
      )}
    </Button>
  );
}
