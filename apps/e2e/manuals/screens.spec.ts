import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import {
  type APIRequestContext,
  type Browser,
  type Page,
  request as playwrightRequest,
  test,
} from "@playwright/test";

import { daysAgo, today } from "../src/api";
import {
  API_URL,
  BOT_API_TOKEN,
  DOCTOR_TOTP_SECRET,
  MINIAPP_URL,
  PASSWORD,
  ROOT,
} from "../src/env";
import { signedInitData } from "../src/miniapp";
import { flushRateLimits } from "../src/redis";
import { TOTP_STEP_SECONDS, totp } from "../src/totp";

/**
 * Screenshots for `docs/manuals`. Each `shot()` writes `docs/manuals/img/<name>.png`;
 * the manuals reference these names, so renaming one means editing the text too.
 *
 * Data comes from `infra/scripts/seed_manuals.py` (an invented clinic) plus the
 * dishes and menu days composed below through the API, the same way a
 * specialist does it in the cabinet.
 */

const OUT = resolve(ROOT, "docs/manuals/img");
const DESKTOP = { width: 1280, height: 800 };
const PHONE = { width: 390, height: 844 };

const DOCTOR = "doctor@clinic.example";
const ADMIN = "admin@clinic.example";
const PARENT = "parent@clinic.example";
const TELEGRAM_ID = 900_000_101;

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  mkdirSync(OUT, { recursive: true });
  await flushRateLimits();
});

async function shot(page: Page, name: string, fullPage = false): Promise<void> {
  // Let charts finish their entry animation and fonts settle.
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(800);
  await page.screenshot({ path: resolve(OUT, `${name}.png`), fullPage });
}

const lastStep = new Map<string, number>();

async function staffLogin(page: Page, email: string): Promise<void> {
  const step = Math.floor(Date.now() / 1000 / TOTP_STEP_SECONDS);
  if (step <= (lastStep.get(email) ?? -1)) {
    await page.waitForTimeout(
      (step + 1) * TOTP_STEP_SECONDS * 1000 - Date.now() + 500,
    );
  }
  lastStep.set(email, Math.floor(Date.now() / 1000 / TOTP_STEP_SECONDS));
  const response = await page.request.post("/api/v1/auth/login", {
    data: { email, password: PASSWORD, totp_code: totp(DOCTOR_TOTP_SECRET) },
  });
  if (!response.ok()) throw new Error(`${email}: ${response.status()}`);
}

async function json<T>(
  response: Promise<import("@playwright/test").APIResponse>,
): Promise<T> {
  const done = await response;
  if (!done.ok()) {
    throw new Error(`${done.url()} → ${done.status()} ${await done.text()}`);
  }
  const body = await done.text();
  return (body ? JSON.parse(body) : undefined) as T;
}

interface Patient {
  id: string;
  full_name: string;
}

async function patients(request: APIRequestContext): Promise<Patient[]> {
  const body = await json<{ items: Patient[] }>(
    request.get("/api/v1/patients?limit=50&offset=0"),
  );
  return body.items;
}

interface Product {
  id: string;
  name_ru: string;
  kcal_100g: number;
  fat_100g: number;
  protein_100g: number;
  carbs_100g: number;
  fiber_100g: number | null;
}

async function productsByName(
  request: APIRequestContext,
): Promise<Map<string, Product>> {
  const body = await json<{ items: Product[] }>(
    request.get("/api/v1/products?limit=100&offset=0"),
  );
  return new Map(body.items.map((item) => [item.name_ru, item]));
}

const DISHES: { title: string; products: string[]; steps: string }[] = [
  {
    title: "Омлет со шпинатом и сливками",
    products: ["Яйцо куриное", "Сливки 33%", "Шпинат", "Масло сливочное"],
    steps:
      "Взбить яйцо со сливками. Шпинат прогреть на масле, залить яйцом и готовить под крышкой 4–5 минут.",
  },
  {
    title: "Лосось с брокколи",
    products: ["Лосось", "Брокколи", "Масло оливковое"],
    steps:
      "Лосось и брокколи запечь 15 минут при 180 °C. Полить маслом перед подачей.",
  },
  {
    title: "Курица с авокадо",
    products: ["Куриная грудка", "Авокадо", "Масло оливковое"],
    steps: "Курицу отварить и нарезать, смешать с авокадо и маслом.",
  },
  {
    title: "Кокосовый десерт",
    products: ["Сливки 33%", "Кокосовое масло", "Миндаль"],
    steps: "Сливки взбить с растопленным кокосовым маслом, посыпать миндалём.",
  },
];

