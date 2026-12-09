import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import en from '../../locales/en.json'
import ru from '../../locales/ru.json'
import type { Patient } from '../../types'
import type { CatalogList, Food } from './types'
import {
  ApiError,
  getCatalogProduct,
  searchCatalog,
} from '../../lib/nutrition'
import { CatalogSearch, CatalogResults } from './CatalogSearch'
import {
  CATALOG_SOURCE_URL,
  CatalogProductCard,
  ODBL_LICENSE_URL,
  catalogSourceBadgeKey,
  catalogUseInPlan,
  isOpenCatalogFood,
} from './CatalogProductCard'
import {
  BarcodeScanner,
  canUseCameraScanner,
  lookupCatalogBarcode,
  normalizeBarcode,
} from './BarcodeScanner'
import { PlanWizard } from './PlanWizard'

vi.mock('../../lib/native', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/native')>()
  return {
    ...actual,
    takePhoto: vi.fn(),
  }
})

const PATIENT: Patient = {
  id: 1,
  name: 'Бобик',
  species: 'dog',
  breed: 'Лабрадор',
  birth_date: '2020-01-01',
  weight: 24.5,
  known_allergies: null,
  chronic_conditions: null,
  age_years: 6,
  created_at: '2026-01-01T10:00:00Z',
  updated_at: '2026-01-01T10:00:00Z',
}

const CATALOG_FOOD: Food = {
  id: 501,
  brand: 'Acme Pet',
  product_name: 'Adult Chicken Dry',
  species: 'dog',
  life_stage: 'adult',
  form: 'dry',
  is_complete: true,
  guaranteed_analysis: {
    protein: 25,
    fat: 12,
    fiber: 3,
    ash: 7,
    moisture: 10,
  },
  kcal_me_per_kg: 3600,
  ingredients: 'Chicken, rice',
  aafco_statement: 'Complete and balanced',
  source: 'open_pet_food_facts',
  source_id: '4600000000001',
  source_url: 'https://world.openpetfoodfacts.org/product/4600000000001',
  license: 'ODbL-1.0',
  last_verified_at: null,
  confidence: 0.75,
  created_at: '2026-12-01T10:00:00Z',
}

const MANUAL_FOOD: Food = {
  ...CATALOG_FOOD,
  id: 502,
  brand: 'Private',
  product_name: 'Home Food',
  source: 'manual',
  source_id: null,
  source_url: null,
  license: null,
}

const CATALOG_LIST: CatalogList = {
  items: [CATALOG_FOOD],
  total: 1,
  limit: 20,
  offset: 0,
}

function render(element: ReactElement): string {
  return renderToStaticMarkup(element)
}

function translationKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) {
    return [prefix]
  }
  return Object.entries(value)
    .flatMap(([key, child]) =>
      translationKeys(child, prefix ? `${prefix}.${key}` : key),
    )
    .sort()
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeAll(async () => {
  await i18n.changeLanguage('ru')
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('клиент каталога', () => {
  it('searchCatalog кодирует query и пагинацию', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(CATALOG_LIST))
    vi.stubGlobal('fetch', fetchMock)

    const page = await searchCatalog({ query: 'Acme Pet', limit: 20, offset: 40 })

    expect(page.total).toBe(1)
    expect(page.items[0].brand).toBe('Acme Pet')
    const [url] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/v1/nutrition/catalog/search')
    expect(url).toContain('query=Acme%20Pet')
    expect(url).toContain('limit=20')
    expect(url).toContain('offset=40')
  })

  it('getCatalogProduct отдаёт 404 как ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ detail: 'not_found' }, 404)),
    )

    const error = await getCatalogProduct('4600000000009').catch(
      (cause: unknown) => cause,
    )

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 404 })
  })

  it('getCatalogProduct кодирует штрихкод в пути', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(CATALOG_FOOD))
    vi.stubGlobal('fetch', fetchMock)

    const food = await getCatalogProduct('4600000000001')

    expect(food.id).toBe(501)
    const [url] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/v1/nutrition/catalog/4600000000001')
  })
})

