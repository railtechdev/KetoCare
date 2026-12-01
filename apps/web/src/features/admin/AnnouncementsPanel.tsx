import { zodResolver } from "@hookform/resolvers/zod";
import {
  Alert,
  AlertDescription,
  AlertTitle,
  AsyncSection,
  Badge,
  Button,
  Checkbox,
  ConfirmDialog,
  EmptyState,
  FormFooter,
  FormSheet,
  Section,
  SegmentedControl,
  StatusNote,
  formatOccurredAt,
  toDateTimeLocalInput,
} from "@ketocare/ui";
import { Languages, TriangleAlert } from "lucide-react";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { z } from "zod";

import { Field, TextAreaField } from "../../components/Field";
import { FormError } from "../../components/FormError";
import {
  FormErrorSummary,
  errorSummaryItems,
} from "../../components/FormErrorSummary";
import { errorMessageOf } from "../../lib/api";
import { queryState } from "../../lib/queryState";
import {
  useAnnouncementAudience,
  useAnnouncements,
  useCheckAnnouncement,
  useSendAnnouncement,
  useStopAnnouncement,
  type Announcement,
  type AnnouncementAudience,
  type AnnouncementCheck,
  type AnnouncementDraft,
  type AnnouncementKind,
  type AnnouncementTarget,
  type TranslationDraft,
  useTranslateAnnouncement,
} from "./useAnnouncements";

/** Те же пределы, что у сервера (`core.announcements`). */
const TEXT_MAX = 3500;
const LABEL_MAX = 40;

/**
 * «Объявления» (ADR-0097): сообщение клиники всем семьям в Telegram, каждой
 * на её языке. Администратор видит тексты и счётчики доставки — кому именно
 * ушло, остаётся на сервере. «Важное» уходит всем, «Новости» — не отказавшимся;
 * объявление можно запланировать (этап 2).
 */
export function AnnouncementsPanel() {
  const { t } = useTranslation("admin");
  const audience = useAnnouncementAudience();
  const list = useAnnouncements();
  const [composing, setComposing] = useState(false);
  const ready = audience.data;
  // Пока предыдущее уходит, новое можно запланировать — форма открыта.
  const blocked = !ready || !ready.bot_connected || ready.total === 0;

  return (
    <>
      <Section
        title={t("announcements.audience.title")}
        description={t("announcements.audience.intro")}
        action={
          <Button disabled={blocked} onClick={() => setComposing(true)}>
            {t("announcements.new")}
          </Button>
        }
      >
        {ready && <AudienceFacts audience={ready} />}
        {audience.isError && (
          <FormError>
            {errorMessageOf(audience.error) ?? t("common:errors.unexpected")}
          </FormError>
        )}
      </Section>

      <Section title={t("announcements.history.title")}>
        <AsyncSection
          {...queryState(list)}
          skeleton={
            <StatusNote>{t("announcements.history.loading")}</StatusNote>
          }
          error={
            list.isError
              ? {
                  title: t("announcements.history.loadError"),
                  description:
                    errorMessageOf(list.error) ?? t("common:errors.unexpected"),
                }
              : null
          }
          retryLabel={t("common:actions.retry")}
          onRetry={() => void list.refetch()}
          isEmpty={list.data?.items.length === 0}
          empty={
            <EmptyState
              title={t("announcements.history.empty")}
              description={t("announcements.history.emptyHint")}
            />
          }
        >
          <ul className="m-0 flex list-none flex-col gap-section p-0">
            {list.data?.items.map((item) => (
              <li key={item.id}>
                <AnnouncementItem item={item} />
              </li>
            ))}
          </ul>
        </AsyncSection>
      </Section>

      <FormSheet
        open={composing}
        onOpenChange={setComposing}
        title={t("announcements.new")}
        closeLabel={t("common:actions.close")}
      >
        {composing && ready && (
          <AnnouncementForm
            audience={ready}
            onDone={() => setComposing(false)}
          />
        )}
      </FormSheet>
    </>
  );
}

