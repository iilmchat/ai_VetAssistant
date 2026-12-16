import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import en from '../../locales/en.json'
import ru from '../../locales/ru.json'
import type { Patient } from '../../types'
import type { Food, FoodAnalysis } from './types'
import {
  ApiError,
  confirmAnalysis,
  deleteFood,
  deleteFoodAnalysis,
  uploadFoodPhoto,
} from '../../lib/nutrition'
import {
  isCameraAvailable,
  pickPhoto,
  takePhoto,
} from '../../lib/native'
import {
  FoodScanner,
  MAX_OFFLINE_PHOTO_BYTES,
  OFFLINE_PHOTO_QUEUE_KEY,
  analysisFieldConfidence,
  analysisNeedsReview,
  analysisToScanDraft,
  confidenceLevel,
  deleteAnalysisAndReset,
  enqueueOfflinePhoto,
  loadOfflinePhotos,
  photoErrorKey,
  queuedPhotoToFile,
  removeOfflinePhoto,
  scanDeleteErrorKey,
  scanDraftErrors,
  scanDraftToConfirm,
} from './FoodScanner'
import { FoodLibrary, isFoodEditable, matchesFoodFilters } from './FoodLibrary'
import {
  buildFoodLabelPayload,
  emptyFoodLabelDraft,
  foodLabelErrors,
  FoodLabelForm,
} from './FoodLabelForm'
import { FoodEvaluation, foodDryMatter, foodEvaluationFlags } from './FoodEvaluation'

vi.mock('../../lib/nutrition', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../lib/nutrition')>()
  return {
    ...actual,
    confirmAnalysis: vi.fn(),
    createFood: vi.fn(),
    deleteFood: vi.fn(),
    deleteFoodAnalysis: vi.fn(),
    getAnalysis: vi.fn(),
    listFoods: vi.fn(),
    updateFood: vi.fn(),
  }
})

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

const OWN_FOOD: Food = {
  id: 10,
  brand: 'Royal Canin',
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
  ingredients: 'Мясо птицы, рис',
  aafco_statement: 'Полнорационный корм',
  source: 'manual',
  source_id: null,
  source_url: null,
  license: null,
  last_verified_at: null,
  confidence: null,
  created_at: '2026-12-01T10:00:00Z',
}

const CURATED_FOOD: Food = {
  ...OWN_FOOD,
  id: 11,
  brand: 'Acana',
  product_name: 'Heritage Adult',
  source: 'curated',
  is_complete: null,
  kcal_me_per_kg: null,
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
    guaranteed_analysis: {
      protein: 27,
      fat: 15,
      fiber: 3,
      ash: 7,
      moisture: 10,
      calcium: 1.2,
      phosphorus: 1,
    },
    kcal_me_per_kg: 3900,
    ingredients: 'Мясо птицы, рис',
    is_complete: true,
    confidence: 0.9,
    fields: {
      protein: { value: 27, confidence: 0.92, raw: '27 %' },
      fat: { value: 15, confidence: 0.72, raw: '15 %' },
      fiber: { value: 3, confidence: 0.5, raw: '3 %' },
    },
  },
  confidence: 0.9,
  warnings: [],
  ocr_text: 'Royal Canin …',
  error: null,
  created_at: '2026-12-01T10:00:00Z',
  processed_at: '2026-12-01T10:00:05Z',
}

const NEEDS_REVIEW: FoodAnalysis = {
  ...ANALYSIS,
  status: 'needs_review',
  confidence: 0.5,
  warnings: ['low_confidence', 'missing_calories'],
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

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  vi.mocked(isCameraAvailable).mockReturnValue(false)
})