describe('штрихкод', () => {
  it('нормализует ручной ввод', () => {
    expect(normalizeBarcode(' 460 000-000 0001 ')).toBe('4600000000001')
  })

  it('находит продукт по штрихкоду', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(CATALOG_FOOD)))

    const outcome = await lookupCatalogBarcode('4600000000001')

    expect(outcome.status).toBe('found')
    if (outcome.status === 'found') {
      expect(outcome.food.product_name).toBe('Adult Chicken Dry')
    }
  })

  it('404 превращает в not_found, а не в ошибку', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ detail: 'not_found' }, 404)),
    )

    const outcome = await lookupCatalogBarcode('0000000000000')

    expect(outcome).toEqual({ status: 'not_found' })
  })

  it('пустой ввод не ходит в сеть', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    const outcome = await lookupCatalogBarcode('   ')

    expect(outcome).toEqual({ status: 'not_found' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('без BarcodeDetector остаётся ручной ввод', () => {
    expect(canUseCameraScanner()).toBe(false)

    const html = render(
      createElement(BarcodeScanner, {
        online: true,
        onScanLabel: vi.fn(),
      }),
    )

    expect(html).toContain('Штрихкод')
    expect(html).toContain('Сканер камеры недоступен')
    expect(html).not.toContain('Сканировать камерой')
  })
})

describe('состояния поиска каталога', () => {
  it('показывает пустое состояние', () => {
    const html = render(
      createElement(CatalogResults, {
        items: [],
        total: 0,
        loading: false,
        error: null,
        page: 1,
        pageCount: 1,
      }),
    )

    expect(html).toContain('Ничего не найдено')
  })

  it('показывает список продуктов и атрибуцию', () => {
    const html = render(
      createElement(CatalogResults, {
        items: [CATALOG_FOOD],
        total: 1,
        loading: false,
        error: null,
        page: 1,
        pageCount: 1,
      }),
    )

    expect(html).toContain('Acme Pet')
    expect(html).toContain('Adult Chicken Dry')
    expect(html).toContain('Open Pet Food Facts')
    expect(html).toContain('ODbL')
  })

  it('показывает ошибку с кнопкой повтора', () => {
    const html = render(
      createElement(CatalogResults, {
        items: [],
        total: 0,
        loading: false,
        error: 'Нет сети',
        page: 1,
        pageCount: 1,
        onRetry: vi.fn(),
      }),
    )

    expect(html).toContain('Не удалось загрузить каталог')
    expect(html).toContain('Нет сети')
    expect(html).toContain('Повторить')
  })

  it('показывает skeleton при загрузке', () => {
    const html = render(
      createElement(CatalogResults, {
        items: [],
        total: 0,
        loading: true,
        error: null,
        page: 1,
        pageCount: 1,
      }),
    )

    expect(html).toContain('animate-pulse')
  })
})

describe('карточка каталога', () => {
  it('показывает бейдж «Открытый каталог» и атрибуцию ODbL', () => {
    expect(isOpenCatalogFood(CATALOG_FOOD)).toBe(true)
    expect(catalogSourceBadgeKey(CATALOG_FOOD)).toBe(
      'nutrition.catalog.badge.open',
    )

    const html = render(createElement(CatalogProductCard, { food: CATALOG_FOOD }))

    expect(html).toContain('Открытый каталог')
    expect(html).toContain('Open Pet Food Facts')
    expect(html).toContain('ODbL 1.0')
    expect(html).toContain(ODBL_LICENSE_URL)
    expect(html).toContain(CATALOG_SOURCE_URL)
    expect(html).toContain('3\u00a0600')
    expect(html).toContain('Полнорационный')
  })

  it('для ручного корма не показывает атрибуцию ODbL', () => {
    const html = render(createElement(CatalogProductCard, { food: MANUAL_FOOD }))

    expect(isOpenCatalogFood(MANUAL_FOOD)).toBe(false)
    expect(html).not.toContain('Open Pet Food Facts')
  })

  it('кнопка «Использовать в плане» передаёт корм в callback', () => {
    const onUseInPlan = vi.fn()

    expect(catalogUseInPlan(CATALOG_FOOD, onUseInPlan)).toBe(true)
    expect(onUseInPlan).toHaveBeenCalledWith(CATALOG_FOOD)
    expect(catalogUseInPlan(CATALOG_FOOD, undefined)).toBe(false)

    const html = render(
      createElement(CatalogProductCard, {
        food: CATALOG_FOOD,
        onUseInPlan,
        onScanLabel: vi.fn(),
      }),
    )
    expect(html).toContain('Использовать в плане')
    expect(html).toContain('Сфотографировать этикетку')
  })
})

describe('поиск каталога в NutritionPage', () => {
  it('CatalogSearch рендерит форму и состояния', () => {
    const html = render(
      createElement(CatalogSearch, {
        online: true,
        onUseInPlan: vi.fn(),
        onScanLabel: vi.fn(),
      }),
    )

    expect(html).toContain('Поиск в каталоге')
    expect(html).toContain('Бренд, название или штрихкод')
    expect(html).toContain('Все виды')
    expect(html).toContain('Все стадии')
  })
})

describe('мастер плана с кормом из каталога', () => {
  it('предвыбирает корм по initialFoodId', () => {
    const html = render(
      createElement(PlanWizard, {
        patient: PATIENT,
        profile: null,
        foods: [CATALOG_FOOD],
        online: true,
        initialFoodId: CATALOG_FOOD.id,
        onCancel: vi.fn(),
        onProfileSaved: vi.fn(),
        onPlanCreated: vi.fn(),
      }),
    )

    expect(html).toContain('value="501" selected')
    expect(html).toContain('Acme Pet · Adult Chicken Dry')
  })
})

describe('переводы каталога', () => {
  it('наборы ключей nutrition.catalog совпадают в ru и en', () => {
    expect(translationKeys(ru.nutrition.catalog)).toEqual(
      translationKeys(en.nutrition.catalog),
    )
    expect(translationKeys(ru.nutrition.catalog)).toContain(
      'attributionLicense',
    )
    expect(translationKeys(ru.nutrition.catalog)).toContain(
      'barcode.notFoundTitle',
    )
  })
})