function AudienceFacts({ audience }: { audience: AnnouncementAudience }) {
  const { t } = useTranslation("admin");
  const news = useAnnouncementAudience("news");

  if (!audience.bot_connected) {
    return (
      <Alert role="status">
        <TriangleAlert aria-hidden="true" />
        <AlertTitle>{t("announcements.audience.noBot")}</AlertTitle>
        <AlertDescription>
          {t("announcements.audience.noBotHint")}
        </AlertDescription>
      </Alert>
    );
  }
  if (audience.total === 0) {
    return <StatusNote>{t("announcements.audience.nobody")}</StatusNote>;
  }
  return (
    <div className="flex flex-col gap-1 text-sm">
      <p className="m-0">
        {t("announcements.audience.count", {
          total: audience.total,
          ru: audience.ru,
          uz: audience.uz,
        })}
        {(news.data?.opted_out ?? 0) > 0 &&
          ` ${t("announcements.audience.optedOut", { count: news.data?.opted_out })}`}
      </p>
      {audience.sending && (
        <p className="m-0 text-muted-foreground">
          {t("announcements.audience.sending")}
        </p>
      )}
      {!audience.sending && audience.next_allowed_at && (
        <p className="m-0 text-muted-foreground">
          {t("announcements.audience.nextAt", {
            when: formatOccurredAt(new Date(audience.next_allowed_at)),
          })}
        </p>
      )}
    </div>
  );
}

function AnnouncementItem({ item }: { item: Announcement }) {
  const { t } = useTranslation("admin");
  const { counts } = item;
  const stop = useStopAnnouncement();
  const [confirmingStop, setConfirmingStop] = useState(false);
  const scheduledFor = item.scheduled_for
    ? formatOccurredAt(new Date(item.scheduled_for))
    : null;
  const started = item.started_at !== null;

  return (
    <article className="flex flex-col gap-2 rounded-lg border border-border p-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">
          {formatOccurredAt(new Date(item.started_at ?? item.created_at))}
        </span>
        <span className="text-muted-foreground">
          {item.created_by_name ?? t("announcements.history.someone")}
        </span>
        <Badge variant={STATUS_BADGE[item.status]}>
          {t(`announcements.status.${item.status}`)}
        </Badge>
        {item.audience === "staff" ? (
          <Badge variant="outline">
            {t("announcements.target.staffBadge")}
          </Badge>
        ) : (
          <Badge variant="outline">
            {t(`announcements.kind.${item.kind}`)}
          </Badge>
        )}
        {item.audience === "on_therapy" && (
          <Badge variant="outline">
            {t("announcements.target.on_therapy")}
          </Badge>
        )}
      </div>
      {item.status === "scheduled" && scheduledFor && (
        <p className="m-0 text-sm">
          {t("announcements.history.scheduledFor", { when: scheduledFor })}
        </p>
      )}
      {item.status === "cancelled" && (
        <p className="m-0 text-sm text-muted-foreground">
          {t(
            item.stop_reason === "missed"
              ? "announcements.history.missed"
              : "announcements.history.cancelled",
          )}
        </p>
      )}
      {started && (
        <p className="m-0 text-sm">
          {t("announcements.history.delivered", {
            delivered: counts.delivered,
            total: counts.total,
          })}
          {counts.pending > 0 &&
            ` · ${t(
              item.status === "stopped"
                ? "announcements.history.notSent"
                : "announcements.history.pending",
              { count: counts.pending },
            )}`}
          {counts.blocked > 0 &&
            ` · ${t("announcements.history.blocked", { count: counts.blocked })}`}
          {counts.failed > 0 &&
            ` · ${t("announcements.history.failed", { count: counts.failed })}`}
          {counts.skipped > 0 &&
            ` · ${t("announcements.history.skipped", { count: counts.skipped })}`}
        </p>
      )}
      {item.status === "stopped" && (
        <p className="m-0 text-sm text-muted-foreground">
          {item.audience === "staff"
            ? t("announcements.history.withdrawn")
            : item.stop_reason === "admin"
              ? t("announcements.history.stoppedByAdmin")
              : t("announcements.history.stoppedByTelegram", {
                  reason: item.stop_reason ?? "",
                })}
        </p>
      )}
      {item.status === "sending" && (
        <div>
          <Button variant="outline" onClick={() => setConfirmingStop(true)}>
            {t("announcements.stop.action")}
          </Button>
          <ConfirmDialog
            open={confirmingStop}
            onOpenChange={setConfirmingStop}
            title={t("announcements.stop.title", {
              when: formatOccurredAt(
                new Date(item.started_at ?? item.created_at),
              ),
            })}
            description={t("announcements.stop.description")}
            confirmLabel={t("announcements.stop.action")}
            cancelLabel={t("common:actions.cancel")}
            destructive
            onConfirm={() => stop.mutate(item.id)}
          />
        </div>
      )}
      {item.audience === "staff" && item.status === "done" && (
        <div>
          <Button variant="outline" onClick={() => setConfirmingStop(true)}>
            {t("announcements.withdraw.action")}
          </Button>
          <ConfirmDialog
            open={confirmingStop}
            onOpenChange={setConfirmingStop}
            title={t("announcements.withdraw.title")}
            description={t("announcements.withdraw.description")}
            confirmLabel={t("announcements.withdraw.action")}
            cancelLabel={t("common:actions.close")}
            destructive
            onConfirm={() => stop.mutate(item.id)}
          />
        </div>
      )}
      {item.status === "scheduled" && (
        <div>
          <Button variant="outline" onClick={() => setConfirmingStop(true)}>
            {t("announcements.cancel.action")}
          </Button>
          <ConfirmDialog
            open={confirmingStop}
            onOpenChange={setConfirmingStop}
            title={t("announcements.cancel.title", { when: scheduledFor })}
            description={t("announcements.cancel.description")}
            confirmLabel={t("announcements.cancel.confirm")}
            cancelLabel={t("common:actions.close")}
            destructive
            onConfirm={() => stop.mutate(item.id)}
          />
        </div>
      )}
      {stop.isError && (
        <FormError>
          {errorMessageOf(stop.error) ?? t("common:errors.unexpected")}
        </FormError>
      )}
      <details className="text-sm">
        <summary className="cursor-pointer text-muted-foreground">
          {t("announcements.history.text")}
        </summary>
        <div className="mt-2 flex flex-col gap-2">
          <MessageText label={t("announcements.lang.ru")} text={item.text_ru} />
          {item.text_uz && (
            <MessageText
              label={t("announcements.lang.uz")}
              text={item.text_uz}
            />
          )}
          {item.button_url && (
            <p className="m-0 break-all text-muted-foreground">
              {t("announcements.history.button", {
                label: item.button_label_ru,
                url: item.button_url,
              })}
            </p>
          )}
        </div>
      </details>
    </article>
  );
}

