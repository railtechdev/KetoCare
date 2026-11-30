import { zodResolver } from "@hookform/resolvers/zod";
import {
  Alert,
  AlertDescription,
  AlertTitle,
  AsyncSection,
  Button,
  ConfirmDialog,
  Fact,
  FactList,
  FormFooter,
  FormSheet,
  Section,
  StatusNote,
  formatOccurredAt,
} from "@ketocare/ui";
import { TriangleAlert } from "lucide-react";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { z } from "zod";

import { Field } from "../../components/Field";
import { FormError } from "../../components/FormError";
import {
  FormErrorSummary,
  errorSummaryItems,
} from "../../components/FormErrorSummary";
import { errorMessageOf } from "../../lib/api";
import { queryState } from "../../lib/queryState";
import {
  useRemoveTelegramBot,
  useReplaceTelegramBot,
  useTelegramBot,
  type TelegramBot,
} from "./useTelegramBot";

/**
 * Формат BotFather — «123456789:AA…». Сервер проверяет то же и затем
 * спрашивает Telegram; здесь — чтобы опечатка не уходила на сервер.
 */
const tokenSchema = z.object({
  token: z
    .string()
    .trim()
    .regex(/^\d{5,15}:[A-Za-z0-9_-]{30,64}$/),
});
type TokenValues = z.infer<typeof tokenSchema>;

/**
 * «Интеграции» (ADR-0096): Telegram-бот, через которого семьи ведут дневник,
 * получают напоминания и открывают Mini App. Токен вводит администратор,
 * имя бота сервер узнаёт у Telegram сам; бот, воркер и кабинет подхватывают
 * замену в течение полуминуты, без выката.
 */
export function TelegramBotPanel() {
  const { t } = useTranslation("admin");
  const bot = useTelegramBot();

  return (
    <AsyncSection
      {...queryState(bot)}
      skeleton={<StatusNote>{t("integrations.telegram.loading")}</StatusNote>}
      error={
        bot.isError
          ? {
              title: t("integrations.telegram.loadError"),
              description:
                errorMessageOf(bot.error) ?? t("common:errors.unexpected"),
            }
          : null
      }
      retryLabel={t("common:actions.retry")}
      onRetry={() => void bot.refetch()}
      isEmpty={false}
      empty={null}
    >
      {bot.data && <TelegramBotSection bot={bot.data} />}
    </AsyncSection>
  );
}