/** Dishes for one child, grams picked by the solver for one meal of the prescription. */
async function composeDishes(
  request: APIRequestContext,
  patientId: string,
): Promise<string[]> {
  const products = await productsByName(request);
  const ids: string[] = [];
  for (const dish of DISHES) {
    const solved = await json<{
      dish: { items: { product_id: string; grams: number }[] };
    }>(
      request.post("/api/v1/calc/solve", {
        data: {
          patient_id: patientId,
          ingredients: dish.products.map((name) => {
            const product = products.get(name)!;
            return {
              product_id: product.id,
              kcal: product.kcal_100g,
              fat: product.fat_100g,
              protein: product.protein_100g,
              carbs: product.carbs_100g,
              fiber: product.fiber_100g ?? 0,
            };
          }),
          targets: { ratio: 3, kcal: 300 },
        },
      }),
    );
    const created = await json<{ id: string }>(
      request.post(`/api/v1/patients/${patientId}/custom-dishes`, {
        data: {
          title: dish.title,
          instructions: dish.steps,
          ingredients: solved.dish.items.map((item) => ({
            product_id: item.product_id,
            grams: item.grams,
          })),
        },
      }),
    );
    ids.push(created.id);
  }
  return ids;
}

async function composeDays(
  request: APIRequestContext,
  patientId: string,
  dishes: string[],
): Promise<void> {
  for (const offset of [-1, 0, 1, 2]) {
    const date = daysAgo(-offset);
    await json(
      request.put(`/api/v1/patients/${patientId}/menus`, {
        data: {
          date,
          items: dishes.map((id, index) => ({
            meal_index: index + 1,
            custom_dish_id: id,
          })),
        },
      }),
    );
  }
}

async function markEaten(
  request: APIRequestContext,
  patientId: string,
  date: string,
  count: number,
): Promise<void> {
  const day = await json<{ items: { id: string }[] }>(
    request.get(`/api/v1/patients/${patientId}/menus?date=${date}`),
  );
  for (const item of day.items.slice(0, count)) {
    await json(
      request.post(
        `/api/v1/patients/${patientId}/menus/items/${item.id}/eaten`,
        { data: { eaten: true } },
      ),
    );
  }
}

async function linkTelegram(
  doctor: APIRequestContext,
  patientId: string,
): Promise<void> {
  const { code } = await json<{ code: string }>(
    doctor.post(`/api/v1/patients/${patientId}/access-codes`),
  );
  const bot = await playwrightRequest.newContext({
    baseURL: API_URL,
    extraHTTPHeaders: { "X-Bot-Token": BOT_API_TOKEN },
  });
  await json(
    bot.post("/api/v1/auth/access-codes/activate-telegram", {
      data: {
        code,
        chat_id: TELEGRAM_ID,
        telegram_user_id: TELEGRAM_ID,
        first_name: "Мария",
      },
    }),
  );
  await bot.dispose();
}

async function desktop(browser: Browser): Promise<Page> {
  const context = await browser.newContext({ viewport: DESKTOP });
  return context.newPage();
}

let anya = "";

test("prepare", async ({ browser }) => {
  const page = await desktop(browser);
  await staffLogin(page, DOCTOR);
  const list = await patients(page.request);
  anya = list.find((p) => p.full_name === "Аня Иванова")!.id;
  const dishes = await composeDishes(page.request, anya);
  await composeDays(page.request, anya, dishes);
  await linkTelegram(page.request, anya);

  const family = await desktop(browser);
  const login = await family.request.post("/api/v1/auth/login", {
    data: { email: PARENT, password: PASSWORD },
  });
  if (!login.ok()) throw new Error(`parent: ${login.status()}`);
  await markEaten(family.request, anya, daysAgo(1), 4);
  await markEaten(family.request, anya, today(), 2);
});

test("specialist", async ({ browser }) => {
  const page = await desktop(browser);

  await page.goto("/login");
  await shot(page, "login");

  await staffLogin(page, DOCTOR);
  await page.goto("/app/home");
  await shot(page, "staff-patients");

  const card = `/app/patients/${anya}`;
  for (const [view, name] of [
    ["summary", "staff-summary"],
    ["prescription", "staff-prescription"],
    ["dishes", "staff-dishes"],
    ["menu", "staff-menu"],
    ["diary?kind=ketones", "staff-diary"],
    ["reports", "staff-reports"],
    ["profile", "staff-profile"],
  ] as const) {
    await page.goto(`${card}/${view}`);
    await shot(page, name);
  }

  // Dishes are listed alphabetically: «Лосось с брокколи» is the third.
  await page.goto(`${card}/dishes`);
  await page.getByText("Изменить", { exact: true }).nth(2).click();
  await shot(page, "staff-dish-editor");
});

test("family", async ({ browser }) => {
  const context = await browser.newContext({
    viewport: PHONE,
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const phone = await context.newPage();
  const initData = signedInitData(TELEGRAM_ID, new Date(), "Мария");
  await phone.goto(
    `${MINIAPP_URL}/#tgWebAppData=${encodeURIComponent(initData)}`,
  );
  await shot(phone, "family-today");

  for (const [tab, name] of [
    ["Дневник", "family-diary"],
    ["Блюда", "family-dishes"],
  ] as const) {
    await phone.getByRole("button", { name: tab }).first().click();
    await shot(phone, name);
  }
});

test("admin", async ({ browser }) => {
  const page = await desktop(browser);
  await staffLogin(page, ADMIN);
  for (const section of [
    "home",
    "users",
    "ai",
    "announcements",
    "integrations",
    "audit",
  ]) {
    await page.goto(`/app/${section}`);
    await shot(page, `admin-${section}`);
  }
});