function MessageText({ label, text }: { label: string; text: string }) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      <p className="m-0 whitespace-pre-wrap rounded-md bg-muted p-3">{text}</p>
    </div>
  );
}

const STATUS_BADGE = {
  scheduled: "secondary",
  sending: "secondary",
  done: "outline",
  stopped: "destructive",
  cancelled: "outline",
} as const satisfies Record<Announcement["status"], string>;

function formSchema(uzRequired: boolean) {
  return z
    .object({
      kind: z.enum(["important", "news"]),
      audience: z.enum(["families", "on_therapy", "staff"]),
      when: z.enum(["now", "later"]),
      scheduled_at: z.string(),
      text_ru: z.string().trim().min(1).max(TEXT_MAX),
      text_uz: z.string().trim().max(TEXT_MAX),
      button_url: z.string().trim().max(512),
      button_label_ru: z.string().trim().max(LABEL_MAX),
      button_label_uz: z.string().trim().max(LABEL_MAX),
    })
    .superRefine((values, ctx) => {
      if (values.when === "later") {
        const at = new Date(values.scheduled_at);
        if (
          !values.scheduled_at ||
          Number.isNaN(at.getTime()) ||
          at <= new Date()
        ) {
          ctx.addIssue({
            code: "custom",
            path: ["scheduled_at"],
            message: "future",
          });
        }
      }
      // Плашка персонала — по-русски: кабинет русский.
      const staff = values.audience === "staff";
      if (uzRequired && !staff && !values.text_uz) {
        ctx.addIssue({
          code: "custom",
          path: ["text_uz"],
          message: "required",
        });
      }
      if (!values.button_url) return;
      if (!values.button_url.startsWith("https://")) {
        ctx.addIssue({
          code: "custom",
          path: ["button_url"],
          message: "https",
        });
      }
      if (!values.button_label_ru) {
        ctx.addIssue({
          code: "custom",
          path: ["button_label_ru"],
          message: "required",
        });
      }
      if (!staff && values.text_uz && !values.button_label_uz) {
        ctx.addIssue({
          code: "custom",
          path: ["button_label_uz"],
          message: "required",
        });
      }
    });
}
type FormValues = z.infer<ReturnType<typeof formSchema>>;