describe('upload-хелпер', () => {
  it('отправляет FormData с полем file и без JSON Content-Type', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(ANALYSIS), {
        status: 202,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const file = new File([new Uint8Array([1, 2, 3])], 'label.jpg', {
      type: 'image/jpeg',
    })

    const result = await uploadFoodPhoto(file)

    expect(result.id).toBe(42)
    expect(result.status).toBe('done')
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/v1/nutrition/foods/analyze-photo')
    expect(init.method).toBe('POST')
    expect(init.body).toBeInstanceOf(FormData)
    const body = init.body as FormData
    const uploaded = body.get('file')
    expect(uploaded).toBeInstanceOf(File)
    expect((uploaded as File).name).toBe('label.jpg')
    expect((uploaded as File).type).toBe('image/jpeg')
    expect((uploaded as File).size).toBe(file.size)
    const headers = init.headers as Headers
    expect(headers.get('Content-Type')).toBeNull()
    expect(headers.get('Accept')).toBe('application/json')
  })

  it('превращает ошибку 413 в ApiError с кодом image_too_large', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'image_too_large' }), {
          status: 413,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )
    const file = new File(['x'], 'label.png', { type: 'image/png' })

    const error = await uploadFoodPhoto(file).catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      name: 'ApiError',
      status: 413,
      code: 'image_too_large',
    })
  })

  it('проверяет размер и формат файла до загрузки', () => {
    const big = new File([new Uint8Array(1)], 'big.jpg', {
      type: 'image/jpeg',
    })
    Object.defineProperty(big, 'size', { value: 9 * 1024 * 1024 })
    expect(photoErrorKey(big)).toBe('nutrition.scan.errors.imageTooLarge')

    const pdf = new File(['x'], 'label.pdf', { type: 'application/pdf' })
    expect(photoErrorKey(pdf)).toBe(
      'nutrition.scan.errors.unsupportedFormat',
    )
    const ok = new File(['x'], 'label.jpg', { type: 'image/jpeg' })
    expect(photoErrorKey(ok)).toBeNull()
  })
})

function memoryStorage(): Storage {
  const values = new Map<string, string>()
  return {
    get length() {
      return values.size
    },
    clear() {
      values.clear()
    },
    getItem(key: string) {
      return values.get(key) ?? null
    },
    key(index: number) {
      return [...values.keys()][index] ?? null
    },
    removeItem(key: string) {
      values.delete(key)
    },
    setItem(key: string, value: string) {
      values.set(key, value)
    },
  }
}

describe('офлайн-очередь фото', () => {
  it('сохраняет data URL, имя и timestamp и восстанавливает File', async () => {
    vi.stubGlobal('localStorage', memoryStorage())
    const file = new File([new Uint8Array([1, 2, 3])], 'label.jpg', {
      type: 'image/jpeg',
    })

    const result = await enqueueOfflinePhoto(file)

    expect(result.ok).toBe(true)
    const queue = loadOfflinePhotos()
    expect(queue).toHaveLength(1)
    expect(queue[0]).toMatchObject({
      name: 'label.jpg',
      type: 'image/jpeg',
    })
    expect(queue[0].dataUrl.startsWith('data:image/jpeg;base64,')).toBe(true)
    expect(typeof queue[0].createdAt).toBe('number')
    expect(localStorage.getItem(OFFLINE_PHOTO_QUEUE_KEY)).toContain(
      'label.jpg',
    )

    const restored = queuedPhotoToFile(queue[0])
    expect(restored.name).toBe('label.jpg')
    expect(restored.type).toBe('image/jpeg')
    expect(restored.size).toBe(3)

    expect(removeOfflinePhoto(queue[0].id)).toEqual([])
    expect(loadOfflinePhotos()).toEqual([])
  })

  it('не сохраняет фото больше 2 МБ', async () => {
    vi.stubGlobal('localStorage', memoryStorage())
    const big = new File([new Uint8Array(1)], 'big.jpg', {
      type: 'image/jpeg',
    })
    Object.defineProperty(big, 'size', {
      value: MAX_OFFLINE_PHOTO_BYTES + 1,
    })

    await expect(enqueueOfflinePhoto(big)).resolves.toEqual({
      ok: false,
      reason: 'too_large',
    })
    expect(loadOfflinePhotos()).toEqual([])
  })

  it('без localStorage не падает и сообщает об ошибке хранилища', async () => {
    vi.stubGlobal('localStorage', undefined)
    const file = new File(['x'], 'label.jpg', { type: 'image/jpeg' })

    await expect(enqueueOfflinePhoto(file)).resolves.toEqual({
      ok: false,
      reason: 'storage',
    })
    expect(loadOfflinePhotos()).toEqual([])
  })
})

