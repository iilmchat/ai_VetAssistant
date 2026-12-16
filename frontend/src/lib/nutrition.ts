/**
 * API-клиент модуля питания (T-207).
 *
 * Переиспользует базовый URL и JWT из `lib/api.ts`: токен хранится в одном
 * месте на всё приложение, дублировать авторизацию нельзя. Ошибки приводятся
 * к единому `ApiError` со `status`, `detail` и, когда сервер вернул код,
 * `code` (например, `review_required` или `missing_calories`).
 */

import type {
  CatalogList,
  CatalogSearchParams,
  EnergyPreview,
  EnergyPreviewRequest,
  FeedingPlan,
  Food,
  FoodAnalysis,
  FoodAnalysisConfirm,
  FoodAnalysisList,
  FeedingLog,
  FeedingLogCreate,
  FeedingLogList,
  FoodCreate,
  FoodList,
  FoodPatch,
  FoodSpecies,
  IngredientList,
  LifeStage,
  NutritionError,
  NutritionProfile,
  NutritionProfilePatch,
  NutritionProfileUpsert,
  NutritionReview,
  PlanCreate,
  PlanList,
  Recipe,
  RecipeCreate,
  RecipeList,
  RecipePatch,
  ReviewContext,
  ReviewDecision,
  ReviewList,
  VetReport,
  WeightLog,
  WeightLogCreate,
  WeightLogList,
} from '../features/nutrition/types'
import i18n from '../i18n'
import { API_BASE_URL, apiUrl, getAuthToken } from './api'
import { isAbortError, isRecord } from './utils'

/** Ошибка API питания: HTTP-статус, текст и необязательный машинный код. */
export class ApiError extends Error implements NutritionError {
  readonly status: number
  readonly detail: string
  readonly code?: string

