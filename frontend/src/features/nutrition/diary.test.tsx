import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import en from '../../locales/en.json'
import ru from '../../locales/ru.json'
import type { Patient } from '../../types'
import type {
  FeedingLog,
  FeedingPlan,
  Food,
  NutritionProfile,
  VetReport as VetReportData,
  WeightLog,
} from './types'
import {
  Diary,
  compareKcalToPlan,
  dailyKcalTotals,
  deleteEntryErrorKey,
  deleteFeedingLogEntry,
  diaryErrorKey,
  feedingFormErrors,
  groupFeedingLogs,
} from './Diary'
import {
  WeightChart,
  deleteWeightEntry,
  weightChartGeometry,
  weightFormErrors,
} from './WeightChart'
import { deleteFeedingLog, deleteWeightLog } from '../../lib/nutrition'
import { VetReport, buildReportFile } from './VetReport'
import { NutritionPage } from './NutritionPage'

vi.mock('../../lib/nutrition', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../lib/nutrition')>()
  return {
    ...actual,
    createFeedingLog: vi.fn(),
    createWeight: vi.fn(),
    deleteFeedingLog: vi.fn(),
    deleteWeightLog: vi.fn(),
    getProfile: vi.fn(),
    getVetReport: vi.fn(),
    listFeedingLogs: vi.fn(),
    listFoods: vi.fn(),
    listPlans: vi.fn(),
    listWeights: vi.fn(),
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

const FOOD: Food = {
  id: 10,
  brand: 'Acana',
  product_name: 'Adult Dog',
  species: 'dog',
  life_stage: 'adult',
  form: 'dry',
  is_complete: true,
  guaranteed_analysis: { protein: 27 },
  kcal_me_per_kg: 3500,
  ingredients: null,
  aafco_statement: null,
  source: 'manual',
  source_id: null,
  source_url: null,
  license: null,
  last_verified_at: null,
  confidence: null,
  created_at: '2026-01-01T10:00:00Z',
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

const PLAN: FeedingPlan = {
  id: 7,
  patient_id: 1,
  version: 2,
  status: 'active',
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
  safety_flags: [],
  explanation: 'Ориентировочная потребность рассчитана по массе.',
  sources: [],
  created_at: '2026-12-01T10:00:00Z',
  valid_until: null,
  items: [
    {
      id: 1,
      food_id: 10,
      role: 'main',
      grams_per_day: 90,
      kcal_per_day: 315,
      meals_per_day: 2,
      schedule: ['08:00', '20:00'],
      notes: null,
    },
  ],
}

const LOGS: FeedingLog[] = [
  {
    id: 1,
    patient_id: 1,
    food_id: 10,
    amount_g: 90,
    kcal: 315,
    eaten_at: '2026-12-09T09:00:00Z',
    note: 'съел всё',
  },
  {
    id: 2,
    patient_id: 1,
    food_id: 10,
    amount_g: 45,
    kcal: 157.5,
    eaten_at: '2026-12-09T19:00:00Z',
    note: null,
  },
  {
    id: 3,
    patient_id: 1,
    food_id: null,
    amount_g: 100,
    kcal: 350,
    eaten_at: '2026-12-08T09:00:00Z',
    note: null,
  },
]

const WEIGHTS: WeightLog[] = [
  {
    id: 1,
    patient_id: 1,
    weight_kg: 23.4,
    bcs: 5,
    measured_at: '2026-11-10T09:00:00Z',
  },
  {
    id: 2,
    patient_id: 1,
    weight_kg: 22.8,
    bcs: 5,
    measured_at: '2026-11-24T09:00:00Z',
  },
  {
    id: 3,
    patient_id: 1,
    weight_kg: 22.2,
    bcs: 4,
    measured_at: '2026-12-08T09:00:00Z',
  },
]

const REPORT: VetReportData = {
  patient_id: 1,
  markdown:
    '# Отчёт о питании: Бобик\n\n> Не является ветеринарным назначением.',
  generated_at: '2026-12-10T12:00:00Z',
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

describe('дневник кормления', () => {
  it('показывает empty state без записей', () => {
    const html = render(
      createElement(Diary, {
        patient: PATIENT,
        online: true,
        plan: null,
        foods: [FOOD],
        logs: [],
      }),
    )

    expect(html).toContain('Записей пока нет')
    expect(html).toContain('Активного плана нет')
    expect(html).toContain('Добавить кормление')
  })

  it('рендерит кормления, граммы, ккал, заметку и цель плана', () => {
    const html = render(
      createElement(Diary, {
        patient: PATIENT,
        online: true,
        plan: PLAN,
        foods: [FOOD],
        logs: LOGS,
      }),
    )

    expect(html).toContain('Acana · Adult Dog')
    expect(html).toContain('съел всё')
    expect(html).toContain('315')
    expect(html).toContain('Покормил по плану')
    expect(html).toContain('Цель по плану: 590–670 ккал/день')
    expect(html).toContain('Acana · Adult Dog · 90 г из активного плана')
    expect(html).toContain('Корм #—')
  })

  it('считает сумму ккал и количество записей по дням', () => {
    const totals = dailyKcalTotals(LOGS)

    expect(totals).toHaveLength(2)
    expect(totals.reduce((sum, day) => sum + day.kcal, 0)).toBeCloseTo(
      822.5,
      5,
    )
    expect(totals.find((day) => day.count === 2)?.kcal).toBeCloseTo(
      472.5,
      5,
    )

    const grouped = groupFeedingLogs(LOGS)
    expect(grouped[0]?.logs).toHaveLength(2)
    expect(grouped[1]?.logs[0]?.id).toBe(3)
  })

  it('сравнивает ккал с целью активного плана', () => {
    expect(compareKcalToPlan(600, PLAN)?.status).toBe('within')
    expect(compareKcalToPlan(600, PLAN)?.delta).toBe(0)

    const below = compareKcalToPlan(500, PLAN)
    expect(below?.status).toBe('below')
    expect(below?.delta).toBe(-90)

    const above = compareKcalToPlan(700, PLAN)
    expect(above?.status).toBe('above')
    expect(above?.delta).toBe(30)

    expect(compareKcalToPlan(600, null)).toBeNull()
  })

  it('показывает ошибку загрузки и повтор', () => {
    const html = render(
      createElement(Diary, {
        patient: PATIENT,
        online: true,
        foods: [FOOD],
        logs: [],
        error: 'Сервер недоступен',
        onRetry: vi.fn(),
      }),
    )

    expect(html).toContain('Сервер недоступен')
    expect(html).toContain('Повторить')

    const loadingHtml = render(
      createElement(Diary, {
        patient: PATIENT,
        online: true,
        foods: [FOOD],
        logs: [],
        loading: true,
      }),
    )
    expect(loadingHtml).toContain('animate-pulse')
  })

  it('показывает кнопку удаления у каждой записи кормления', () => {
    const html = render(
      createElement(Diary, {
        patient: PATIENT,
        online: true,
        plan: PLAN,
        foods: [FOOD],
        logs: LOGS,
      }),
    )

    expect(html.match(/aria-label="Удалить запись кормления"/g)).toHaveLength(3)
  })

  it('удаляет запись через API и возвращает обновлённое состояние', async () => {
    vi.mocked(deleteFeedingLog).mockClear()
    vi.mocked(deleteFeedingLog).mockResolvedValueOnce(undefined)

    const next = await deleteFeedingLogEntry(2, LOGS)

    expect(deleteFeedingLog).toHaveBeenCalledWith(2)
    expect(next.map((log) => log.id)).toEqual([1, 3])
    expect(dailyKcalTotals(next)).toEqual(dailyKcalTotals([LOGS[0]!, LOGS[2]!]))
    expect(dailyKcalTotals(next)[0]?.kcal).toBeCloseTo(315, 5)
  })

  it('объясняет ошибки удаления записи и веса', () => {
    expect(deleteEntryErrorKey({ code: 'not_found' }, 'logError')).toBe(
      'nutrition.delete.notFound',
    )
    expect(deleteEntryErrorKey({ code: 'forbidden' }, 'weightError')).toBe(
      'nutrition.delete.forbidden',
    )
    expect(deleteEntryErrorKey(new Error('boom'), 'logError')).toBe(
      'nutrition.delete.logError',
    )
    expect(i18n.t('nutrition.delete.logError')).toContain('удалить')
  })

  it('валидирует граммы и объясняет food_missing_calories', () => {
    const empty = feedingFormErrors({
      foodId: '',
      grams: '',
      eatenAt: '',
      note: '',
    })
    expect(empty).toContain('nutrition.diary.errors.foodRequired')
    expect(empty).toContain('nutrition.diary.errors.gramsRequired')

    expect(
      feedingFormErrors({
        foodId: '10',
        grams: '90',
        eatenAt: '2026-12-09T09:00',
        note: '',
      }),
    ).toEqual([])
    expect(
      feedingFormErrors({
        foodId: '10',
        grams: '0',
        eatenAt: '',
        note: '',
      }),
    ).toContain('nutrition.diary.errors.gramsRequired')

    const key = diaryErrorKey({ code: 'food_missing_calories' })
    expect(key).toBe('nutrition.diary.errors.foodMissingCalories')
    expect(i18n.t(key ?? '')).toContain('калорийность')
  })
})

describe('вес и BCS', () => {
  it('показывает empty state и подсказку о взвешивании', () => {
    const html = render(
      createElement(WeightChart, {
        patient: PATIENT,
        online: true,
        profile: PROFILE,
        weights: [],
      }),
    )

    expect(html).toContain('Измерений пока нет')
    expect(html).toContain('Взвешивайте раз в 2–4 недели')
  })

  it('строит SVG-график с целевой линией и точками BCS', () => {
    const chart = weightChartGeometry(WEIGHTS, 22)

    expect(chart.points).toHaveLength(3)
    expect(chart.points[0]?.date).toBe('2026-11-10T09:00:00Z')
    expect(chart.points[2]?.date).toBe('2026-12-08T09:00:00Z')
    expect(chart.targetY).not.toBeNull()
    expect(chart.bcsPoints).toHaveLength(3)

    const html = render(
      createElement(WeightChart, {
        patient: PATIENT,
        online: true,
        profile: PROFILE,
        weights: WEIGHTS,
      }),
    )

    expect(html).toContain('<svg')
    expect(html).toContain('polyline')
    expect(html).toContain('stroke-dasharray="4 4"')
    expect(html).toContain('Цель 22 кг')
    expect(html).toContain('BCS 4 из 9')
    expect(html).toContain('Идеальный')
  })

  it('показывает кнопку удаления у каждого измерения и пересчитывает график', async () => {
    const html = render(
      createElement(WeightChart, {
        patient: PATIENT,
        online: true,
        profile: PROFILE,
        weights: WEIGHTS,
      }),
    )
    expect(html.match(/aria-label="Удалить измерение веса"/g)).toHaveLength(3)

    vi.mocked(deleteWeightLog).mockClear()
    vi.mocked(deleteWeightLog).mockResolvedValueOnce(undefined)

    const next = await deleteWeightEntry(2, WEIGHTS)

    expect(deleteWeightLog).toHaveBeenCalledWith(2)
    expect(next.map((item) => item.id)).toEqual([1, 3])
    const chart = weightChartGeometry(next, 22)
    expect(chart.points).toHaveLength(2)
    expect(chart.points.map((point) => point.date)).toEqual([
      '2026-11-10T09:00:00Z',
      '2026-12-08T09:00:00Z',
    ])
  })

  it('валидирует вес и BCS', () => {
    expect(
      weightFormErrors({ weightKg: '', bcs: '', measuredAt: '' }),
    ).toContain('nutrition.weight.errors.weightRequired')
    expect(
      weightFormErrors({ weightKg: '0', bcs: '', measuredAt: '' }),
    ).toContain('nutrition.weight.errors.weightRange')
    expect(
      weightFormErrors({ weightKg: '200', bcs: '', measuredAt: '' }),
    ).toContain('nutrition.weight.errors.weightRange')
    expect(
      weightFormErrors({ weightKg: '24,5', bcs: '10', measuredAt: '' }),
    ).toContain('nutrition.weight.errors.bcsRange')
    expect(
      weightFormErrors({ weightKg: '24,5', bcs: '5', measuredAt: '' }),
    ).toEqual([])
  })
})

describe('отчёт врачу', () => {
  it('собирает Markdown-файл для скачивания', () => {
    const file = buildReportFile(1, '# Отчёт')

    expect(file.filename).toBe('vetassistant-nutrition-report-1.md')
    expect(file.content).toBe('# Отчёт')
    expect(file.mime).toContain('text/markdown')
  })

  it('показывает предпросмотр, дату и дисклеймер', () => {
    const html = render(
      createElement(VetReport, {
        patient: PATIENT,
        online: true,
        report: REPORT,
      }),
    )

    expect(html).toContain('Скачать отчёт')
    expect(html).toContain('<pre')
    expect(html).toContain('# Отчёт о питании: Бобик')
    expect(html).toContain('Сформирован')
    expect(html).toContain('не заменяет приём')
  })

  it('показывает пустое состояние и ошибку', () => {
    const emptyHtml = render(
      createElement(VetReport, {
        patient: PATIENT,
        online: true,
        report: null,
      }),
    )
    expect(emptyHtml).toContain('Отчёт ещё не сформирован')

    const errorHtml = render(
      createElement(VetReport, {
        patient: PATIENT,
        online: true,
        report: null,
        error: 'Нет сети',
      }),
    )
    expect(errorHtml).toContain('Нет сети')
    expect(errorHtml).toContain('Не удалось сформировать отчёт')
  })
})

describe('таб «Дневник»', () => {
  it('доступен в NutritionPage вместе с каталогом', () => {
    const html = render(
      createElement(NutritionPage, {
        patients: [PATIENT],
        activePatientId: 1,
        onSelectPatient: vi.fn(),
        onCreatePatient: vi.fn(),
      }),
    )

    expect(html).toContain('Дневник')
    expect(html).toContain('Каталог')
    expect(html).toContain('aria-disabled="false"')
    expect(html).not.toContain('Скоро')
  })
})

describe('переводы дневника', () => {
  it('наборы ключей diary/weight/report/delete совпадают в ru и en', () => {
    for (const section of ['diary', 'weight', 'report', 'delete'] as const) {
      expect(translationKeys(ru.nutrition[section])).toEqual(
        translationKeys(en.nutrition[section]),
      )
    }

    expect(translationKeys(ru.nutrition.diary)).toContain(
      'errors.foodMissingCalories',
    )
    expect(translationKeys(ru.nutrition.weight)).toContain('chart.target')
    expect(translationKeys(ru.nutrition.report)).toContain('download')
    expect(translationKeys(ru.nutrition.delete)).toContain('logAria')
  })

  it('интерполирует ккал, граммы и дату', () => {
    expect(
      i18n.t('nutrition.diary.dayTotal', { kcal: 472 }),
    ).toContain('472')
    expect(
      i18n.t('nutrition.diary.quick.planHint', {
        food: 'Acana',
        grams: 90,
      }),
    ).toContain('90')
    expect(
      i18n.t('nutrition.report.generatedAt', { date: '10.12.2026' }),
    ).toContain('10.12.2026')
  })
})
