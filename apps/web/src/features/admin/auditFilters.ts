/** Фильтры журнала аудита (раздел 8.3 ТЗ: журнал только читается). */
export interface AuditFilters {
  /**
   * Идентификатор автора действия; пустая строка — фильтр не задан. Выбирается
   * поиском по имени (`PersonPicker`), набирать его руками не нужно: прежнее
   * поле для UUID требовало значения, взять которое администратору было
   * неоткуда.
   */
  userId: string;
  entity: string;
  action: string;
  /** Границы периода как `YYYY-MM-DD`, обе включительно */
  from: string;
  to: string;
}

export const EMPTY_AUDIT_FILTERS: AuditFilters = {
  userId: "",
  entity: "",
  action: "",
  from: "",
  to: "",
};

/** Размер страницы журнала: он длинный, и листается он с сервера. */
export const AUDIT_PAGE_SIZE = 50;

/**
 * Значения `audit_log.entity`, которые пишет API (apps/api/src/api).
 *
 * Список нужен фильтру: свободный ввод имени таблицы даёт пустую выдачу при
 * первой же опечатке. Незнакомое значение из ответа всё равно показывается —
 * подпись подставляется по ключу, а при его отсутствии остаётся как есть.
 */
export const AUDIT_ENTITIES = [
  "users",
  "invitations",
  "products",
  "product_categories",
  "food_standards",
  "recipes",
  "prescriptions",
  "medical_profiles",
  // Контрольные визиты (вопросы 17 и 34, ADR-0050).
  "control_visits",
  "medications",
  "seizure_types",
  "ketone_methods",
  "patients",
  "doctor_patient",
  "parent_patient",
  "menus",
  "reports",
  "doctor_summaries",
  "ai_conversations",
  "telegram_accounts",
  "access_codes",
  "attachments",
  "leads",
  // Настройки из раздела «ИИ» (ADR-0080).
  "app_settings",
  // Объявления семьям (ADR-0097).
  "announcements",
  // Предупреждение о бюджете моделей: 80 % и исчерпание (ADR-0081).
  "ai_budget",
  // Статьи помощника (ADR-0093). Клинические видны только фактом, без
  // содержания: к клиническим текстам у администратора доступа нет.
  "kb_clinical_articles",
  "kb_product_articles",
  // Записи дневника: правка и удаление пишутся с именем таблицы вида
  // (`services/logs.py`, находка Н1).
  "seizure_logs",
  "ketone_logs",
  "weight_logs",
  "medication_logs",
  "meal_logs",
  "side_effect_logs",
] as const;