describe('FoodScanner', () => {
  it('показывает empty state, поле файла и ограничение про миску', () => {
    const html = render(
      createElement(FoodScanner, { patient: PATIENT, online: true }),
    )

    expect(html).toContain('Фото этикетки')
    expect(html).toContain('Снять фото')
    expect(html).toContain('Загрузить из галереи')
    expect(html).toContain('accept="image/*"')
    expect(html).toContain('capture="environment"')
    expect(html).toContain('Анализируем этикетку, а не корм в миске')
    expect(isCameraAvailable()).toBe(false)
  })

  it('в native показывает кнопки «Снять фото» и «Галерея» без file input', () => {
    vi.mocked(isCameraAvailable).mockReturnValue(true)

    const html = render(
      createElement(FoodScanner, { patient: PATIENT, online: true }),
    )

    expect(html).toContain('Снять фото')
    expect(html).toContain('Галерея')
    expect(html).toContain('<button')
    expect(html).not.toContain('type="file"')
    expect(vi.mocked(takePhoto)).not.toHaveBeenCalled()
    expect(vi.mocked(pickPhoto)).not.toHaveBeenCalled()
  })

  it('в offline native-кнопки остаются доступны для очереди', () => {
    vi.mocked(isCameraAvailable).mockReturnValue(true)

    const html = render(
      createElement(FoodScanner, { patient: PATIENT, online: false }),
    )

    expect(html).toContain('Нет сети')
    expect(html).toContain('Снять фото')
    expect(html).toContain('Галерея')
  })

  it('при отказе в доступе показывает инструкцию открыть настройки', () => {
    const html = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialPermissionDenied: true,
      }),
    )

    expect(html).toContain('Нет доступа к камере')
    expect(html).toContain('Настройки')
    expect(html).toContain('Разрешения')
  })

  it('показывает загрузку или обработку со skeleton', () => {
    const html = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialAnalysis: { ...ANALYSIS, status: 'processing' },
      }),
    )

    expect(html).toContain('Распознаём этикетку…')
    expect(html).toContain('animate-pulse')
  })

  it('при needs_review показывает баннер «Проверьте значения»', () => {
    const html = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialAnalysis: NEEDS_REVIEW,
      }),
    )

    expect(html).toContain('Проверьте значения')
    expect(html).toContain('Распознано неуверенно')
    expect(analysisNeedsReview(NEEDS_REVIEW)).toBe(true)
  })

  it('рендерит поля GA, kcal и confidence-бейджи', () => {
    const html = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialAnalysis: ANALYSIS,
      }),
    )

    expect(html).toContain('Белок')
    expect(html).toContain('Жир')
    expect(html).toContain('Кальций')
    expect(html).toContain('Фосфор')
    expect(html).toContain('ккал/кг')
    expect(html).toContain('27')
    expect(html).toContain('высокая')
    expect(html).toContain('средняя')
    expect(html).toContain('низкая')
    expect(html).toContain('Подтвердить и сохранить')
    expect(html).toContain('Корм создаётся только после подтверждения')
  })

  it('пороги confidence: high ≥ 0,85, medium ≥ 0,6, low ниже', () => {
    expect(confidenceLevel(0.85)).toBe('high')
    expect(confidenceLevel(0.849)).toBe('medium')
    expect(confidenceLevel(0.6)).toBe('medium')
    expect(confidenceLevel(0.59)).toBe('low')
    expect(confidenceLevel(null)).toBeNull()
    expect(analysisFieldConfidence(ANALYSIS, 'protein')).toBe(0.92)
    expect(analysisFieldConfidence(ANALYSIS, 'ash')).toBeNull()
  })

  it('подтверждение создаёт Food из отредактированных полей', async () => {
    const draft = analysisToScanDraft(ANALYSIS)
    draft.values.protein = '28,5'
    draft.brand = '  Royal Canin  '

    expect(scanDraftErrors(draft)).toEqual([])
    const payload = scanDraftToConfirm(draft, ANALYSIS.confidence)
    expect(payload).not.toBeNull()
    expect(payload?.brand).toBe('Royal Canin')
    expect(payload?.guaranteed_analysis?.protein).toBe(28.5)
    expect(payload?.kcal_me_per_kg).toBe(3900)
    expect(payload?.is_complete).toBe(true)
    expect(payload?.confidence).toBe(0.9)

    const created: Food = {
      ...OWN_FOOD,
      id: 99,
      source: 'label_photo',
      source_id: null,
      confidence: 0.9,
    }
    vi.mocked(confirmAnalysis).mockResolvedValue(created)

    const food = await confirmAnalysis(ANALYSIS.id, payload!)
    expect(food.id).toBe(99)
    expect(food.source).toBe('label_photo')
    expect(vi.mocked(confirmAnalysis)).toHaveBeenCalledWith(
      ANALYSIS.id,
      payload,
    )
  })

  it('не подтверждает без бренда и названия', () => {
    const draft = analysisToScanDraft(null)
    expect(scanDraftErrors(draft)).toEqual([
      'nutrition.scan.errors.brandRequired',
      'nutrition.scan.errors.productNameRequired',
    ])
    expect(scanDraftToConfirm(draft)).toBeNull()
  })

  it('показывает удаление анализа, но блокирует его во время обработки', () => {
    const readyHtml = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialAnalysis: ANALYSIS,
      }),
    )
    expect(readyHtml).toContain('Удалить анализ')

    const processingHtml = render(
      createElement(FoodScanner, {
        patient: PATIENT,
        online: true,
        initialAnalysis: { ...ANALYSIS, status: 'processing' },
      }),
    )
    expect(processingHtml).toContain('Удалить анализ')
    expect(processingHtml).toMatch(
      /<button[^>]*disabled[^>]*>.*?Удалить анализ<\/button>/s,
    )
  })

  it('удаляет анализ через API, сбрасывает состояние и не трогает корм', async () => {
    vi.mocked(deleteFoodAnalysis).mockClear()
    vi.mocked(deleteFood).mockClear()
    vi.mocked(deleteFoodAnalysis).mockResolvedValueOnce(undefined)
    const reset = vi.fn()

    await deleteAnalysisAndReset(ANALYSIS.id, reset)

    expect(deleteFoodAnalysis).toHaveBeenCalledWith(ANALYSIS.id)
    expect(reset).toHaveBeenCalledTimes(1)
    expect(deleteFood).not.toHaveBeenCalled()
  })

  it('показывает понятную ошибку удаления анализа', async () => {
    const reset = vi.fn()
    const error = new ApiError(404, 'not_found', 'not_found')
    vi.mocked(deleteFoodAnalysis).mockRejectedValueOnce(error)

    await expect(
      deleteAnalysisAndReset(ANALYSIS.id, reset),
    ).rejects.toBe(error)

    expect(reset).not.toHaveBeenCalled()
    const key = scanDeleteErrorKey(error)
    expect(key).toBe('nutrition.scan.deleteErrorNotFound')
    expect(i18n.t(key)).toContain('удалён')
    expect(scanDeleteErrorKey(new Error('network'))).toBe(
      'nutrition.scan.deleteError',
    )
  })
})

