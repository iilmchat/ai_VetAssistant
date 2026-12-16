import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import adminSource from '../../components/AdminNutritionReviews.tsx?raw'
import i18n from '../../i18n'
import en from '../../locales/en.json'
import ru from '../../locales/ru.json'
import type { Patient } from '../../types'
import {
  ReviewContextModal,
  ReviewQueueView,
} from '../../components/AdminNutritionReviews'
import type {
  FeedingLog,
  FeedingPlan,
  Food,
  FoodAnalysis,
  Ingredient,
  NutritionProfile,
  NutritionReview,
  Recipe,
  ReviewContext,
  WeightLog,
} from './types'
import { BarcodeScanner } from './BarcodeScanner'
import { BcsScale } from './BcsScale'
import { CatalogProductCard } from './CatalogProductCard'
import { CatalogSearch } from './CatalogSearch'
import { Diary } from './Diary'
import { FoodLabelForm } from './FoodLabelForm'
import { FoodLibrary } from './FoodLibrary'
import { FoodScanner } from './FoodScanner'
import { NutritionPage } from './NutritionPage'
import { Overview } from './Overview'
import { PlanCard } from './PlanCard'
import { PlanStepHealth } from './PlanStepHealth'
import { buildWizardForm, PlanWizard } from './PlanWizard'
import { RecipeBuilder } from './RecipeBuilder'
import { RecipeItemRow } from './RecipeItemRow'
import { RecipeList } from './RecipeList'
import { VetReport } from './VetReport'
import { WarningBanner } from './WarningBanner'
import { WeightChart } from './WeightChart'