/** Значения `audit_log.action`, которые пишет API. */
export const AUDIT_ACTIONS = [
  "create",
  "update",
  "delete",
  "publish",
  "unpublish",
  // Статьи помощника (ADR-0093): проверка клинической статьи вторым
  // специалистом, снятие, новая редакция, скрытие встроенной и шаг выката.
  "submit",
  "return",
  "withdraw",
  "new_version",
  "discard_draft",
  "hide",
  "show",
  "release_add",
  "release_update",
  "release_withdraw",
  "release_restore",
  "merge",
  // Закрытие стандарта питания (ADR-0057).
  "lock",
  // Сборка рабочего справочника из источников (ADR-0068).
  "merge_sources",
  "import",
  "invite",
  "revoke",
  "accept_invitation",
  // Выдача доступа семье кодом из карты ребёнка (ADR-0040) — то же событие,
  // что приглашение, только без почты.
  "access_code_issued",
  "access_code_revoked",
  "accept_access_code",
  "login",
  "login_miniapp",
  // Mini App переключён на другого ребёнка того же чата (ADR-0048).
  "miniapp_switch_child",
  "login_failed",
  "login_failed_totp",
  "totp_setup_requested",
  "totp_enabled",
  "totp_reset",
  "login_with_backup_code",
  "backup_codes_regenerated",
  "trusted_devices_revoked",
  "password_changed",
  "password_change_failed",
  "password_reset",
  "reset_password",
  "export",
  "ai_conversation.read",
  "ai_summary.request",
  "ai_summary.approve",
  "erase_patient",
  "grant_patient_access",
  "revoke_patient_access",
  "transfer_care",
  "link_parent",
  "unlink_parent",
  "menu_day_removed",
  // План дня составил специалист за семью (ADR-0047): семье об этом пишут в
  // Telegram, а в журнале остаётся, кто и когда.
  "menu_composed_by_specialist",
  // Правка чисел продукта пересчитала рецепты и блюда с ним (дополнение к
  // ADR-0054): какие именно — в записи.
  "recompute_after_product_update",
  "alias",
  // Ключ ИИ введён или убран в разделе «ИИ» (ADR-0080): значение в журнал не
  // попадает, только последние четыре знака.
  "ai_key_replaced",
  "ai_key_removed",
  // Telegram-бот подключён, заменён или убран в «Интеграциях» (ADR-0096):
  // в журнале имя бота и последние знаки ключа.
  "telegram_bot_replaced",
  "telegram_bot_removed",
  // Объявление семьям в Telegram (ADR-0097): в записи текст и число получателей.
  "announcement_sent",
  "announcement_stopped",
  // Запланировано на потом и отменено до своего времени (этап 2).
  "announcement_scheduled",
  "announcement_cancelled",
  // Подключения к поставщикам и каталог моделей (ADR-0082).
  "ai_provider_added",
  "ai_provider_removed",
  "ai_model_saved",
  "ai_model_removed",
  // Бюджет моделей заполнился на 80 % или исчерпан — пишет воркер, один раз
  // за период (ADR-0081).
  "ai_budget_warning",
  "ai_budget_exhausted",
  // Учётная запись родителя, родившаяся в боте: почты и пароля у неё нет
  // (ADR-0040, этап Б), и `set_credentials` — момент, когда она их задаёт.
  "create_user",
  "set_credentials",
  "password_reset_via_telegram",
  "telegram_link",
  "telegram_rebind",
  "telegram_unlink",
  // Специалист попросил семью отметить дневник (ADR-0046).
  "family_nudge",
  // Завершение терапии и его снятие (вопрос 18, ADR-0050).
  "therapy_ended",
  // Врач исправил дату рождения и пол (ADR-0090).
  "correct_identity",
  "therapy_resumed",
  // Правка и удаление записи дневника её автором (ADR-0044, находка Н1).
  "diary_entry_updated",
  "diary_entry_deleted",
  // Правка своего профиля и языка (находка Н14).
  "profile_updated",
  "language_changed",
  // Семья включила или отключила новости клиники в Mini App (ADR-0097).
  "notifications_changed",
] as const;

export function isRangeInvalid(filters: AuditFilters): boolean {
  return filters.from !== "" && filters.to !== "" && filters.from > filters.to;
}

/**
 * Границы периода уходят на сервер как момент времени с зоной, а не как дата.
 *
 * `audit_log.created_at` хранится с временной зоной, а администратор задаёт
 * отрезок в своей: без явного перевода запись, сделанная вечером 1-го числа,
 * попадала бы в выдачу за 2-е (или выпадала из неё) в зависимости от смещения.
 */
export function startOfDayIso(date: string): string | undefined {
  return toIso(date, "T00:00:00.000");
}

export function endOfDayIso(date: string): string | undefined {
  return toIso(date, "T23:59:59.999");
}

function toIso(date: string, time: string): string | undefined {
  if (date === "") return undefined;

  // Строка без суффикса зоны разбирается как местное время — именно это и нужно.
  const parsed = new Date(`${date}${time}`);
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString();
}

/** Фильтры экрана — в параметры запроса `GET /admin/audit-log`. */
export function toAuditQuery(
  filters: AuditFilters,
  offset: number,
  limit: number = AUDIT_PAGE_SIZE,
) {
  const userId = filters.userId.trim();

  return {
    user_id: userId === "" ? undefined : userId,
    entity: filters.entity === "" ? undefined : filters.entity,
    action: filters.action === "" ? undefined : filters.action,
    from: startOfDayIso(filters.from),
    to: endOfDayIso(filters.to),
    limit,
    offset,
  };
}
