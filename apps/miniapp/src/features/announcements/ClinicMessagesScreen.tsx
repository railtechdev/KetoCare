import {
  AsyncSection,
  Badge,
  Button,
  EmptyState,
  formatOccurredAt,
} from "@ketocare/ui";
import { ArrowLeft, ExternalLink } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { errorMessageOf } from "../../lib/api";
import { openMessageLink } from "../../lib/telegram";
import { useTelegramBack } from "../../lib/useTelegram";
import {
  useClinicMessages,
  useMarkMessagesSeen,
  type ClinicMessage,
} from "./useClinicMessages";

/**
 * «Сообщения клиники» — экраном поверх вкладок, как настройки (ADR-0097,
 * этап 2). Открыли — значит прочитали: отметка снимается на сервере сразу, а
 * на этом экране новые остаются подсвеченными до его закрытия — иначе человек
 * не увидел бы, какие из них пришли с прошлого раза.
 */
export function ClinicMessagesScreen({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  useTelegramBack(onClose);
  const messages = useClinicMessages();
  const seen = useMarkMessagesSeen();
  const [fresh, setFresh] = useState<ReadonlySet<string> | null>(null);
  const marked = useRef(false);

  const data = messages.data;
  useEffect(() => {
    if (data === undefined || fresh !== null) return;
    setFresh(
      new Set(data.items.filter((item) => item.unread).map((i) => i.id)),
    );
    if (data.unread > 0 && !marked.current) {
      marked.current = true;
      seen.mutate();
    }
  }, [data, fresh, seen]);

  return (
    <main className="flex flex-col gap-section p-section">
      <Button
        variant="ghost"
        className="min-h-touch self-start"
        onClick={onClose}
      >
        <ArrowLeft aria-hidden className="size-4" />
        {t("settings.back")}
      </Button>
      <h1 className="text-page-title">{t("clinicMessages.title")}</h1>
      <AsyncSection
        loading={messages.isPending}
        skeleton={null}
        error={
          messages.isError
            ? {
                title: t("clinicMessages.loadError"),
                description:
                  errorMessageOf(messages.error) ?? t("home.loadErrorHint"),
              }
            : null
        }
        waiting={
          messages.fetchStatus === "paused"
            ? t("errors.waitingForNetwork")
            : null
        }
        retryLabel={t("actions.retry")}
        onRetry={() => void messages.refetch()}
        isEmpty={data?.items.length === 0}
        empty={
          <EmptyState
            title={t("clinicMessages.empty")}
            description={t("clinicMessages.emptyHint")}
          />
        }
      >
        <ul className="m-0 flex list-none flex-col gap-field p-0">
          {data?.items.map((item) => (
            <li key={item.id}>
              <MessageCard item={item} fresh={fresh?.has(item.id) ?? false} />
            </li>
          ))}
        </ul>
      </AsyncSection>
    </main>
  );
}

function MessageCard({ item, fresh }: { item: ClinicMessage; fresh: boolean }) {
  const { t } = useTranslation();
  return (
    <article
      className={
        fresh
          ? "flex flex-col gap-2 rounded-xl border-2 border-primary bg-card p-4"
          : "flex flex-col gap-2 rounded-xl border border-border bg-card p-4"
      }
    >
      <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
        <time dateTime={item.sent_at}>
          {formatOccurredAt(new Date(item.sent_at))}
        </time>
        <Badge variant={item.kind === "news" ? "outline" : "secondary"}>
          {t(`clinicMessages.kind.${item.kind}`)}
        </Badge>
        {fresh && <Badge>{t("clinicMessages.new")}</Badge>}
      </div>
      <p className="m-0 whitespace-pre-wrap break-words">{item.text}</p>
      {item.button_url && item.button_label && (
        <Button
          type="button"
          variant="outline"
          className="min-h-touch w-full"
          onClick={() => openMessageLink(item.button_url ?? "")}
        >
          <ExternalLink aria-hidden="true" className="size-4" />
          {item.button_label}
        </Button>
      )}
    </article>
  );
}
