import { Section, Switch } from "@ketocare/ui";
import { useId } from "react";
import { useTranslation } from "react-i18next";

import { errorMessageOf } from "../../lib/api";
import { haptic } from "../../lib/telegram";
import {
  useNotificationSettings,
  useUpdateNotificationSettings,
} from "./useClinicMessages";

/**
 * Новости клиники в Telegram — включить или отключить (ADR-0097, этап 2).
 *
 * Отключить можно только новости: важное (смена бота, изменения в работе
 * клиники) приходит всем. Семья, которой нечем остановить новости, блокирует
 * бота — и теряет вместе с ними напоминания.
 */
export function NewsSettingsBlock() {
  const { t } = useTranslation();
  const ids = useId();
  const settings = useNotificationSettings();
  const save = useUpdateNotificationSettings();

  if (settings.data === undefined) return null;
  const news = save.isPending
    ? (save.variables?.news ?? settings.data.news)
    : settings.data.news;

  return (
    <Section title={t("clinicMessages.settingsTitle")} density="compact">
      <label className="flex min-h-touch w-full cursor-pointer items-center gap-field">
        <Switch
          checked={news}
          aria-describedby={`${ids}-hint`}
          disabled={save.isPending}
          onChange={(event) =>
            save.mutate(
              { news: event.target.checked },
              {
                onSuccess: () => haptic("success"),
                onError: () => haptic("error"),
              },
            )
          }
        />
        <span className="font-medium">{t("clinicMessages.newsSwitch")}</span>
      </label>
      <p id={`${ids}-hint`} className="m-0 text-sm text-muted-foreground">
        {t("clinicMessages.newsHint")}
      </p>
      {save.isError && (
        <p role="alert" className="m-0 text-sm text-destructive">
          {errorMessageOf(save.error) ?? t("clinicMessages.saveError")}
        </p>
      )}
    </Section>
  );
}