describe('FoodLibrary', () => {
  it('показывает empty state с CTA ручного ввода и сканера', () => {
    const html = render(
      createElement(FoodLibrary, {
        patient: PATIENT,
        online: true,
        foods: [],
      }),
    )

    expect(html).toContain('Кормов пока нет')
    expect(html).toContain('Добавить вручную')
    expect(html).toContain('Сканер')
  })

  it('рендерит карточку с GA, kcal, бейджами источника и полнорационности', () => {
    const html = render(
      createElement(FoodLibrary, {
        patient: PATIENT,
        online: true,
        foods: [OWN_FOOD, CURATED_FOOD],
      }),
    )

    expect(html).toContain('Royal Canin · Adult Dog')
    expect(html).toContain('Acana · Heritage Adult')
    expect(html).toContain('Вручную')
    expect(html).toContain('Курируемый')
    expect(html).toContain('Полнорационный')
    expect(html).toMatch(/4[\s\u00a0]?000/)
    expect(html).toContain('ккал/кг')
    expect(html).toContain('27')
  })

  it('фильтрует по бренду, виду и стадии жизни', () => {
    expect(matchesFoodFilters(OWN_FOOD, 'royal', 'dog', 'adult')).toBe(true)
    expect(matchesFoodFilters(OWN_FOOD, 'royal', 'cat', 'adult')).toBe(false)
    expect(matchesFoodFilters(OWN_FOOD, 'royal', 'dog', 'senior')).toBe(false)
    expect(matchesFoodFilters(OWN_FOOD, 'acana', '', '')).toBe(false)

    const html = render(
      createElement(FoodLibrary, {
        patient: PATIENT,
        online: true,
        foods: [OWN_FOOD, CURATED_FOOD],
      }),
    )
    expect(html).toContain('aria-label="Вид"')
    expect(html).toContain('aria-label="Стадия жизни"')
    expect(html).toContain('Все виды')
    expect(html).toContain('Все стадии')
  })

  it('курируемый корм read-only, свой — с edit/delete', () => {
    const html = render(
      createElement(FoodLibrary, {
        patient: PATIENT,
        online: true,
        foods: [OWN_FOOD, CURATED_FOOD],
      }),
    )

    expect(isFoodEditable(OWN_FOOD)).toBe(true)
    expect(isFoodEditable(CURATED_FOOD)).toBe(false)
    expect(html).toContain('aria-label="Редактировать: Adult Dog"')
    expect(html).toContain('aria-label="Удалить: Adult Dog"')
    expect(html).not.toContain('aria-label="Редактировать: Heritage Adult"')
    expect(html).not.toContain('aria-label="Удалить: Heritage Adult"')
    expect(html).toContain('Только чтение')
  })
})

