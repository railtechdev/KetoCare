import {
  BookMarked,
  BookOpen,
  Bot,
  Calculator,
  CalendarDays,
  FileText,
  Home,
  Inbox,
  ListTree,
  NotebookPen,
  Megaphone,
  Plug,
  Salad,
  ScrollText,
  Baby,
  ShoppingBasket,
  Sparkles,
  Stamp,
  UserCog,
  UserRound,
  Users,
  type LucideIcon,
} from "lucide-react";
import { lazy, type ReactElement } from "react";

import type { Role } from "../features/auth/roles";
import { PatientGate } from "../features/patients/PatientGate";
import { isCareRole } from "../features/doctor/types";
import { canEditCatalog } from "../features/products/types";

/**
 * Экраны загружаются по требованию, а не все сразу.
 *
 * Замер до разделения: `apps/web` собирался в ОДИН файл 1 612 кБ (451 кБ
 * gzip), и родитель на телефоне скачивал его целиком, прежде чем увидеть хоть
 * что-нибудь: вместе со своей главной — админку, карту пациента врача,
 * справочники, журнал аудита. Внутри: recharts с lodash — 705 кБ (нужны только
 * дневнику и отчёту), таблица TanStack — 136 кБ, генератор QR-кода — 71 кБ
 * (нужен один раз в жизни, при настройке второго фактора специалиста).
 *
 * Разделение по разделам, а не по ролям: раздел — это то, что человек
 * открывает, и граница загрузки должна совпадать с границей перехода.
 * Пока чанк едет, `SectionRoute` показывает скелетон — экран не мигает пустотой.
 */
const AdminPage = lazy(() =>
  import("../features/admin/AdminPage").then((m) => ({ default: m.AdminPage })),
);
const AssistantPage = lazy(() =>
  import("../features/assistant/AssistantPage").then((m) => ({
    default: m.AssistantPage,
  })),
);
const ClinicalArticlesPage = lazy(() =>
  import("../features/articles/ClinicalArticlesPage").then((m) => ({
    default: m.ClinicalArticlesPage,
  })),
);
const CalculatorPage = lazy(() =>
  import("../features/calculator/CalculatorPage").then((m) => ({
    default: m.CalculatorPage,
  })),
);
const DiaryPage = lazy(() =>
  import("../features/diary/DiaryPage").then((m) => ({ default: m.DiaryPage })),
);
const AdminHomePage = lazy(() =>
  import("../features/admin/AdminHomePage").then((m) => ({
    default: m.AdminHomePage,
  })),
);
const PatientsListView = lazy(() =>
  import("../features/doctor/PatientsListView").then((m) => ({
    default: m.PatientsListView,
  })),
);
const HomePage = lazy(() =>
  import("../features/home/HomePage").then((m) => ({ default: m.HomePage })),
);
const MenuPage = lazy(() =>
  import("../features/menu/MenuPage").then((m) => ({ default: m.MenuPage })),
);
const CatalogPage = lazy(() =>
  import("../features/products/CatalogPage").then((m) => ({
    default: m.CatalogPage,
  })),
);
const ProductsPage = lazy(() =>
  import("../features/products/ProductsPage").then((m) => ({
    default: m.ProductsPage,
  })),
);
const RecipesPage = lazy(() =>
  import("../features/recipes/RecipesPage").then((m) => ({
    default: m.RecipesPage,
  })),
);
const ReportsPage = lazy(() =>
  import("../features/reports/ReportsPage").then((m) => ({
    default: m.ReportsPage,
  })),
);
const ProfilePage = lazy(() =>
  import("../features/profile/ProfilePage").then((m) => ({
    default: m.ProfilePage,
  })),
);
const ChildPage = lazy(() =>
  import("../features/child/ChildPage").then((m) => ({ default: m.ChildPage })),
);

/**
 * Экран раздела. Роль — аргумент, потому что один и тот же ключ раздела
 * означает разные экраны: `products` для семьи и диетолога — справочник,
 * для администратора — редактор базы с импортом CSV и историей ревизий.
 *
 * Роль здесь определяет только вид экрана. Право читать и писать проверяет
 * сервер на каждом запросе (правило 5 CLAUDE.md).
 */
export type SectionScreen = (role: Role | undefined) => ReactElement;

