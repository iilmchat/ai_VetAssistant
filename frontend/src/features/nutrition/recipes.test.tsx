import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import en from '../../locales/en.json'
import ru from '../../locales/ru.json'
import type { Patient } from '../../types'
import type {
  AdequacyFinding,
  Ingredient,
  Recipe,
} from './types'
import { RecipeList } from './RecipeList'
import { RecipeItemRow } from './RecipeItemRow'
import type { RecipeItemDraft } from './RecipeItemRow'
import {
  RecipeAdequacy,
  adequacyTone,
  findingMessage,
} from './RecipeAdequacy'
import { RecipeReviewStatus } from './RecipeReviewStatus'
import {
  RecipeBuilder,
  addRecipeItem,
  canActivateRecipe,
  computeRecipeTotals,
  recipeErrorKey,
} from './RecipeBuilder'
import type { RecipeComputationItem } from './RecipeBuilder'

vi.mock('../../lib/nutrition', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../lib/nutrition')>()
  return {
    ...actual,
    activateRecipe: vi.fn(),
    createRecipe: vi.fn(),
    getRecipe: vi.fn(),
    listIngredients: vi.fn(),
    listRecipes: vi.fn(),
    searchIngredients: vi.fn(),
    submitRecipe: vi.fn(),
    updateRecipe: vi.fn(),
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

const CHICKEN: Ingredient = {
  id: 1,
  name_ru: 'Курица',
  name_en: 'Chicken',
  category: 'meat',
  species: 'both',
  basis: 'per_100g_raw',
  nutrients: {
    water: 75,
    protein: 20,
    fat: 5,
    kcal: 130,
    calcium: 10,
    phosphorus: 200,
    taurine: 0.1,
    arachidonic_acid: 0.05,
  },
  is_supplement: false,
  confidence: 0.9,
  source_ref: 'fdc-1',
}

const RICE: Ingredient = {
  id: 2,
  name_ru: 'Рис',
  name_en: 'Rice',
  category: 'grain',
  species: 'both',
  basis: 'per_100g_cooked',
  nutrients: {
    water: 12,
    protein: 7,
    fat: 0.6,
    kcal: 350,
    calcium: 30,
    phosphorus: 110,
  },
  is_supplement: false,
  confidence: 0.8,
  source_ref: 'fdc-2',
}

const ITEMS: RecipeComputationItem[] = [
  { ingredient_id: 1, grams: 100, state: 'raw' },
  { ingredient_id: 2, grams: 100, state: 'cooked' },
]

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
  items: [
    { id: 1, ingredient_id: 1, grams: 100, state: 'raw', note: null },
    { id: 2, ingredient_id: 2, grams: 100, state: 'cooked', note: null },
  ],
}

const APPROVED_RECIPE: Recipe = {
  ...RECIPE,
  status: 'approved',
  review_comment: 'Добавьте источник кальция.',
  adequacy: {
    findings: [],
    nutrient_data_incomplete: false,
    activation_allowed: true,
    vet_review_required: true,
  },
}

const CRITICAL_ADEQUACY: Recipe['adequacy'] = {
  findings: [
    {
      code: 'taurine_gap',
      severity: 'critical',
      nutrient: 'taurine',
      message_ru: 'Таурин ниже нормы для кошек.',
      action_ru: 'Обсудите с ветеринаром-нутрициологом.',
    },
    {
      code: 'condition_review',
      severity: 'info',
      nutrient: 'conditions',
      message_ru: 'Нужен клинический разбор.',
      action_ru: 'Обсудите с ветеринаром-нутрициологом.',
    },
  ],
  nutrient_data_incomplete: false,
  activation_allowed: false,
  vet_review_required: true,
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

beforeAll(async () => {
  await i18n.changeLanguage('ru')
})

describe('RecipeList', () => {
  it('показывает название, статус, ккал и дату рецепта', () => {
    const html = render(
      createElement(RecipeList, {
        patient: PATIENT,
        online: true,
        recipes: [RECIPE],
      }),
    )

    expect(html).toContain('Курица с рисом')
    expect(html).toContain('Черновик')
    expect(html).toContain('590')
    expect(html).toContain('01.12.2026')
    expect(html).toContain('Новый рецепт')
  })

  it('показывает empty state и CTA создания', () => {
    const html = render(
      createElement(RecipeList, {
        patient: PATIENT,
        online: true,
        recipes: [],
      }),
    )

    expect(html).toContain('Рецептов пока нет')
    expect(html).toContain('Новый рецепт')
  })

  it('показывает skeleton при загрузке и ошибку с повтором', () => {
    const loadingHtml = render(
      createElement(RecipeList, {
        patient: PATIENT,
        online: true,
        recipes: [],
        loading: true,
      }),
    )
    expect(loadingHtml).toContain('animate-pulse')

    const errorHtml = render(
      createElement(RecipeList, {
        patient: PATIENT,
        online: true,
        recipes: [],
        error: 'Сервер недоступен',
        onRetry: vi.fn(),
      }),
    )
    expect(errorHtml).toContain('Сервер недоступен')
    expect(errorHtml).toContain('Повторить')
  })
})

describe('RecipeItemRow и добавление ингредиента', () => {
  it('добавляет ингредиент с граммами и состоянием, без дубликата', () => {
    const added = addRecipeItem([], CHICKEN, 'cooked', '150')
    expect(added).toHaveLength(1)
    expect(added[0]?.ingredient_id).toBe(1)
    expect(added[0]?.grams).toBe('150')
    expect(added[0]?.state).toBe('cooked')
    expect(addRecipeItem(added, CHICKEN)).toHaveLength(1)
  })

  it('рендерит граммы, состояние и aria-label удаления', () => {
    const item: RecipeItemDraft = {
      key: 'row-1',
      ingredient_id: 1,
      name: 'Курица',
      grams: '100',
      state: 'raw',
    }
    const html = render(
      createElement(RecipeItemRow, {
        item,
        onGramsChange: vi.fn(),
        onStateChange: vi.fn(),
        onRemove: vi.fn(),
      }),
    )

    expect(html).toContain('aria-label="Граммы: Курица"')
    expect(html).toContain('aria-label="Состояние: Курица"')
    expect(html).toContain('aria-label="Удалить ингредиент: Курица"')
    expect(html).toContain('Сырое')
    expect(html).toContain('Варёное')
  })

  it('подсвечивает массу ≤ 0 как ошибку', () => {
    const html = render(
      createElement(RecipeItemRow, {
        item: {
          key: 'row-2',
          ingredient_id: 1,
          name: 'Курица',
          grams: '0',
          state: 'raw',
        },
        onGramsChange: vi.fn(),
        onStateChange: vi.fn(),
        onRemove: vi.fn(),
      }),
    )

    expect(html).toContain('aria-invalid="true"')
    expect(html).toContain('Укажите массу больше 0 г.')
  })
})

describe('итоги и adequacy', () => {
  it('считает ккал, DM, белок/жир и Ca:P', () => {
    const totals = computeRecipeTotals(ITEMS, [CHICKEN, RICE], 0)

    expect(totals.kcal).toBeCloseTo(480, 5)
    expect(totals.grams).toBeCloseTo(200, 5)
    expect(totals.dmPercent).toBeCloseTo(56.5, 1)
    expect(totals.proteinPercentDm).toBeCloseTo(23.89, 1)
    expect(totals.fatPercentDm).toBeCloseTo(4.96, 1)
    expect(totals.caP).toBeCloseTo(40 / 310, 4)
    expect(totals.incomplete).toBe(false)
  })

  it('не подменяет отсутствующие данные нулём', () => {
    const partial: Ingredient = {
      ...CHICKEN,
      id: 3,
      nutrients: { kcal: 100, protein: null, fat: 2, water: null },
    }
    const totals = computeRecipeTotals(
      [{ ingredient_id: 3, grams: 100, state: 'raw' }],
      [partial],
    )

    expect(totals.kcal).toBeCloseTo(100, 5)
    expect(totals.proteinPercentDm).toBeNull()
    expect(totals.dmPercent).toBeNull()
    expect(totals.incomplete).toBe(true)
  })

  it('выбирает зелёный, жёлтый и красный тон', () => {
    expect(adequacyTone(RECIPE.adequacy)).toBe('green')
    expect(
      adequacyTone({
        ...RECIPE.adequacy,
        nutrient_data_incomplete: true,
      }),
    ).toBe('yellow')
    expect(adequacyTone(CRITICAL_ADEQUACY)).toBe('red')
    expect(adequacyTone(null)).toBe('unknown')
  })

  it('показывает критические находки и дисклеймер', () => {
    const html = render(
      createElement(RecipeAdequacy, { adequacy: CRITICAL_ADEQUACY }),
    )

    expect(html).toContain('Питательная полнота')
    expect(html).toContain('Критично')
    expect(html).toContain('Таурин ниже нормы для кошек.')
    expect(html).toContain('не заменяет клиническое ревью')
  })

  it('локализует adequacy в EN по кодам и сохраняет fallback', async () => {
    const codes = [
      'protein_gap',
      'fat_gap',
      'ca_p_imbalance',
      'calcium_gap',
      'taurine_gap',
      'arachidonic_gap',
      'mineral_gap',
      'vitamin_gap',
      'omega3_gap',
      'nutrient_data_incomplete',
      'condition_review',
    ] as const
    for (const code of codes) {
      const ruValue = (ru.nutrition.recipes.findings as Record<string, string>)[
        code
      ]
      const enValue = (en.nutrition.recipes.findings as Record<string, string>)[
        code
      ]
      expect(ruValue).toBeTruthy()
      expect(enValue).toBeTruthy()
      expect(enValue).not.toMatch(/[А-Яа-яЁё]/)
    }

    const finding: AdequacyFinding = {
      code: 'taurine_gap',
      severity: 'critical',
      nutrient: 'taurine',
      message_ru: 'Русский текст находки.',
      action_ru: 'Обсудите с врачом.',
    }
    expect(findingMessage(finding, 'ru')).toBe('Русский текст находки.')
    expect(findingMessage(finding, 'en')).toBe('Русский текст находки.')
    expect(
      findingMessage({ ...finding, message_en: 'English finding.' }, 'en'),
    ).toBe('English finding.')
    expect(
      findingMessage({ ...finding, message_en: '   ' }, 'en'),
    ).toBe('Русский текст находки.')

    await i18n.changeLanguage('en')
    try {
      const html = render(
        createElement(RecipeAdequacy, {
          adequacy: {
            ...CRITICAL_ADEQUACY,
            findings: [
              finding,
              {
                ...finding,
                code: 'custom_unknown_code',
                message_ru: 'Запасной русский текст.',
              },
            ],
          },
        }),
      )
      expect(html).toContain('Taurine is below the feline requirement.')
      expect(html).not.toContain('Таурин ниже нормы для кошек.')
      expect(html).toContain('Запасной русский текст.')
    } finally {
      await i18n.changeLanguage('ru')
    }
  })
})

describe('активация и ревью', () => {
  it('запрещает активацию черновика без approved', () => {
    expect(canActivateRecipe(RECIPE, true)).toBe(false)
    expect(canActivateRecipe(APPROVED_RECIPE, true)).toBe(true)
    expect(canActivateRecipe(APPROVED_RECIPE, false)).toBe(false)

    const html = render(
      createElement(RecipeBuilder, {
        patient: PATIENT,
        recipe: RECIPE,
        online: true,
        ingredients: [CHICKEN, RICE],
        onBack: vi.fn(),
      }),
    )

    expect(html).toContain('Активировать')
    expect(html).toContain('Нужно одобрение ветеринара-нутрициолога.')
  })

  it('блокирует редактирование approved и показывает пояснение', () => {
    const html = render(
      createElement(RecipeBuilder, {
        patient: PATIENT,
        recipe: APPROVED_RECIPE,
        online: true,
        ingredients: [CHICKEN, RICE],
        onBack: vi.fn(),
      }),
    )

    expect(html).toContain(
      'Одобренный рецепт нельзя редактировать. Создайте новый рацион для изменений.',
    )
    expect(html).toContain('disabled')
  })

  it('показывает комментарий ревьюера и кнопки исправления', () => {
    const html = render(
      createElement(RecipeReviewStatus, {
        recipe: {
          ...RECIPE,
          status: 'changes_requested',
          review_comment: 'Добавьте кальций.',
        },
        onEdit: vi.fn(),
        onResubmit: vi.fn(),
      }),
    )

    expect(html).toContain('Нужны правки')
    expect(html).toContain('Добавьте кальций.')
    expect(html).toContain('Исправить')
    expect(html).toContain('Отправить повторно')
  })

  it('превращает 409 review_required и nutrient_data_incomplete в понятный текст', () => {
    const reviewKey = recipeErrorKey({
      status: 409,
      detail: 'review_required',
      code: 'review_required',
    })
    const incompleteKey = recipeErrorKey({
      status: 409,
      detail: 'nutrient_data_incomplete',
      code: 'nutrient_data_incomplete',
    })

    expect(reviewKey).toBe('nutrition.recipes.errors.reviewRequired')
    expect(incompleteKey).toBe(
      'nutrition.recipes.errors.nutrientDataIncomplete',
    )
    expect(i18n.t(reviewKey)).toContain('одобрить')
    expect(i18n.t(incompleteKey)).toContain('неполные')
  })
})

describe('переводы конструктора', () => {
  it('наборы ключей nutrition.recipes совпадают в ru и en', () => {
    const ruKeys = translationKeys(ru.nutrition.recipes)
    const enKeys = translationKeys(en.nutrition.recipes)

    expect(ruKeys).toEqual(enKeys)
    expect(ruKeys).toContain('status.approved')
    expect(ruKeys).toContain('builder.activateApprovedHint')
    expect(ruKeys).toContain('errors.reviewRequired')
    expect(ruKeys).toContain('adequacy.disclaimer')
  })

  it('интерполирует счётчик ингредиентов и дату', () => {
    expect(
      i18n.t('nutrition.recipes.builder.itemsCount', { count: 3 }),
    ).toBe('Ингредиентов: 3')
    expect(
      i18n.t('nutrition.recipes.created', { date: '01.12.2026' }),
    ).toContain('01.12.2026')
  })
})