vi.mock('../../lib/native', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/native')>()
  return {
    ...actual,
    isCameraAvailable: vi.fn(() => false),
    takePhoto: vi.fn(),
    pickPhoto: vi.fn(),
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

const PROFILE: NutritionProfile = {
  id: 1,
  patient_id: 1,
  neutered: true,
  activity_level: 'moderate',
  bcs: 5,
  mcs: null,
  target_weight_kg: 22,
  current_food_id: 10,
  diet_type: 'commercial',
  food_allergies: null,
  medical_conditions: [],
  notes: null,
  created_at: '2026-01-01T10:00:00Z',
  updated_at: '2026-01-01T10:00:00Z',
}

const FOOD: Food = {
  id: 10,
  brand: 'Acana',
  product_name: 'Adult Dog',
  species: 'dog',
  life_stage: 'adult',
  form: 'dry',
  is_complete: true,
  guaranteed_analysis: {
    protein: 27,
    fat: 15,
    fiber: 3,
    ash: 7,
    moisture: 10,
    calcium: 1.2,
    phosphorus: 1,
  },
  kcal_me_per_kg: 4000,
  ingredients: 'Курица, рис',
  aafco_statement: 'Полнорационный корм',
  source: 'manual',
  source_id: null,
  source_url: null,
  license: null,
  last_verified_at: null,
  confidence: null,
  created_at: '2026-01-01T10:00:00Z',
}

const PLAN: FeedingPlan = {
  id: 7,
  patient_id: 1,
  version: 2,
  status: 'draft',
  rer_kcal: 394,
  mer_kcal: 590,
  mer_factor: 1.4,
  kcal_target_min: 590,
  kcal_target_max: 670,
  water_ml_min: 500,
  water_ml_max: 600,
  bcs: 5,
  target_weight_kg: 22,
  vet_review_required: false,
  safety_flags: ['not_complete_food'],
  explanation: 'Ориентировочная потребность рассчитана по массе.',
  sources: ['WSAVA Global Nutrition Guidelines'],
  created_at: '2026-12-01T10:00:00Z',
  valid_until: null,
  items: [
    {
      id: 1,
      food_id: 10,
      role: 'main',
      grams_per_day: 90,
      kcal_per_day: 630,
      meals_per_day: 2,
      schedule: ['08:00', '20:00'],
      notes: null,
    },
  ],
}

const REVIEW: NutritionReview = {
  id: 11,
  plan_id: 7,
  recipe_id: null,
  patient_id: 1,
  status: 'pending',
  comment: null,
  reviewer_id: null,
  rules_version: '2026.12',
  created_at: '2026-12-09T10:00:00Z',
  resolved_at: null,
}

const REVIEW_CONTEXT: ReviewContext = {
  review: REVIEW,
  history: [],
  patient: {
    id: 1,
    name: 'Бобик',
    species: 'dog',
    breed: 'Лабрадор',
    birth_date: '2020-01-01',
    weight: 24.5,
    known_allergies: null,
    chronic_conditions: null,
  },
  profile: null,
  plan: null,
  recipe: null,
}

const ANALYSIS: FoodAnalysis = {
  id: 42,
  status: 'done',
  parsed: {
    brand: 'Royal Canin',
    product_name: 'Adult Dog',
    species: 'dog',
    life_stage: 'adult',
    form: 'dry',
    guaranteed_analysis: { protein: 27, fat: 15 },
    kcal_me_per_kg: 3900,
    ingredients: 'Курица, рис',
    is_complete: true,
  },
  confidence: 0.9,
  warnings: [],
  ocr_text: null,
  error: null,
  created_at: '2026-12-01T10:00:00Z',
  processed_at: '2026-12-01T10:00:05Z',
}

const INGREDIENT: Ingredient = {
  id: 1,
  name_ru: 'Курица',
  name_en: 'Chicken',
  category: 'meat',
  species: 'both',
  basis: 'per_100g_raw',
  nutrients: { water: 75, protein: 20, fat: 5, kcal: 130 },
  is_supplement: false,
  confidence: null,
  source_ref: null,
}

const RECIPE: Recipe = {
  id: 7,
  patient_id: 1,
  name: 'Курица с рисом',
  status: 'draft',
  is_active: false,
  total_kcal: 480,
  total_grams: 200,
  nutrients: { kcal: 480 },
  adequacy: {
    findings: [],
    nutrient_data_incomplete: false,
    activation_allowed: false,
    vet_review_required: true,
  },
  kcal_per_day: 590,
  grams_per_day: 245,
  meals_per_day: 2,
  cooking_loss: 0,
  rules_version: '2026.12',
  reviewer_id: null,
  reviewed_at: null,
  review_comment: null,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
  items: [{ id: 1, ingredient_id: 1, grams: 100, state: 'raw', note: null }],
}

const FEEDING_LOG: FeedingLog = {
  id: 1,
  patient_id: 1,
  food_id: 10,
  amount_g: 90,
  kcal: 360,
  eaten_at: '2026-12-01T10:00:00Z',
  note: null,
}

const WEIGHT_LOG: WeightLog = {
  id: 1,
  patient_id: 1,
  weight_kg: 24.5,
  bcs: 5,
  measured_at: '2026-12-01T10:00:00Z',
}

function render(element: ReactElement): string {
  return renderToStaticMarkup(element)
}

function tags(html: string, tag: string): string[] {
  return html.match(new RegExp(`<${tag}\\b[^>]*>`, 'g')) ?? []
}

function attr(tag: string, name: string): string | null {
  const match = new RegExp(`\\b${name}="([^"]*)"`).exec(tag)
  return match ? match[1] : null
}

function hasClass(tag: string, className: string): boolean {
  const value = attr(tag, 'class')
  return value !== null && value.split(/\s+/).includes(className)
}

function buttons(html: string): { tag: string; body: string }[] {
  const result: { tag: string; body: string }[] = []
  const regex = /<button\b[^>]*>[\s\S]*?<\/button>/g
  let match: RegExpExecArray | null
  while ((match = regex.exec(html)) !== null) {
    const block = match[0]
    const end = block.indexOf('>')
    result.push({
      tag: block.slice(0, end + 1),
      body: block.slice(end + 1, -'</button>'.length),
    })
  }
  return result
}

function expectIconOnlyButtonsHaveLabels(html: string) {
  for (const button of buttons(html)) {
    const text = button.body.replace(/<[^>]+>/g, '').trim()
    const hasAriaLabel = attr(button.tag, 'aria-label') !== null
    const hasTitle = attr(button.tag, 'title') !== null
    if (text === '') {
      expect(hasAriaLabel || hasTitle).toBe(true)
    }
  }
}

function expectDecorativeIconsHidden(html: string) {
  for (const svg of tags(html, 'svg')) {
    const hidden = attr(svg, 'aria-hidden') === 'true'
    const labeled =
      attr(svg, 'aria-label') !== null || attr(svg, 'aria-labelledby') !== null
    const imgRole = attr(svg, 'role') === 'img' && labeled
    expect(hidden || labeled || imgRole).toBe(true)
  }
}

function expectButtonsHaveType(html: string) {
  for (const tag of tags(html, 'button')) {
    const type = attr(tag, 'type')
    expect(['button', 'submit', 'reset']).toContain(type)
  }
}

function expectFormControlsLabeled(html: string) {
  const ids = new Set<string>()
  for (const label of tags(html, 'label')) {
    const target = attr(label, 'for')
    if (target) {
      ids.add(target)
    }
  }
  for (const tagName of ['input', 'select', 'textarea']) {
    for (const tag of tags(html, tagName)) {
      const id = attr(tag, 'id')
      const labeled =
        (id !== null && ids.has(id)) ||
        attr(tag, 'aria-label') !== null ||
        attr(tag, 'aria-labelledby') !== null
      expect(
        labeled,
        `Control without label: ${tag.slice(0, 160)}`,
      ).toBe(true)
    }
  }
}

function expectTabPanelsLinked(html: string, scope?: string) {
  const source = scope ?? html
  const tabTags = tags(source, 'button').filter(
    (tag) => attr(tag, 'role') === 'tab',
  )
  expect(tabTags.length).toBeGreaterThan(0)
  for (const tab of tabTags) {
    expect(attr(tab, 'aria-selected')).not.toBeNull()
    expect(attr(tab, 'aria-controls')).not.toBeNull()
  }
  const selected = tabTags.find((tag) => attr(tag, 'aria-selected') === 'true')
  expect(selected).toBeDefined()
  const controls = attr(selected!, 'aria-controls')
  const tabId = attr(selected!, 'id')
  expect(controls).not.toBeNull()
  expect(tabId).not.toBeNull()
  expect(html).toMatch(
    new RegExp(
      `<[a-z]+[^>]*id="${controls}"[^>]*role="tabpanel"[\\s\\S]*?aria-labelledby="${tabId}"|<[a-z]+[^>]*role="tabpanel"[^>]*id="${controls}"[^>]*aria-labelledby="${tabId}"`,
    ),
  )
}

beforeAll(async () => {
  await i18n.changeLanguage('ru')
})

describe('U-12: доступность модуля питания и админ-ревью', () => {
  it('NutritionPage: h1, вкладки с aria-controls и связанная панель', () => {
    const html = render(
      createElement(NutritionPage, {
        patients: [PATIENT],
        activePatientId: PATIENT.id,
        onSelectPatient: vi.fn(),
        onCreatePatient: vi.fn(),
      }),
    )

    expect(html).toContain('<h1')
    expect(html).toContain('role="tablist"')
    expectTabPanelsLinked(html)
    expectFormControlsLabeled(html)
    expectButtonsHaveType(html)
    expectIconOnlyButtonsHaveLabels(html)
    expectDecorativeIconsHidden(html)
  })

  it('PlanWizard и шаги: заголовок h2, поля связаны с label, ошибки role=alert', () => {
    const wizardHtml = render(
      createElement(PlanWizard, {
        patient: PATIENT,
        profile: PROFILE,
        foods: [FOOD],
        online: true,
        onCancel: vi.fn(),
        onProfileSaved: vi.fn(),
        onPlanCreated: vi.fn(),
      }),
    )
    expect(wizardHtml).toContain('<h2')
    expect(wizardHtml).not.toContain('<h1')
    expectFormControlsLabeled(wizardHtml)
    expectButtonsHaveType(wizardHtml)
    expectIconOnlyButtonsHaveLabels(wizardHtml)

    const form = buildWizardForm(PATIENT, PROFILE)
    const healthHtml = render(
      createElement(PlanStepHealth, {
        form: { ...form, conditions: ['ckd'] },
        errors: ['nutrition.stepHealth.ackRequired'],
        onChange: vi.fn(),
      }),
    )
    expectFormControlsLabeled(healthHtml)
    expect(healthHtml).toContain('role="alert"')
    expect(healthHtml).toContain('aria-invalid="true"')
    expect(healthHtml).toContain('aria-describedby="nutrition-step-health-errors"')
  })

  it('PlanCard, BcsScale, WarningBanner: семантика и aria-атрибуты', () => {
    const cardHtml = render(createElement(PlanCard, { plan: PLAN, foods: [FOOD] }))
    expect(cardHtml).toContain('<article')
    expect(cardHtml).toContain('aria-label=')
    expectButtonsHaveType(cardHtml)
    expectIconOnlyButtonsHaveLabels(cardHtml)
    expectDecorativeIconsHidden(cardHtml)

    const bcsHtml = render(
      createElement(BcsScale, { value: 5, onChange: vi.fn(), species: 'dog' }),
    )
    expect(bcsHtml).toContain('role="group"')
    expect(bcsHtml).toContain('aria-pressed="true"')
    expectButtonsHaveType(bcsHtml)
    expectIconOnlyButtonsHaveLabels(bcsHtml)

    const bannerHtml = render(
      createElement(WarningBanner, {
        variant: 'critical',
        title: 'Важно',
        text: 'Текст',
        action: { label: 'Повторить', onClick: vi.fn() },
      }),
    )
    expect(bannerHtml).toContain('role="alert"')
    expect(bannerHtml).toContain('min-h-11')
    expectButtonsHaveType(bannerHtml)
  })

  it('формы: FoodLabelForm, FoodScanner, Diary, WeightChart, VetReport', () => {
    const foodFormHtml = render(
      createElement(FoodLabelForm, {
        online: true,
        onCancel: vi.fn(),
      }),
    )
    expectFormControlsLabeled(foodFormHtml)
    expectButtonsHaveType(foodFormHtml)
    expectIconOnlyButtonsHaveLabels(foodFormHtml)
    expect(foodFormHtml).toContain('aria-invalid=')

    const scannerHtml = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialAnalysis: ANALYSIS,
      }),
    )
    expectFormControlsLabeled(scannerHtml)
    expectButtonsHaveType(scannerHtml)
    expectIconOnlyButtonsHaveLabels(scannerHtml)
    expect(scannerHtml).toContain('<label')

    const diaryHtml = render(
      createElement(Diary, {
        patient: PATIENT,
        online: true,
        foods: [FOOD],
        logs: [FEEDING_LOG],
      }),
    )
    expectFormControlsLabeled(diaryHtml)
    expectButtonsHaveType(diaryHtml)
    expectIconOnlyButtonsHaveLabels(diaryHtml)
    for (const button of buttons(diaryHtml)) {
      if (attr(button.tag, 'aria-label') !== null) {
        expect(
          hasClass(button.tag, 'min-h-11') && hasClass(button.tag, 'min-w-11'),
        ).toBe(true)
      }
    }

    const weightHtml = render(
      createElement(WeightChart, {
        patient: PATIENT,
        online: true,
        profile: PROFILE,
        weights: [WEIGHT_LOG],
      }),
    )
    expectFormControlsLabeled(weightHtml)
    expectButtonsHaveType(weightHtml)
    expectIconOnlyButtonsHaveLabels(weightHtml)
    expectDecorativeIconsHidden(weightHtml)
    for (const button of buttons(weightHtml)) {
      if (attr(button.tag, 'aria-label') !== null) {
        expect(
          hasClass(button.tag, 'min-h-11') && hasClass(button.tag, 'min-w-11'),
        ).toBe(true)
      }
    }

    const reportHtml = render(
      createElement(VetReport, {
        patient: PATIENT,
        online: true,
        report: {
          patient_id: 1,
          markdown: '# Отчёт',
          generated_at: '2026-12-01T10:00:00Z',
        },
      }),
    )
    expectFormControlsLabeled(reportHtml)
    expectButtonsHaveType(reportHtml)
  })

  it('Recipes: список, конструктор и строка ингредиента', () => {
    const listHtml = render(
      createElement(RecipeList, {
        patient: PATIENT,
        online: true,
        recipes: [RECIPE],
      }),
    )
    expectButtonsHaveType(listHtml)
    expectIconOnlyButtonsHaveLabels(listHtml)
    expect(listHtml).toContain('<h2')

    const builderHtml = render(
      createElement(RecipeBuilder, {
        patient: PATIENT,
        online: true,
        ingredients: [INGREDIENT],
        onBack: vi.fn(),
      }),
    )
    expectFormControlsLabeled(builderHtml)
    expectButtonsHaveType(builderHtml)
    expectIconOnlyButtonsHaveLabels(builderHtml)
    expectDecorativeIconsHidden(builderHtml)

    const rowHtml = render(
      createElement(RecipeItemRow, {
        item: {
          key: 'row-1',
          ingredient_id: 1,
          name: 'Курица',
          grams: '100',
          state: 'raw',
        },
        onGramsChange: vi.fn(),
        onStateChange: vi.fn(),
        onRemove: vi.fn(),
      }),
    )
    expectFormControlsLabeled(rowHtml)
    expectIconOnlyButtonsHaveLabels(rowHtml)
  })

  it('FoodLibrary, Catalog, Barcode: вкладки, поля и карточка', () => {
    const libraryHtml = render(
      createElement(FoodLibrary, {
        patient: PATIENT,
        online: true,
        foods: [FOOD],
      }),
    )
    expectTabPanelsLinked(libraryHtml)
    expectFormControlsLabeled(libraryHtml)
    expectButtonsHaveType(libraryHtml)
    expectIconOnlyButtonsHaveLabels(libraryHtml)

    const catalogHtml = render(
      createElement(CatalogSearch, { online: true }),
    )
    expectFormControlsLabeled(catalogHtml)
    expectButtonsHaveType(catalogHtml)
    expectDecorativeIconsHidden(catalogHtml)

    const cardHtml = render(
      createElement(CatalogProductCard, {
        food: { ...FOOD, source: 'open_pet_food_facts', license: 'ODbL-1.0' },
        onUseInPlan: vi.fn(),
        onScanLabel: vi.fn(),
      }),
    )
    expect(cardHtml).toContain('<article')
    expect(cardHtml).toContain('<a ')
    expectButtonsHaveType(cardHtml)
    expectIconOnlyButtonsHaveLabels(cardHtml)

    const barcodeHtml = render(
      createElement(BarcodeScanner, { online: true }),
    )
    expectFormControlsLabeled(barcodeHtml)
    expectButtonsHaveType(barcodeHtml)
    expectDecorativeIconsHidden(barcodeHtml)
  })

  it('админ-ревью: таблица в overflow-обёртке, модалка с dialog/aria-modal, touch-цели', () => {
    const queueHtml = render(
      createElement(ReviewQueueView, {
        reviews: [REVIEW],
        counts: { plans: 1, recipes: 0 },
        total: 1,
        kind: 'all',
        loading: false,
        error: null,
      }),
    )
    expect(queueHtml).toMatch(/overflow-x-auto[^>]*>\s*<table/)
    expect(queueHtml).toContain('<caption')
    expect(queueHtml).toMatch(/aria-pressed="true"/)
    expectButtonsHaveType(queueHtml)
    for (const button of buttons(queueHtml)) {
      expect(hasClass(button.tag, 'min-h-11')).toBe(true)
    }

    const modalHtml = render(
      createElement(ReviewContextModal, {
        review: REVIEW,
        context: REVIEW_CONTEXT,
        loading: false,
        error: null,
        onClose: vi.fn(),
      }),
    )
    expect(modalHtml).toContain('role="dialog"')
    expect(modalHtml).toContain('aria-modal="true"')
    expect(modalHtml).toContain('aria-labelledby="review-context-title"')
    expect(modalHtml).toContain('id="review-context-title"')
    for (const button of buttons(modalHtml)) {
      expect(hasClass(button.tag, 'min-h-11')).toBe(true)
      if (attr(button.tag, 'aria-label') !== null) {
        expect(hasClass(button.tag, 'min-w-11')).toBe(true)
      }
    }

    expect((adminSource.match(/role="dialog"/g) ?? []).length).toBeGreaterThanOrEqual(2)
    expect((adminSource.match(/aria-modal="true"/g) ?? []).length).toBeGreaterThanOrEqual(2)
    expect(adminSource).toContain('aria-labelledby="review-decision-title"')
    expect(adminSource).toContain("event.key === 'Escape'")
  })

  it('Overview: секции с aria-label и статус загрузки', () => {
    const html = render(
      createElement(Overview, {
        patient: PATIENT,
        profile: PROFILE,
        plan: PLAN,
        foods: [FOOD],
        loading: false,
        error: null,
        online: true,
        onRetry: vi.fn(),
        onEditProfile: vi.fn(),
        onCreatePlan: vi.fn(),
        onPlanUpdated: vi.fn(),
        reviews: [],
        activeRecipe: null,
      }),
    )
    expect(html).toContain('<section')
    expect(html).toContain('aria-label=')
    expectButtonsHaveType(html)
    expectIconOnlyButtonsHaveLabels(html)
    expectDecorativeIconsHidden(html)
  })

  it('a11y-ключи в RU/EN совпадают', () => {
    const keys = (value: unknown): string[] => {
      if (typeof value !== 'object' || value === null) {
        return ['']
      }
      return Object.keys(value as Record<string, unknown>).flatMap((key) => {
        const nested = keys((value as Record<string, unknown>)[key])
        return nested.map((item) => (item ? `${key}.${item}` : key))
      })
    }
    expect(keys(ru.a11y).sort()).toEqual(keys(en.a11y).sort())
  })
})