export const SECTION_SCREENS: Record<string, SectionScreen> = {
  // Помощник — только у семьи и только с выбранным ребёнком: обращение обязано
  // идти с `patient_id`, иначе переписку не удалит `erase_patient` (ADR-0019),
  // а врач не увидит переписку своего пациента.
  assistant: () => (
    <PatientGate
      render={(patientId) => <AssistantPage patientId={patientId} />}
    />
  ),
  // Главная у семьи и у администратора отвечает на разные вопросы. У
  // специалиста главной нет: он работает от реестра пациентов (аудит продукта
  // 12.11.2026). Экран выбирается по роли; право читать проверяет сервер.
  home: (role) =>
    role === "admin" ? (
      <AdminHomePage />
    ) : (
      <PatientGate render={(patientId) => <HomePage patientId={patientId} />} />
    ),
  // Калькулятор отвечает на два разных вопроса, и роль решает, на какой.
  // Семье он считает блюдо ЕЁ ребёнку — ребёнок один или двое, и `PatientGate`
  // выбирает его сам. Специалисту он отвечает «выйдет ли соотношение на этих
  // продуктах» — вопрос о продуктах, а не о ребёнке; требовать выбрать пациента
  // до расчёта значило показывать когорту вместо калькулятора, и на пятидесяти
  // пациентах экран так и начинался — пятьюдесятью кнопками. Проверка блюда
  // против цели конкретного ребёнка живёт разделом его карты (ADR-0026).
  calculator: (role) =>
    isCareRole(role) ? (
      <CalculatorPage />
    ) : (
      <PatientGate
        render={(patientId) => <CalculatorPage patientId={patientId} />}
      />
    ),
  menu: () => (
    <PatientGate render={(patientId) => <MenuPage patientId={patientId} />} />
  ),
  diary: () => (
    <PatientGate render={(patientId) => <DiaryPage patientId={patientId} />} />
  ),
  recipes: () => <RecipesPage />,
  reports: () => (
    <PatientGate
      render={(patientId) => <ReportsPage patientId={patientId} />}
    />
  ),
  // Реестр пациентов. Карта пациента живёт не здесь, а своим уровнем адреса
  // (`/app/patients/<id>/<раздел>`, см. `routes/PatientRoute.tsx`): раздел
  // отвечает на вопрос «кто у меня есть», а карта — «что с этим ребёнком», и
  // держать их на одном адресе значило открывать карту параметром списка.
  patients: () => <PatientsListView />,
  // Справочник продуктов: семье на чтение, врачу и диетологу — с правкой
  // (ADR-0057), администратору — ещё и с импортом. Право проверяет сервер
  // (`_EDITOR_ROLES` в routers/products.py); здесь только UX.
  products: (role) =>
    role === "admin" ? (
      <AdminPage section="products" />
    ) : canEditCatalog(role) ? (
      <CatalogPage />
    ) : (
      <ProductsPage />
    ),
  // Клинические статьи помощника семьи — врач и диетолог (ADR-0093).
  articles: () => <ClinicalArticlesPage />,
  users: () => <AdminPage section="users" />,
  leads: () => <AdminPage section="leads" />,
  dictionaries: () => <AdminPage section="dictionaries" />,
  ai: () => <AdminPage section="ai" />,
  productArticles: () => <AdminPage section="productArticles" />,
  letterhead: () => <AdminPage section="letterhead" />,
  announcements: () => <AdminPage section="announcements" />,
  integrations: () => <AdminPage section="integrations" />,
  audit: () => <AdminPage section="audit" />,
  child: () => <ChildPage />,
  profile: () => <ProfilePage />,
};

/**
 * Разделы, объявленные в ролевой таблице, но пока без экрана.
 *
 * Пуст — и это правильное состояние: пункт меню, за которым ничего нет, хуже
 * его отсутствия (правило П3 канона). «Отчёты», «Ассистент» и «Сводки» убраны
 * из навигации до своих этапов и вернутся вместе с работой.
 *
 * Список оставлен намеренно: он нужен, когда раздел уже объявлен в ролевой
 * таблице, а экран ещё пишется, — иначе роутер уронил бы тест на отсутствии
 * экрана. Пустым он значит «таких разделов сейчас нет».
 */
export const PENDING_SECTIONS: readonly string[] = [];

/**
 * Значок раздела в навигации.
 *
 * Лежит рядом с сопоставлением «раздел → экран», а не в разметке навигации:
 * иначе новый раздел получал бы экран и оставался без значка, и в меню
 * появлялась дырка. Тест требует значок для каждого раздела ролевой таблицы.
 */
export const SECTION_ICONS: Record<string, LucideIcon> = {
  home: Home,
  calculator: Calculator,
  products: ShoppingBasket,
  recipes: Salad,
  articles: BookOpen,
  productArticles: BookMarked,
  menu: CalendarDays,
  diary: NotebookPen,
  reports: FileText,
  assistant: Bot,
  child: Baby,
  patients: Users,
  users: UserCog,
  leads: Inbox,
  dictionaries: ListTree,
  ai: Sparkles,
  letterhead: Stamp,
  announcements: Megaphone,
  integrations: Plug,
  audit: ScrollText,
  profile: UserRound,
};

/** Смысловые группы разделов кабинета (раздел 8.1 ТЗ) */
export type SectionGroup =
  "daily" | "nutrition" | "clinical" | "management" | "account";

export type SectionId =
  | "home"
  | "calculator"
  | "products"
  | "recipes"
  | "menu"
  | "diary"
  | "reports"
  | "assistant"
  | "child"
  | "patients"
  | "users"
  | "leads"
  | "dictionaries"
  | "ai"
  | "articles"
  | "productArticles"
  | "letterhead"
  | "announcements"
  | "integrations"
  | "audit"
  | "profile";

export interface Section {
  id: SectionId | string;
  group?: SectionGroup;
}

export const SECTION_GROUPS: Record<string, SectionGroup> = {
  home: "daily",
  diary: "daily",
  calculator: "nutrition",
  menu: "nutrition",
  recipes: "nutrition",
  products: "nutrition",
  articles: "nutrition",
  patients: "daily",
  reports: "clinical",
  child: "management",
  assistant: "management",
  users: "management",
  leads: "management",
  dictionaries: "management",
  ai: "management",
  productArticles: "management",
  letterhead: "management",
  announcements: "management",
  integrations: "management",
  audit: "management",
  profile: "account",
};

export const SECTION_GROUP_ORDER: readonly SectionGroup[] = [
  "daily",
  "nutrition",
  "clinical",
  "management",
  "account",
] as const;

export function getSectionGroup(section: string): SectionGroup {
  return SECTION_GROUPS[section] ?? "management";
}

/** 4 самых частых раздела роли для быстрого мобильного TabBar */
export const PRIMARY_MOBILE_SECTIONS: Record<Role, readonly string[]> = {
  parent: ["home", "menu", "diary", "assistant"],
  doctor: ["patients", "recipes", "products"],
  dietitian: ["patients", "recipes", "products"],
  admin: ["home", "users", "leads", "dictionaries"],
};