function toDraft(values: FormValues): AnnouncementDraft {
  const url = values.button_url || null;
  const staff = values.audience === "staff";
  return {
    text_ru: values.text_ru,
    text_uz: staff ? null : values.text_uz || null,
    button_url: url,
    button_label_ru: url ? values.button_label_ru || null : null,
    button_label_uz: url && !staff ? values.button_label_uz || null : null,
    kind: staff ? "important" : values.kind,
    audience: values.audience,
    scheduled_for:
      values.when === "later"
        ? new Date(values.scheduled_at).toISOString()
        : null,
  };
}

type ConfirmMode = "now" | "scheduled" | "staff";

/** Плашка персоналу «сейчас» — не рассылка: другие слова подтверждения. */
function confirmMode(draft: AnnouncementDraft): ConfirmMode {
  if (draft.scheduled_for) return "scheduled";
  return draft.audience === "staff" ? "staff" : "now";
}

const CONFIRM_TEXTS = {
  now: {
    title: "announcements.confirm.title",
    description: "announcements.confirm.description",
    confirm: "announcements.confirm.send",
  },
  scheduled: {
    title: "announcements.confirm.titleScheduled",
    description: "announcements.confirm.descriptionScheduled",
    confirm: "announcements.confirm.schedule",
  },
  staff: {
    title: "announcements.confirm.titleStaff",
    description: "announcements.confirm.descriptionStaff",
    confirm: "announcements.confirm.show",
  },
} as const;

/** Завтра в 10:00 — разумное начальное время отложенной отправки. */
function tomorrowMorning(): string {
  const at = new Date();
  at.setDate(at.getDate() + 1);
  at.setHours(10, 0, 0, 0);
  return toDateTimeLocalInput(at);
}