function TelegramBotSection({ bot }: { bot: TelegramBot }) {
  const { t } = useTranslation("admin");
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const remove = useRemoveTelegramBot();
  const name = bot.username ? `@${bot.username}` : null;

  return (
    <Section
      title={t("integrations.telegram.title")}
      description={t("integrations.telegram.intro")}
      action={
        <Button onClick={() => setEditing(true)}>
          {bot.source === null
            ? t("integrations.telegram.connect")
            : t("integrations.telegram.replace")}
        </Button>
      }
    >
      {bot.source === null && (
        <Alert role="status">
          <TriangleAlert aria-hidden="true" />
          <AlertTitle>{t("integrations.telegram.none.title")}</AlertTitle>
          <AlertDescription>
            {t("integrations.telegram.none.description")}
          </AlertDescription>
        </Alert>
      )}
      {bot.stored_unreadable && (
        <Alert role="status">
          <TriangleAlert aria-hidden="true" />
          <AlertTitle>{t("integrations.telegram.unreadable.title")}</AlertTitle>
          <AlertDescription>
            {t("integrations.telegram.unreadable.description")}
          </AlertDescription>
        </Alert>
      )}

      {bot.source !== null && (
        <FactList label={t("integrations.telegram.factsLabel")}>
          <Fact
            label={t("integrations.telegram.bot")}
            value={
              name ? (
                <a
                  href={`https://t.me/${bot.username}`}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-2"
                >
                  {name}
                </a>
              ) : null
            }
          />
          <Fact
            label={t("integrations.telegram.source")}
            value={
              bot.source === "admin"
                ? t("integrations.telegram.sourceAdmin", { hint: bot.hint })
                : t("integrations.telegram.sourceEnv")
            }
          />
          {bot.source === "admin" && bot.updated_at && (
            <Fact
              label={t("integrations.telegram.changed")}
              value={t("integrations.telegram.changedValue", {
                when: formatOccurredAt(new Date(bot.updated_at)),
                who: bot.updated_by_name ?? t("integrations.telegram.someone"),
              })}
            />
          )}
        </FactList>
      )}

      {bot.source === "env" && (
        <p className="m-0 text-sm text-muted-foreground">
          {t("integrations.telegram.envNote")}
        </p>
      )}

      <p className="m-0 text-sm text-muted-foreground">
        {t("integrations.telegram.appliesWithin")}
      </p>

      {bot.stored && (
        <div>
          <Button variant="outline" onClick={() => setConfirming(true)}>
            {t("integrations.telegram.remove")}
          </Button>
        </div>
      )}
      {remove.isError && (
        <FormError>
          {errorMessageOf(remove.error) ?? t("common:errors.unexpected")}
        </FormError>
      )}

      <FormSheet
        open={editing}
        onOpenChange={setEditing}
        title={
          bot.source === null
            ? t("integrations.telegram.connect")
            : t("integrations.telegram.replace")
        }
        closeLabel={t("common:actions.close")}
      >
        {editing && (
          <TokenForm
            replacing={bot.source !== null}
            onDone={() => setEditing(false)}
          />
        )}
      </FormSheet>

      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t("integrations.telegram.removeTitle", {
          bot: name ?? bot.hint ?? "",
        })}
        description={
          bot.env_configured
            ? t("integrations.telegram.removeToEnv")
            : t("integrations.telegram.removeToNothing")
        }
        confirmLabel={t("integrations.telegram.remove")}
        cancelLabel={t("common:actions.cancel")}
        destructive
        onConfirm={() => remove.mutate()}
      />
    </Section>
  );
}

function TokenForm({
  replacing,
  onDone,
}: {
  replacing: boolean;
  onDone: () => void;
}) {
  const { t } = useTranslation("admin");
  const ids = useId();
  const replace = useReplaceTelegramBot();
  const {
    register,
    handleSubmit,
    formState: { errors, submitCount },
  } = useForm<TokenValues>({
    resolver: zodResolver(tokenSchema),
    defaultValues: { token: "" },
    mode: "onBlur",
    reValidateMode: "onBlur",
  });

  return (
    <form
      noValidate
      className="flex flex-col gap-section"
      onSubmit={handleSubmit((values) =>
        replace.mutate(values.token.trim(), { onSuccess: onDone }),
      )}
    >
      <FormErrorSummary
        title={t("errorSummary.title")}
        items={errorSummaryItems(submitCount, [
          [
            `${ids}-token`,
            errors.token && t("integrations.telegram.errors.token"),
          ],
        ])}
        focusKey={submitCount}
      />
      <Section title={t("integrations.telegram.formTitle")}>
        <ol className="m-0 flex list-decimal flex-col gap-1 pl-5 text-sm">
          <li>{t("integrations.telegram.steps.open")}</li>
          <li>{t("integrations.telegram.steps.create")}</li>
          <li>{t("integrations.telegram.steps.copy")}</li>
        </ol>
        {replace.isError && (
          <FormError>
            {errorMessageOf(replace.error) ?? t("common:errors.unexpected")}
          </FormError>
        )}
        <Field
          id={`${ids}-token`}
          type="password"
          autoComplete="off"
          spellCheck={false}
          label={t("integrations.telegram.field")}
          hint={t("integrations.telegram.fieldHint")}
          error={errors.token && t("integrations.telegram.errors.token")}
          {...register("token")}
        />
        {replacing && (
          <StatusNote>{t("integrations.telegram.replaceWarning")}</StatusNote>
        )}
        <FormFooter
          submitLabel={t("integrations.telegram.save")}
          pendingLabel={t("integrations.telegram.saving")}
          pending={replace.isPending}
          cancelLabel={t("common:actions.cancel")}
          onCancel={onDone}
        />
      </Section>
    </form>
  );
}
