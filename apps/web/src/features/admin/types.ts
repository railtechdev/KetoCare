import type { components } from "@ketocare/api-client";

type Schemas = components["schemas"];

export type AdminUser = Schemas["AdminUserRead"];
export type AdminUserUpdate = Schemas["AdminUserUpdate"];
export type AuditEntry = Schemas["AuditLogRead"];
export type DictionaryEntry = Schemas["DictionaryEntryRead"];
export type DictionaryEntryCreateBody = Schemas["DictionaryEntryCreate"];
export type DictionaryEntryUpdateBody = Schemas["DictionaryEntryUpdate"];
export type Product = Schemas["ProductRead"];
export type ProductCreateBody = Schemas["ProductCreate"];
export type ProductUpdateBody = Schemas["ProductUpdate"];
export type ProductDeriveBody = Schemas["ProductDerive"];
export type ImportReport = Schemas["ProductImportReport"];
export type ImportRowError = Schemas["ImportRowError"];

/**
 * Подразделы админки (раздел 8.1 ТЗ: users, products, recipes, dictionaries,
 * audit). Рецепты сюда не входят: их база общая с диетологом и живёт в разделе
 * `recipes`, а не в администрировании.
 */
export type Lead = Schemas["LeadRead"];

export const ADMIN_SECTIONS = [
  "users",
  "leads",
  "products",
  "dictionaries",
  // Ключ, модели, бюджеты и лимиты ИИ (ADR-0080).
  "ai",
  // Статьи помощника о работе приложения (ADR-0093).
  "productArticles",
  // Логотип, название и реквизиты клиники на документах (ADR-0092).
  "letterhead",
  // Объявления клиники семьям в Telegram (ADR-0097).
  "announcements",
  // Telegram-бот и другие внешние сервисы (ADR-0096).
  "integrations",
  "audit",
] as const;

export type AdminSection = (typeof ADMIN_SECTIONS)[number];

export function isAdminSection(value: string): value is AdminSection {
  return (ADMIN_SECTIONS as readonly string[]).includes(value);
}

/**
 * Верхняя граница страницы API (`MAX_PAGE_SIZE` в apps/api/deps/query.py):
 * запрос с большим `limit` сервер отклоняет как ошибку валидации.
 */
export const MAX_PAGE_SIZE = 200;

export type ProductCategory = components["schemas"]["ProductCategoryRead"];