function AnnouncementForm({
  audience,
  onDone,
}: {
  audience: AnnouncementAudience;
  onDone: () => void;
}) {
  const { t } = useTranslation("admin");
  const ids = useId();
  const check = useCheckAnnouncement();
  const send = useSendAnnouncement();
  const [checked, setChecked] = useState<{
    draft: AnnouncementDraft;
    result: AnnouncementCheck;
  } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const {
    register,
    handleSubmit,
    watch,
    setValue,
    getValues,
    formState: { errors, submitCount },
  } = useForm<FormValues>({
    resolver: zodResolver(formSchema(audience.uz > 0)),
    defaultValues: {
      kind: "important",
      audience: "families",
      when: "now",
      scheduled_at: tomorrowMorning(),
      text_ru: "",
      text_uz: "",
      button_url: "",
      button_label_ru: "",
      button_label_uz: "",
    },
    mode: "onBlur",
    reValidateMode: "onBlur",
  });
  const withButton = Boolean(watch("button_url")?.trim());
  const kind = watch("kind");
  const target = watch("audience");
  const staff = target === "staff";
  const when = watch("when");
  const translate = useTranslateAnnouncement();
  const [translated, setTranslated] = useState<TranslationDraft | null>(null);
  const draftUzbek = () => {
    const textRu = getValues("text_ru").trim();
    if (!textRu) return;
    const labelRu = getValues("button_label_ru").trim();
    translate.mutate(
      {
        text_ru: textRu,
        button_label_ru: withButton && labelRu ? labelRu : null,
      },
      {
        onSuccess: (draft) => {
          setValue("text_uz", draft.text_uz, { shouldDirty: true });
          if (draft.button_label_uz) {
            setValue("button_label_uz", draft.button_label_uz, {
              shouldDirty: true,
            });
          }
          setTranslated(draft);
        },
      },
    );
  };
  const warnings = checked?.result.warnings ?? [];

  const errorText = {
    text_ru: errors.text_ru && t("announcements.errors.textRu"),
    text_uz:
      errors.text_uz &&
      t("announcements.errors.textUz", { count: audience.uz }),
    button_url: errors.button_url && t("announcements.errors.url"),
    button_label_ru: errors.button_label_ru && t("announcements.errors.label"),
    button_label_uz: errors.button_label_uz && t("announcements.errors.label"),
    scheduled_at: errors.scheduled_at && t("announcements.errors.scheduledFor"),
  };

  const onSubmit = handleSubmit((values) => {
    const draft = toDraft(values);
    check.mutate(draft, {
      onSuccess: (result) => {
        const sameText =
          checked !== null &&
          JSON.stringify(checked.draft) === JSON.stringify(draft);
        if (!sameText) setAcknowledged(false);
        setChecked({ draft, result });
        // Похоже на совет врача — сначала «я проверил(а)» прямо в форме.
        if (result.warnings.length > 0 && !(sameText && acknowledged)) return;
        setConfirming(true);
      },
    });
  });

  return (
    <form noValidate className="flex flex-col gap-section" onSubmit={onSubmit}>
      <FormErrorSummary
        title={t("errorSummary.title")}
        items={errorSummaryItems(submitCount, [
          [`${ids}-at`, errorText.scheduled_at],
          [`${ids}-ru`, errorText.text_ru],
          [`${ids}-uz`, errorText.text_uz],
          [`${ids}-url`, errorText.button_url],
          [`${ids}-label-ru`, errorText.button_label_ru],
          [`${ids}-label-uz`, errorText.button_label_uz],
        ])}
        focusKey={submitCount}
      />
      <Section title={t("announcements.form.kindTitle")}>
        <div className="flex flex-col gap-1">
          <span className="text-sm font-medium">
            {t("announcements.target.label")}
          </span>
          <SegmentedControl<AnnouncementTarget>
            label={t("announcements.target.label")}
            value={target}
            onChange={(value) => setValue("audience", value)}
            items={[
              { value: "families", label: t("announcements.target.families") },
              {
                value: "on_therapy",
                label: t("announcements.target.on_therapy"),
              },
              { value: "staff", label: t("announcements.target.staff") },
            ]}
          />
          <p className="m-0 text-sm text-muted-foreground">
            {t(`announcements.target.${target}Hint`)}
          </p>
        </div>
        {!staff && (
          <div className="flex flex-col gap-1">
            <span className="text-sm font-medium">
              {t("announcements.kind.label")}
            </span>
            <SegmentedControl<AnnouncementKind>
              label={t("announcements.kind.label")}
              value={kind}
              onChange={(value) => setValue("kind", value)}
              items={[
                {
                  value: "important",
                  label: t("announcements.kind.important"),
                },
                { value: "news", label: t("announcements.kind.news") },
              ]}
            />
            <p className="m-0 text-sm text-muted-foreground">
              {t(
                kind === "news"
                  ? "announcements.kind.newsHint"
                  : "announcements.kind.importantHint",
              )}
            </p>
          </div>
        )}
        <div className="flex flex-col gap-1">
          <span className="text-sm font-medium">
            {t("announcements.when.label")}
          </span>
          <SegmentedControl<"now" | "later">
            label={t("announcements.when.label")}
            value={when}
            onChange={(value) => setValue("when", value)}
            items={[
              { value: "now", label: t("announcements.when.now") },
              { value: "later", label: t("announcements.when.later") },
            ]}
          />
        </div>
        {when === "later" && (
          <Field
            id={`${ids}-at`}
            type="datetime-local"
            label={t("announcements.when.at")}
            hint={t("announcements.when.atHint")}
            error={errorText.scheduled_at}
            {...register("scheduled_at")}
          />
        )}
      </Section>

      <Section title={t("announcements.form.textTitle")}>
        <StatusNote>{t("announcements.form.serviceOnly")}</StatusNote>
        <TextAreaField
          id={`${ids}-ru`}
          rows={6}
          label={t("announcements.form.textRu")}
          error={errorText.text_ru}
          {...register("text_ru")}
        />
        {!staff && (
          <>
            <div>
              <Button
                type="button"
                variant="outline"
                disabled={translate.isPending}
                onClick={draftUzbek}
              >
                <Languages aria-hidden="true" className="size-4" />
                {translate.isPending
                  ? t("announcements.translate.pending")
                  : t("announcements.translate.action")}
              </Button>
            </div>
            {translate.isError && (
              <FormError>
                {errorMessageOf(translate.error) ??
                  t("common:errors.unexpected")}
              </FormError>
            )}
            {translated && (
              <Alert role="status">
                <Languages aria-hidden="true" />
                <AlertTitle>
                  {t("announcements.translate.doneTitle")}
                </AlertTitle>
                <AlertDescription>
                  <p className="m-0">{t("announcements.translate.done")}</p>
                  {translated.warnings.map((warning) => (
                    <p key={warning} className="m-0 font-medium">
                      {t(`announcements.translate.warnings.${warning}`)}
                    </p>
                  ))}
                </AlertDescription>
              </Alert>
            )}
            <TextAreaField
              id={`${ids}-uz`}
              rows={6}
              label={t("announcements.form.textUz")}
              hint={
                audience.uz > 0
                  ? t("announcements.form.textUzRequired", {
                      count: audience.uz,
                    })
                  : t("announcements.form.textUzOptional")
              }
              optional={audience.uz === 0}
              error={errorText.text_uz}
              {...register("text_uz")}
            />
          </>
        )}
      </Section>

      <Section title={t("announcements.form.buttonTitle")}>
        <Field
          id={`${ids}-url`}
          type="url"
          inputMode="url"
          spellCheck={false}
          optional
          label={t("announcements.form.url")}
          hint={t("announcements.form.urlHint")}
          error={errorText.button_url}
          {...register("button_url")}
        />
        {withButton && (
          <>
            <Field
              id={`${ids}-label-ru`}
              label={t("announcements.form.labelRu")}
              maxLength={LABEL_MAX}
              error={errorText.button_label_ru}
              {...register("button_label_ru")}
            />
            {!staff && (
              <Field
                id={`${ids}-label-uz`}
                label={t("announcements.form.labelUz")}
                maxLength={LABEL_MAX}
                error={errorText.button_label_uz}
                {...register("button_label_uz")}
              />
            )}
          </>
        )}
      </Section>

      {warnings.length > 0 && (
        <Alert role="alert">
          <TriangleAlert aria-hidden="true" />
          <AlertTitle>{t("announcements.warnings.title")}</AlertTitle>
          <AlertDescription>
            <p className="m-0">
              {t("announcements.warnings.description", {
                topics: warnings
                  .map((kind) => t(`announcements.warnings.kinds.${kind}`))
                  .join(", "),
              })}
            </p>
            <label className="mt-2 flex min-h-touch items-center gap-field font-medium">
              <Checkbox
                checked={acknowledged}
                onChange={(event) => setAcknowledged(event.target.checked)}
              />
              {t("announcements.warnings.acknowledge")}
            </label>
          </AlertDescription>
        </Alert>
      )}

      {(check.isError || send.isError) && (
        <FormError>
          {errorMessageOf(check.error ?? send.error) ??
            t("common:errors.unexpected")}
        </FormError>
      )}

      <FormFooter
        submitLabel={t("announcements.form.submit")}
        pendingLabel={t("announcements.form.checking")}
        pending={check.isPending || send.isPending}
        cancelLabel={t("common:actions.cancel")}
        onCancel={onDone}
      />

      {checked && (
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title={t(CONFIRM_TEXTS[confirmMode(checked.draft)].title)}
          description={t(
            CONFIRM_TEXTS[confirmMode(checked.draft)].description,
            {
              total: checked.result.audience.total,
              ru: checked.result.audience.ru,
              uz: checked.result.audience.uz,
              when: checked.draft.scheduled_for
                ? formatOccurredAt(new Date(checked.draft.scheduled_for))
                : "",
            },
          )}
          confirmLabel={t(CONFIRM_TEXTS[confirmMode(checked.draft)].confirm)}
          cancelLabel={t("common:actions.cancel")}
          onConfirm={() =>
            send.mutate(
              { ...checked.draft, acknowledged_warnings: acknowledged },
              { onSuccess: onDone },
            )
          }
        >
          <div className="flex flex-col gap-2 text-sm">
            <MessageText
              label={t("announcements.lang.ru")}
              text={checked.result.preview_ru}
            />
            {checked.result.preview_uz && (
              <MessageText
                label={t("announcements.lang.uz")}
                text={checked.result.preview_uz}
              />
            )}
            {checked.draft.button_url && (
              <p className="m-0 break-all text-muted-foreground">
                {t("announcements.history.button", {
                  label: checked.draft.button_label_ru,
                  url: checked.draft.button_url,
                })}
              </p>
            )}
          </div>
        </ConfirmDialog>
      )}
    </form>
  );
}