  constructor(status: number, detail: string, code?: string, message?: string) {
    super(message ?? detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    if (code !== undefined) {
      this.code = code
    }
  }
}

export interface NutritionFetchOptions extends RequestInit {
  /** Переопределение базового URL (по умолчанию — `API_BASE_URL`). */
  baseUrl?: string
}

/** Параметры запроса списка кормов. */
export interface ListFoodsParams {
  query?: string
  species?: FoodSpecies
  life_stage?: LifeStage
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры запроса списка планов питомца. */
export interface ListPlansParams {
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры очереди клинического ревью. */
export interface ReviewQueueParams {
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры поиска ингредиентов домашнего рациона. */
export interface ListIngredientsParams {
  query?: string
  species?: FoodSpecies
  category?: string
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры списка рецептов питомца. */
export interface ListRecipesParams {
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры истории анализов этикеток. */
export interface ListAnalysesParams {
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры дневника кормления: период, страница, отмена. */
export interface ListFeedingLogsParams {
  from?: string
  to?: string
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры динамики веса: период, страница, отмена. */
export interface ListWeightsParams {
  from?: string
  to?: string
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Параметры Markdown-отчёта врачу. */
export interface VetReportParams {
  from?: string
  to?: string
  signal?: AbortSignal
}

/** Необязательные опции multipart-запроса (прогресс, отмена, base URL). */
export interface NutritionUploadOptions {
  signal?: AbortSignal
  /** Вызывается с 0 в начале и 100 после ответа сервера. */
  onProgress?: (percent: number) => void
  baseUrl?: string
}

type QueryValue = string | number | boolean | null | undefined

const CODE_PATTERN = /^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/

const STATUS_CODES: Record<number, string> = {
  400: 'bad_request',
  401: 'unauthorized',
  403: 'forbidden',
  404: 'not_found',
  409: 'conflict',
  422: 'validation_error',
  429: 'rate_limited',
  500: 'server_error',
  503: 'service_unavailable',
}

function translate(key: string, options?: Record<string, unknown>): string {
  const value = options ? i18n.t(key, options) : i18n.t(key)
  return typeof value === 'string' ? value : key
}

/** Перевод по ключу или `null`, если ключа нет в словаре. */
function translated(key: string): string | null {
  const value = translate(key)
  return value === key ? null : value
}

function camelCase(code: string): string {
  return code.replace(/_([a-z0-9])/g, (_, char: string) => char.toUpperCase())
}

function codeMessage(code: string): string | null {
  return (
    translated(`nutrition.warnings.${code}`) ??
    translated(`nutrition.errors.${camelCase(code)}`) ??
    null
  )
}

function statusDetail(status: number): string {
  const code = STATUS_CODES[status] ?? 'http_error'
  return (
    translated(`nutrition.errors.${camelCase(code)}`) ??
    translate('errors.httpStatus', { status })
  )
}

interface ParsedError {
  detail?: string
  code?: string
}

function parseErrorPayload(payload: unknown): ParsedError {
  if (!isRecord(payload)) {
    return {}
  }

  const rawDetail = payload.detail
  if (typeof rawDetail === 'string' && rawDetail.trim()) {
    const detail = rawDetail.trim()
    return CODE_PATTERN.test(detail) ? { detail, code: detail } : { detail }
  }

  if (Array.isArray(rawDetail)) {
    const messages = rawDetail
      .map((item) => {
        if (!isRecord(item)) {
          return null
        }
        const message = item.msg
        return typeof message === 'string' && message.trim()
          ? message.trim()
          : null
      })
      .filter((message): message is string => message !== null)
    return {
      detail: messages.join('; ') || undefined,
      code: 'validation_error',
    }
  }

  const rawCode = payload.code
  if (typeof rawCode === 'string' && rawCode.trim()) {
    const code = rawCode.trim()
    return { detail: code, code }
  }

  return {}
}

function toApiError(status: number, payload: unknown): ApiError {
  const parsed = parseErrorPayload(payload)
  const code = parsed.code ?? STATUS_CODES[status] ?? 'http_error'
  const detail = parsed.detail ?? statusDetail(status)
  const isCodeDetail = parsed.detail !== undefined && parsed.detail === parsed.code
  const message = isCodeDetail ? codeMessage(code) ?? detail : detail
  return new ApiError(status, detail, code, message)
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text()
  if (!text) {
    return null
  }
  try {
    return JSON.parse(text) as unknown
  } catch {
    return text
  }
}

/** Выполнить запрос, превратив сетевую ошибку в `ApiError`. */
async function performFetch(
  path: string,
  init: RequestInit,
  baseUrl: string,
): Promise<Response> {
  try {
    return await fetch(apiUrl(path, baseUrl), init)
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw new ApiError(
      0,
      translated('nutrition.errors.network') ?? translate('errors.network'),
      'network_error',
    )
  }
}

/** Разобрать ответ API: `204` → `undefined`, ошибка → `ApiError`. */
async function readResponse<T>(response: Response): Promise<T> {
  if (response.status === 204) {
    return undefined as T
  }

  const payload = await readBody(response)

  if (!response.ok) {
    throw toApiError(response.status, payload)
  }

  return payload as T
}

function jsonOptions(
  method: string,
  body?: unknown,
  signal?: AbortSignal,
): NutritionFetchOptions {
  const options: NutritionFetchOptions = { method }
  if (body !== undefined) {
    options.body = JSON.stringify(body)
  }
  if (signal !== undefined) {
    options.signal = signal
  }
  return options
}

/**
 * Запрос к API питания с JWT, JSON-заголовками и единой обработкой ошибок.
 *
 * Для `204 No Content` возвращает `undefined`.
 */
export async function nutritionFetch<T>(
  path: string,
  options: NutritionFetchOptions = {},
): Promise<T> {
  const { baseUrl = API_BASE_URL, ...init } = options
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')

  if (init.body !== undefined && init.body !== null && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const token = getAuthToken()
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await performFetch(path, { ...init, headers }, baseUrl)
  return readResponse<T>(response)
}

/**
 * Multipart-запрос к API питания (JWT, без `Content-Type: application/json`).
 *
 * Браузер сам выставляет `multipart/form-data` с boundary, поэтому заголовок
 * типа содержимого здесь не задаётся. Ошибки приводятся к тому же `ApiError`,
 * что и у `nutritionFetch`, а отмена пробрасывается как `AbortError`.
 */
export async function nutritionUpload<T>(
  path: string,
  formData: FormData,
  options: NutritionUploadOptions = {},
): Promise<T> {
  const { baseUrl = API_BASE_URL, signal, onProgress } = options
  const headers = new Headers()
  headers.set('Accept', 'application/json')

  const token = getAuthToken()
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  onProgress?.(0)
  const response = await performFetch(
    path,
    {
      method: 'POST',
      body: formData,
      headers,
      ...(signal !== undefined ? { signal } : {}),
    },
    baseUrl,
  )
  onProgress?.(100)

  return readResponse<T>(response)
}

/**
 * Сериализовать query-параметры.
 *
 * `undefined` и `null` пропускаются, остальные значения кодируются через
 * `encodeURIComponent`. Возвращает строку с ведущим `?` или пустую строку.
 */
export function buildQuery(params: Record<string, QueryValue>): string {
  const parts: string[] = []
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) {
      continue
    }
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
  }
  return parts.length > 0 ? `?${parts.join('&')}` : ''
}

// --- Профиль питания --------------------------------------------------------

export function getProfile(
  patientId: number,
  signal?: AbortSignal,
): Promise<NutritionProfile> {
  return nutritionFetch<NutritionProfile>(
    `/v1/nutrition/profiles/${patientId}`,
    signal !== undefined ? { signal } : {},
  )
}

export function upsertProfile(
  patientId: number,
  payload: NutritionProfileUpsert,
  signal?: AbortSignal,
): Promise<NutritionProfile> {
  return nutritionFetch<NutritionProfile>(
    `/v1/nutrition/profiles/${patientId}`,
    jsonOptions('PUT', payload, signal),
  )
}

export function patchProfile(
  patientId: number,
  patch: NutritionProfilePatch,
  signal?: AbortSignal,
): Promise<NutritionProfile> {
  return nutritionFetch<NutritionProfile>(
    `/v1/nutrition/profiles/${patientId}`,
    jsonOptions('PATCH', patch, signal),
  )
}

export function previewEnergy(
  payload: EnergyPreviewRequest,
  signal?: AbortSignal,
): Promise<EnergyPreview> {
  return nutritionFetch<EnergyPreview>(
    '/v1/nutrition/energy/preview',
    jsonOptions('POST', payload, signal),
  )
}

// --- Корма ------------------------------------------------------------------

export function listFoods(params: ListFoodsParams = {}): Promise<FoodList> {
  const { signal, ...query } = params
  return nutritionFetch<FoodList>(`/v1/nutrition/foods${buildQuery(query)}`, {
    ...(signal !== undefined ? { signal } : {}),
  })
}

export function getFood(id: number, signal?: AbortSignal): Promise<Food> {
  return nutritionFetch<Food>(
    `/v1/nutrition/foods/${id}`,
    signal !== undefined ? { signal } : {},
  )
}

export function createFood(
  payload: FoodCreate,
  signal?: AbortSignal,
): Promise<Food> {
  return nutritionFetch<Food>(
    '/v1/nutrition/foods',
    jsonOptions('POST', payload, signal),
  )
}

export function updateFood(
  id: number,
  patch: FoodPatch,
  signal?: AbortSignal,
): Promise<Food> {
  return nutritionFetch<Food>(
    `/v1/nutrition/foods/${id}`,
    jsonOptions('PATCH', patch, signal),
  )
}

export function deleteFood(id: number, signal?: AbortSignal): Promise<void> {
  return nutritionFetch<void>(
    `/v1/nutrition/foods/${id}`,
    jsonOptions('DELETE', undefined, signal),
  )
}

// --- Открытый каталог кормов (T-221) ---------------------------------------

/**
 * Поиск по каталогу Open Pet Food Facts.
 *
 * Параметры `query`, `species`, `life_stage`, `limit`, `offset` уходят как
 * query-строка; `signal` управляет отменой запроса. Личные корма в выдачу не
 * попадают — это гарантирует сервер.
 */
export function searchCatalog(
  params: CatalogSearchParams = {},
): Promise<CatalogList> {
  const { signal, ...query } = params
  return nutritionFetch<CatalogList>(
    `/v1/nutrition/catalog/search${buildQuery(query)}`,
    { ...(signal !== undefined ? { signal } : {}) },
  )
}

/**
 * Карточка каталога по штрихкоду.
 *
 * Неизвестный штрихкод приводит к `ApiError` со `status: 404` и кодом
 * `not_found`: UI предлагает сфотографировать этикетку.
 */
export function getCatalogProduct(
  barcode: string,
  signal?: AbortSignal,
): Promise<Food> {
  return nutritionFetch<Food>(
    `/v1/nutrition/catalog/${encodeURIComponent(barcode.trim())}`,
    { ...(signal !== undefined ? { signal } : {}) },
  )
}

// --- Анализ фото этикетки -----------------------------------------------

/**
 * Загрузить фото этикетки (multipart, поле `file`).
 *
 * API отвечает `202 Accepted` с записью анализа в статусе `pending`; результат
 * распознавания забирается через `getAnalysis` (polling).
 */
export function uploadFoodPhoto(
  file: File,
  options: NutritionUploadOptions = {},
): Promise<FoodAnalysis> {
  const formData = new FormData()
  formData.append('file', file, file.name || 'label.jpg')
  return nutritionUpload<FoodAnalysis>(
    '/v1/nutrition/foods/analyze-photo',
    formData,
    options,
  )
}

export function getAnalysis(
  id: number,
  signal?: AbortSignal,
): Promise<FoodAnalysis> {
  return nutritionFetch<FoodAnalysis>(
    `/v1/nutrition/analyses/${id}`,
    signal !== undefined ? { signal } : {},
  )
}

export function listAnalyses(
  params: ListAnalysesParams = {},
): Promise<FoodAnalysisList> {
  const query = buildQuery({
    limit: params.limit,
    offset: params.offset,
  })
  return nutritionFetch<FoodAnalysisList>(
    `/v1/nutrition/analyses${query}`,
    { ...(params.signal !== undefined ? { signal: params.signal } : {}) },
  )
}

/** Подтвердить поля анализа; создаёт корм `label_photo` только здесь. */
export function confirmAnalysis(
  id: number,
  payload: FoodAnalysisConfirm,
  signal?: AbortSignal,
): Promise<Food> {
  return nutritionFetch<Food>(
    `/v1/nutrition/analyses/${id}/confirm`,
    jsonOptions('POST', payload, signal),
  )
}

/** Удалить анализ этикетки и его приватный файл (созданный корм остаётся). */
export function deleteFoodAnalysis(
  analysisId: number,
  signal?: AbortSignal,
): Promise<void> {
  return nutritionFetch<void>(
    `/v1/nutrition/analyses/${analysisId}`,
    jsonOptions('DELETE', undefined, signal),
  )
}

// --- Планы кормления --------------------------------------------------------

export function createPlan(
  payload: PlanCreate,
  signal?: AbortSignal,
): Promise<FeedingPlan> {
  return nutritionFetch<FeedingPlan>(
    '/v1/nutrition/plans',
    jsonOptions('POST', payload, signal),
  )
}

export function listPlans(
  patientId: number,
  params: ListPlansParams = {},
): Promise<PlanList> {
  const query = buildQuery({
    patient_id: patientId,
    limit: params.limit,
    offset: params.offset,
  })
  return nutritionFetch<PlanList>(`/v1/nutrition/plans${query}`, {
    ...(params.signal !== undefined ? { signal: params.signal } : {}),
  })
}

export function getPlan(id: number, signal?: AbortSignal): Promise<FeedingPlan> {
  return nutritionFetch<FeedingPlan>(
    `/v1/nutrition/plans/${id}`,
    signal !== undefined ? { signal } : {},
  )
}

export function activatePlan(
  id: number,
  signal?: AbortSignal,
): Promise<FeedingPlan> {
  return nutritionFetch<FeedingPlan>(
    `/v1/nutrition/plans/${id}/activate`,
    jsonOptions('POST', undefined, signal),
  )
}

// --- Ингредиенты и домашние рационы ----------------------------------------

export function listIngredients(
  params: ListIngredientsParams = {},
): Promise<IngredientList> {
  const { signal, ...query } = params
  return nutritionFetch<IngredientList>(
    `/v1/nutrition/ingredients${buildQuery(query)}`,
    { ...(signal !== undefined ? { signal } : {}) },
  )
}

/** Поиск ингредиентов по русскому/английскому названию или категории. */
export function searchIngredients(
  query: string,
  limit = 20,
  signal?: AbortSignal,
): Promise<IngredientList> {
  return listIngredients({
    query: query.trim(),
    limit,
    ...(signal !== undefined ? { signal } : {}),
  })
}

export function createRecipe(
  payload: RecipeCreate,
  signal?: AbortSignal,
): Promise<Recipe> {
  return nutritionFetch<Recipe>(
    '/v1/nutrition/recipes',
    jsonOptions('POST', payload, signal),
  )
}

export function listRecipes(
  patientId: number,
  params: ListRecipesParams = {},
): Promise<RecipeList> {
  const query = buildQuery({
    patient_id: patientId,
    limit: params.limit,
    offset: params.offset,
  })
  return nutritionFetch<RecipeList>(`/v1/nutrition/recipes${query}`, {
    ...(params.signal !== undefined ? { signal: params.signal } : {}),
  })
}

export function getRecipe(id: number, signal?: AbortSignal): Promise<Recipe> {
  return nutritionFetch<Recipe>(
    `/v1/nutrition/recipes/${id}`,
    signal !== undefined ? { signal } : {},
  )
}

export function updateRecipe(
  id: number,
  patch: RecipePatch,
  signal?: AbortSignal,
): Promise<Recipe> {
  return nutritionFetch<Recipe>(
    `/v1/nutrition/recipes/${id}`,
    jsonOptions('PATCH', patch, signal),
  )
}

export function submitRecipe(
  id: number,
  signal?: AbortSignal,
): Promise<NutritionReview> {
  return nutritionFetch<NutritionReview>(
    `/v1/nutrition/recipes/${id}/submit`,
    jsonOptions('POST', undefined, signal),
  )
}

export function activateRecipe(
  id: number,
  signal?: AbortSignal,
): Promise<Recipe> {
  return nutritionFetch<Recipe>(
    `/v1/nutrition/recipes/${id}/activate`,
    jsonOptions('POST', undefined, signal),
  )
}

export function listRecipeReviews(
  id: number,
  signal?: AbortSignal,
): Promise<ReviewList> {
  return nutritionFetch<ReviewList>(
    `/v1/nutrition/recipes/${id}/reviews`,
    signal !== undefined ? { signal } : {},
  )
}

// --- Клиническое ревью ------------------------------------------------------

export function submitPlanReview(
  planId: number,
  signal?: AbortSignal,
): Promise<NutritionReview> {
  return nutritionFetch<NutritionReview>(
    `/v1/nutrition/plans/${planId}/review`,
    jsonOptions('POST', { plan_id: planId }, signal),
  )
}

export function listPlanReviews(
  planId: number,
  signal?: AbortSignal,
): Promise<ReviewList> {
  return nutritionFetch<ReviewList>(
    `/v1/nutrition/plans/${planId}/reviews`,
    signal !== undefined ? { signal } : {},
  )
}

export function listReviewQueue(
  params: ReviewQueueParams = {},
): Promise<ReviewList> {
  const query = buildQuery({
    limit: params.limit,
    offset: params.offset,
  })
  return nutritionFetch<ReviewList>(`/v1/nutrition/reviews/queue${query}`, {
    ...(params.signal !== undefined ? { signal: params.signal } : {}),
  })
}

export function decideReview(
  reviewId: number,
  decision: ReviewDecision,
  signal?: AbortSignal,
): Promise<NutritionReview> {
  return nutritionFetch<NutritionReview>(
    `/v1/nutrition/reviews/${reviewId}/decide`,
    jsonOptions('POST', decision, signal),
  )
}

/** Полный контекст ревью для ветеринара-нутрициолога (без email владельца). */
export function getReviewContext(
  reviewId: number,
  signal?: AbortSignal,
): Promise<ReviewContext> {
  return nutritionFetch<ReviewContext>(
    `/v1/nutrition/reviews/${reviewId}/context`,
    signal !== undefined ? { signal } : {},
  )
}

// --- Дневник кормления, вес/BCS и отчёт врачу (T-211) ----------------------

/** Добавить запись дневника; калории считает сервер по калорийности корма. */
export function createFeedingLog(
  payload: FeedingLogCreate,
  signal?: AbortSignal,
): Promise<FeedingLog> {
  return nutritionFetch<FeedingLog>(
    '/v1/nutrition/logs',
    jsonOptions('POST', payload, signal),
  )
}

/** Дневник кормления за период (`from`/`to` — ISO-datetime). */
export function listFeedingLogs(
  patientId: number,
  params: ListFeedingLogsParams = {},
): Promise<FeedingLogList> {
  const query = buildQuery({
    patient_id: patientId,
    from: params.from,
    to: params.to,
    limit: params.limit,
    offset: params.offset,
  })
  return nutritionFetch<FeedingLogList>(`/v1/nutrition/logs${query}`, {
    ...(params.signal !== undefined ? { signal: params.signal } : {}),
  })
}

/** Удалить запись дневника кормления (чужая запись — 404). */
export function deleteFeedingLog(
  logId: number,
  signal?: AbortSignal,
): Promise<void> {
  return nutritionFetch<void>(
    `/v1/nutrition/logs/${logId}`,
    jsonOptions('DELETE', undefined, signal),
  )
}

/** Добавить измерение веса и BCS. */
export function createWeight(
  payload: WeightLogCreate,
  signal?: AbortSignal,
): Promise<WeightLog> {
  return nutritionFetch<WeightLog>(
    '/v1/nutrition/weights',
    jsonOptions('POST', payload, signal),
  )
}

/** Динамика веса/BCS питомца за период (`from`/`to` — ISO-datetime). */
export function listWeights(
  patientId: number,
  params: ListWeightsParams = {},
): Promise<WeightLogList> {
  const query = buildQuery({
    patient_id: patientId,
    from: params.from,
    to: params.to,
    limit: params.limit,
    offset: params.offset,
  })
  return nutritionFetch<WeightLogList>(`/v1/nutrition/weights${query}`, {
    ...(params.signal !== undefined ? { signal: params.signal } : {}),
  })
}

/** Удалить измерение веса и BCS (чужое измерение — 404). */
export function deleteWeightLog(
  weightId: number,
  signal?: AbortSignal,
): Promise<void> {
  return nutritionFetch<void>(
    `/v1/nutrition/weights/${weightId}`,
    jsonOptions('DELETE', undefined, signal),
  )
}

/** Markdown-отчёт для ветеринарного врача по питомцу. */
export function getVetReport(
  patientId: number,
  params: VetReportParams = {},
): Promise<VetReport> {
  const query = buildQuery({
    from: params.from,
    to: params.to,
  })
  return nutritionFetch<VetReport>(
    `/v1/nutrition/report/${patientId}${query}`,
    { ...(params.signal !== undefined ? { signal: params.signal } : {}) },
  )
}