describe('FoodLabelForm', () => {
  it('валидирует обязательные поля и диапазоны', () => {
    const draft = emptyFoodLabelDraft()
    const errors = foodLabelErrors(draft)
    expect(errors).toContain('nutrition.food.form.errors.brandRequired')
    expect(errors).toContain('nutrition.food.form.errors.productNameRequired')
    expect(buildFoodLabelPayload(draft)).toBeNull()

    const invalid = {
      ...draft,
      brand: 'Brand',
      product_name: 'Food',
      protein: '150',
      kcal: '-10',
    }
    expect(foodLabelErrors(invalid)).toContain(
      'nutrition.food.form.errors.gaRange',
    )
    expect(foodLabelErrors(invalid)).toContain(
      'nutrition.food.form.errors.kcalRange',
    )
  })

  it('собирает payload с числами и полнорационностью', () => {
    const draft = {
      ...emptyFoodLabelDraft(OWN_FOOD),
      is_complete: 'yes' as const,
    }
    expect(foodLabelErrors(draft)).toEqual([])
    const payload = buildFoodLabelPayload(draft)
    expect(payload?.brand).toBe('Royal Canin')
    expect(payload?.guaranteed_analysis?.protein).toBe(27)
    expect(payload?.guaranteed_analysis?.moisture).toBe(10)
    expect(payload?.kcal_me_per_kg).toBe(4000)
    expect(payload?.is_complete).toBe(true)
    expect(payload?.source).toBe('manual')
  })

  it('рендерит редактируемую форму со всеми полями', () => {
    const html = render(
      createElement(FoodLabelForm, {
        online: true,
        onCancel: vi.fn(),
        initial: {
          brand: 'Brand',
          product_name: 'Product',
        },
      }),
    )

    expect(html).toContain('Новый корм')
    expect(html).toContain('Гарантированный анализ')
    expect(html).toContain('aria-label="Бренд"')
    expect(html).toContain('aria-label="Название"')
    expect(html).toContain('aria-label="Калорийность, ккал/кг"')
    expect(html).toContain('Сохранить корм')
  })
})

describe('FoodEvaluation', () => {
  it('считает сухое вещество и Ca:P, не подменяя пустые данные', () => {
    const metrics = foodDryMatter(OWN_FOOD)
    expect(metrics.dmPercent).toBeCloseTo(90, 5)
    expect(metrics.proteinDm).toBeCloseTo(30, 5)
    expect(metrics.caP).toBeCloseTo(1.2, 5)

    const empty = foodDryMatter({
      ...OWN_FOOD,
      guaranteed_analysis: {},
    })
    expect(empty.dmPercent).toBeNull()
    expect(empty.caP).toBeNull()
  })

  it('ставит флаги по виду, стадии и полнорационности', () => {
    expect(foodEvaluationFlags(OWN_FOOD, PATIENT)).toEqual([])

    const catFood = { ...OWN_FOOD, species: 'cat' as const }
    expect(foodEvaluationFlags(catFood, PATIENT)).toContain('species_mismatch')

    const treat = {
      ...OWN_FOOD,
      form: 'treat' as const,
      is_complete: false,
      kcal_me_per_kg: null,
      guaranteed_analysis: {},
    }
    const flags = foodEvaluationFlags(treat, PATIENT)
    expect(flags).toContain('not_complete_food')
    expect(flags).toContain('missing_calories')

    const html = render(
      createElement(FoodEvaluation, { food: OWN_FOOD, patient: PATIENT }),
    )
    expect(html).toContain('Подходит')
    expect(html).toContain('Сухое вещество')
    expect(html).toContain('не является ветеринарным назначением')
  })
})

describe('переводы сканера и кормов', () => {
  it('наборы ключей nutrition.scan и nutrition.food совпадают в ru и en', () => {
    expect(translationKeys(ru.nutrition.scan)).toEqual(
      translationKeys(en.nutrition.scan),
    )
    expect(translationKeys(ru.nutrition.food)).toEqual(
      translationKeys(en.nutrition.food),
    )
    expect(translationKeys(ru.nutrition.scan)).toContain('confidence.high')
    expect(translationKeys(ru.nutrition.scan)).toContain('errors.imageTooLarge')
    expect(translationKeys(ru.nutrition.scan)).toContain('deleteNotice')
    expect(translationKeys(ru.nutrition.food)).toContain('sources.label_photo')
    expect(translationKeys(ru.nutrition.food)).toContain(
      'evaluation.disclaimer',
    )
  })
})
