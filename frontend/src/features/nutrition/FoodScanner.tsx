/* oxlint-disable react/only-export-components */
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  ImagePlus,
  Loader2,
  RefreshCw,
  Save,
  ScanLine,
  Trash2,
  X,
} from 'lucide-react'
import type { Patient } from '../../types'
import {
  confirmAnalysis,
  deleteFoodAnalysis,
  getAnalysis,
  uploadFoodPhoto,
} from '../../lib/nutrition'
import { isAbortError } from '../../lib/utils'
import {
  CameraError,
  isCameraAvailable,
  pickPhoto,
  takePhoto,
} from '../../lib/native'
import type {
  Food,
  FoodAnalysis,
  FoodAnalysisConfirm,
  FoodAnalysisStatus,
  FoodForm,
  FoodSpecies,
  GuaranteedAnalysis,
  LifeStage,
} from './types'
import {
  FOOD_FORMS,
  FOOD_LIFE_STAGES,
  FOOD_SPECIES,
  parseDraftNumber,
} from './FoodLabelForm'
import { FoodEvaluation } from './FoodEvaluation'
import { formatNutritionNumber } from './PlanCard'
import { WarningBanner } from './WarningBanner'

/** Максимальный размер фото этикетки (8 МБ, Design v2 §9.2). */
export const MAX_FOOD_PHOTO_BYTES = 8 * 1024 * 1024
/** Максимальная длинная сторона после downscale. */
export const MAX_FOOD_PHOTO_SIDE = 2048
/** Качество JPEG после downscale. */
export const FOOD_PHOTO_QUALITY = 0.85
/** Интервал polling статуса анализа. */
export const ANALYSIS_POLL_INTERVAL_MS = 1500
/** Максимальное время ожидания анализа. */
export const ANALYSIS_POLL_TIMEOUT_MS = 60_000
/** Лимит офлайн-очереди на одно фото (data URL, 2 МБ). */
export const MAX_OFFLINE_PHOTO_BYTES = 2 * 1024 * 1024
/** Ключ localStorage с отложенными фото этикеток. */
export const OFFLINE_PHOTO_QUEUE_KEY = 'vetassistant:nutrition:offline-photos'

/** Фото, сохранённое для отправки при восстановлении сети. */
export interface QueuedPhoto {
  id: string
  name: string
  type: string
  dataUrl: string
  createdAt: number
}

/** Результат постановки фото в офлайн-очередь. */
export type QueuePhotoResult =
  | { ok: true; photo: QueuedPhoto }
  | { ok: false; reason: 'too_large' | 'storage' }

function offlineStorage(): Storage | null {
  try {
    if (typeof localStorage === 'undefined') {
      return null
    }
    return localStorage
  } catch {
    return null
  }
}

function isQueuedPhoto(value: unknown): value is QueuedPhoto {
  if (typeof value !== 'object' || value === null) {
    return false
  }
  const candidate = value as Record<string, unknown>
  return (
    typeof candidate.id === 'string' &&
    typeof candidate.name === 'string' &&
    typeof candidate.type === 'string' &&
    typeof candidate.dataUrl === 'string' &&
    typeof candidate.createdAt === 'number'
  )
}

/** Прочитать очередь отложенных фото (битые данные не ломают сканер). */
export function loadOfflinePhotos(): QueuedPhoto[] {
  const storage = offlineStorage()
  if (storage === null) {
    return []
  }
  try {
    const raw = storage.getItem(OFFLINE_PHOTO_QUEUE_KEY)
    if (!raw) {
      return []
    }
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) {
      return []
    }
    return parsed.filter(isQueuedPhoto)
  } catch {
    return []
  }
}

function writeOfflinePhotos(photos: QueuedPhoto[]): boolean {
  const storage = offlineStorage()
  if (storage === null) {
    return false
  }
  try {
    storage.setItem(OFFLINE_PHOTO_QUEUE_KEY, JSON.stringify(photos))
    return true
  } catch {
    return false
  }
}

function blobToDataUrl(blob: Blob): Promise<string> {
  if (typeof FileReader !== 'undefined') {
    return new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => {
        if (typeof reader.result === 'string') {
          resolve(reader.result)
        } else {
          reject(new Error('data_url_failed'))
        }
      }
      reader.onerror = () => reject(reader.error ?? new Error('data_url_failed'))
      reader.readAsDataURL(blob)
    })
  }

  return blob.arrayBuffer().then((buffer) => {
    const bytes = new Uint8Array(buffer)
    let binary = ''
    const chunkSize = 0x8000
    for (let index = 0; index < bytes.length; index += chunkSize) {
      binary += String.fromCharCode(...bytes.subarray(index, index + chunkSize))
    }
    return `data:${blob.type || 'image/jpeg'};base64,${btoa(binary)}`
  })
}

function dataUrlToBlob(dataUrl: string): Blob {
  const comma = dataUrl.indexOf(',')
  if (comma < 0) {
    throw new Error('invalid_data_url')
  }
  const metadata = dataUrl.slice(0, comma)
  const payload = dataUrl.slice(comma + 1)
  const mime = /^data:([^;]+)/.exec(metadata)?.[1] ?? 'image/jpeg'
  const binary = atob(payload)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  return new Blob([bytes], { type: mime })
}

function queueId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

/**
 * Положить фото в офлайн-очередь как data URL.
 *
 * Файлы больше 2 МБ не сохраняем: localStorage не резиновый, а data URL
 * добавляет ~33 % к размеру.
 */
export async function enqueueOfflinePhoto(file: File): Promise<QueuePhotoResult> {
  if (file.size > MAX_OFFLINE_PHOTO_BYTES) {
    return { ok: false, reason: 'too_large' }
  }

  let dataUrl: string
  try {
    dataUrl = await blobToDataUrl(file)
  } catch {
    return { ok: false, reason: 'storage' }
  }

  const photo: QueuedPhoto = {
    id: queueId(),
    name: file.name || 'label.jpg',
    type: file.type || 'image/jpeg',
    dataUrl,
    createdAt: Date.now(),
  }
  const next = [...loadOfflinePhotos(), photo]
  if (!writeOfflinePhotos(next)) {
    return { ok: false, reason: 'storage' }
  }
  return { ok: true, photo }
}

/** Удалить отправленное/лишнее фото из очереди. Возвращает остаток. */
export function removeOfflinePhoto(id: string): QueuedPhoto[] {
  const remaining = loadOfflinePhotos().filter((photo) => photo.id !== id)
  writeOfflinePhotos(remaining)
  return remaining
}

/** Восстановить File из офлайн-очереди для повторной загрузки. */
export function queuedPhotoToFile(photo: QueuedPhoto): File {
  const blob = dataUrlToBlob(photo.dataUrl)
  return new File([blob], photo.name, {
    type: photo.type || blob.type || 'image/jpeg',
    lastModified: photo.createdAt,
  })
}

function isOfflineNow(online: boolean): boolean {
  return (
    !online ||
    (typeof navigator !== 'undefined' && navigator.onLine === false)
  )
}

const GA_FIELDS = [
  'protein',
  'fat',
  'fiber',
  'ash',
  'moisture',
  'calcium',
  'phosphorus',
] as const

/** Поле гарантированного анализа или калорийность. */
export type ScanField = (typeof GA_FIELDS)[number] | 'kcal'

/** Уровень уверенности распознавания. */
export type ConfidenceLevel = 'high' | 'medium' | 'low'

const POLLING_STATUSES: FoodAnalysisStatus[] = ['pending', 'processing']

/** Сырые данные `parsed`, безопасно приведённые к объекту. */
function parsedRecord(analysis: FoodAnalysis | null): Record<string, unknown> {
  const parsed: unknown = analysis?.parsed
  return typeof parsed === 'object' && parsed !== null
    ? (parsed as Record<string, unknown>)
    : {}
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function stringOrEmpty(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function isFoodSpecies(value: unknown): value is FoodSpecies {
  return value === 'dog' || value === 'cat' || value === 'both'
}

function isLifeStage(value: unknown): value is LifeStage {
  return (
    value === 'puppy' ||
    value === 'kitten' ||
    value === 'adult' ||
    value === 'senior' ||
    value === 'all'
  )
}

function isFoodForm(value: unknown): value is FoodForm {
  return (
    value === 'dry' ||
    value === 'wet' ||
    value === 'semi_moist' ||
    value === 'treat' ||
    value === 'complementary'
  )
}

/** Уровень уверенности по порогам: high ≥ 0,85, medium ≥ 0,6, иначе low. */
export function confidenceLevel(value: number | null): ConfidenceLevel | null {
  if (value === null || !Number.isFinite(value)) {
    return null
  }
  if (value >= 0.85) {
    return 'high'
  }
  if (value >= 0.6) {
    return 'medium'
  }
  return 'low'
}

/** Уверенность конкретного поля из `parsed.fields`. */
export function analysisFieldConfidence(
  analysis: FoodAnalysis | null,
  field: ScanField,
): number | null {
  const parsed = parsedRecord(analysis)
  const fields: unknown = parsed.fields
  if (typeof fields !== 'object' || fields === null) {
    return null
  }
  const entry = (fields as Record<string, unknown>)[field]
  if (typeof entry !== 'object' || entry === null) {
    return null
  }
  return numberOrNull((entry as Record<string, unknown>).confidence)
}

/**
 * Нужно ли явно просить проверить значения.
 *
 * `needs_review`, предупреждение `low_confidence` или низкая средняя
 * уверенность — все три случая показывают баннер, а не «тихий» результат.
 */
export function analysisNeedsReview(analysis: FoodAnalysis | null): boolean {
  if (analysis === null) {
    return false
  }
  if (analysis.status === 'needs_review') {
    return true
  }
  if (analysis.warnings.includes('low_confidence')) {
    return true
  }
  return analysis.confidence !== null && analysis.confidence < 0.75
}

/** Черновик проверки этикетки: значения остаются строками до валидации. */
export interface ScanDraft {
  brand: string
  product_name: string
  species: FoodSpecies
  life_stage: LifeStage
  form: FoodForm
  is_complete: 'unknown' | 'yes' | 'no'
  values: Record<ScanField, string>
  ingredients: string
  aafco: string
}

/** Пустой черновик. */
export function emptyScanDraft(): ScanDraft {
  return {
    brand: '',
    product_name: '',
    species: 'both',
    life_stage: 'all',
    form: 'dry',
    is_complete: 'unknown',
    values: {
      protein: '',
      fat: '',
      fiber: '',
      ash: '',
      moisture: '',
      calcium: '',
      phosphorus: '',
      kcal: '',
    },
    ingredients: '',
    aafco: '',
  }
}

/** Перенести распознанные поля в редактируемый черновик. */
export function analysisToScanDraft(analysis: FoodAnalysis | null): ScanDraft {
  const draft = emptyScanDraft()
  if (analysis === null) {
    return draft
  }
  const parsed = parsedRecord(analysis)
  const analysisValues: unknown = parsed.guaranteed_analysis
  const ga: Record<string, unknown> =
    typeof analysisValues === 'object' && analysisValues !== null
      ? (analysisValues as Record<string, unknown>)
      : {}

  draft.brand = stringOrEmpty(parsed.brand)
  draft.product_name = stringOrEmpty(parsed.product_name)
  if (isFoodSpecies(parsed.species)) {
    draft.species = parsed.species
  }
  if (isLifeStage(parsed.life_stage)) {
    draft.life_stage = parsed.life_stage
  }
  if (isFoodForm(parsed.form)) {
    draft.form = parsed.form
  }
  if (parsed.is_complete === true) {
    draft.is_complete = 'yes'
  } else if (parsed.is_complete === false) {
    draft.is_complete = 'no'
  }
  draft.ingredients = stringOrEmpty(parsed.ingredients)

  const kcal = numberOrNull(parsed.kcal_me_per_kg)
  if (kcal !== null) {
    draft.values.kcal = String(kcal)
  }
  for (const field of GA_FIELDS) {
    const value = numberOrNull(ga[field])
    if (value !== null) {
      draft.values[field] = String(value)
    }
  }
  return draft
}

/** Ошибки черновика как ключи переводов. */
export function scanDraftErrors(draft: ScanDraft): string[] {
  const errors: string[] = []
  const push = (key: string) => {
    if (!errors.includes(key)) {
      errors.push(key)
    }
  }

  if (!draft.brand.trim()) {
    push('nutrition.scan.errors.brandRequired')
  }
  if (!draft.product_name.trim()) {
    push('nutrition.scan.errors.productNameRequired')
  }

  for (const field of GA_FIELDS) {
    const raw = draft.values[field]
    const trimmed = raw.trim()
    if (!trimmed) {
      continue
    }
    const value = parseDraftNumber(raw)
    if (value === null) {
      push('nutrition.scan.errors.numberInvalid')
    } else if (value < 0 || value > 100) {
      push('nutrition.scan.errors.gaRange')
    }
  }

  const rawKcal = draft.values.kcal
  if (rawKcal.trim()) {
    const kcal = parseDraftNumber(rawKcal)
    if (kcal === null) {
      push('nutrition.scan.errors.numberInvalid')
    } else if (kcal <= 0 || kcal > 100000) {
      push('nutrition.scan.errors.kcalRange')
    }
  }

  return errors
}

function completenessValue(
  value: ScanDraft['is_complete'],
): boolean | null {
  if (value === 'yes') {
    return true
  }
  if (value === 'no') {
    return false
  }
  return null
}

/** Тело подтверждения; `null`, если черновик невалиден. */
export function scanDraftToConfirm(
  draft: ScanDraft,
  confidence: number | null = null,
): FoodAnalysisConfirm | null {
  if (scanDraftErrors(draft).length > 0) {
    return null
  }
  const guaranteedAnalysis: GuaranteedAnalysis = {}
  for (const field of GA_FIELDS) {
    const value = parseDraftNumber(draft.values[field])
    if (value !== null) {
      guaranteedAnalysis[field] = value
    }
  }
  return {
    brand: draft.brand.trim(),
    product_name: draft.product_name.trim(),
    species: draft.species,
    life_stage: draft.life_stage,
    form: draft.form,
    is_complete: completenessValue(draft.is_complete),
    guaranteed_analysis: guaranteedAnalysis,
    kcal_me_per_kg: parseDraftNumber(draft.values.kcal),
    ingredients: draft.ingredients.trim() || null,
    aafco_statement: draft.aafco.trim() || null,
    confidence,
  }
}

/** Ключ ошибки выбора файла: размер и формат проверяются на клиенте. */
export function photoErrorKey(file: File): string | null {
  if (file.size > MAX_FOOD_PHOTO_BYTES) {
    return 'nutrition.scan.errors.imageTooLarge'
  }
  const type = file.type.toLowerCase()
  const supported =
    type === '' ||
    type === 'image/jpeg' ||
    type === 'image/png' ||
    type === 'image/webp'
  if (!supported) {
    return 'nutrition.scan.errors.unsupportedFormat'
  }
  return null
}

/** Понятный ключ для машинного кода ошибки API. */
export function scanErrorKey(code: string | null | undefined): string {
  switch (code) {
    case 'image_too_large':
      return 'nutrition.scan.errors.imageTooLarge'
    case 'unsupported_format':
      return 'nutrition.scan.errors.unsupportedFormat'
    case 'ocr_unavailable':
      return 'nutrition.scan.errors.ocrUnavailable'
    case 'analysis_failed':
      return 'nutrition.scan.errors.analysisFailed'
    case 'image_unreadable':
      return 'nutrition.scan.errors.imageUnreadable'
    case 'ocr_failed':
    case 'parse_failed':
      return 'nutrition.scan.errors.analysisFailed'
    case 'rate_limited':
      return 'nutrition.scan.errors.rateLimited'
    case 'network_error':
      return 'nutrition.scan.errors.network'
    default:
      return 'nutrition.scan.errors.uploadFailed'
  }
}

function errorCode(error: unknown): string | null {
  if (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof (error as { code?: unknown }).code === 'string'
  ) {
    return (error as { code: string }).code
  }
  return null
}

/** Понятный ключ ошибки удаления анализа. */
export function scanDeleteErrorKey(error: unknown): string {
  const code = errorCode(error)
  if (code === 'not_found') {
    return 'nutrition.scan.deleteErrorNotFound'
  }
  if (code === 'forbidden') {
    return 'nutrition.scan.deleteErrorForbidden'
  }
  if (code === 'network_error') {
    return 'nutrition.scan.errors.network'
  }
  return 'nutrition.scan.deleteError'
}

/**
 * Удалить анализ через API и сбросить локальное состояние сканера.
 *
 * Корм, созданный подтверждением, не удаляется: это отдельная сущность.
 * Сброс вызывается только после успешного ответа сервера.
 */
export async function deleteAnalysisAndReset(
  analysisId: number,
  reset: () => void,
): Promise<void> {
  await deleteFoodAnalysis(analysisId)
  reset()
}

function replaceExtension(name: string): string {
  return `${name.replace(/\.[^.]+$/, '') || 'label'}.jpg`
}

/**
 * Уменьшить изображение до 2048 px по длинной стороне и перекодировать в JPEG.
 *
 * Выполняется только в браузере. При любой ошибке возвращает исходный файл:
 * сервер всё равно проверит размер и формат.
 */
export async function downscalePhoto(file: File): Promise<File> {
  if (typeof document === 'undefined') {
    return file
  }
  try {
    const bitmap = await loadBitmap(file)
    const longSide = Math.max(bitmap.width, bitmap.height)
    if (longSide <= MAX_FOOD_PHOTO_SIDE && file.type === 'image/jpeg') {
      closeBitmap(bitmap)
      return file
    }
    const scale = Math.min(1, MAX_FOOD_PHOTO_SIDE / longSide)
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))

    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (context === null) {
      closeBitmap(bitmap)
      return file
    }
    context.drawImage(bitmap as CanvasImageSource, 0, 0, width, height)
    closeBitmap(bitmap)

    const blob = await new Promise<Blob | null>((resolve) => {
      canvas.toBlob(resolve, 'image/jpeg', FOOD_PHOTO_QUALITY)
    })
    if (blob === null) {
      return file
    }
    return new File([blob], replaceExtension(file.name), {
      type: 'image/jpeg',
      lastModified: Date.now(),
    })
  } catch {
    return file
  }
}

interface BitmapLike {
  width: number
  height: number
  close?: () => void
}

function closeBitmap(bitmap: BitmapLike): void {
  bitmap.close?.()
}

async function loadBitmap(file: File): Promise<BitmapLike> {
  if (typeof createImageBitmap === 'function') {
    return createImageBitmap(file)
  }
  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve()
      image.onerror = () => reject(new Error('image_load_failed'))
      image.src = url
    })
    return image
  } finally {
    URL.revokeObjectURL(url)
  }
}

export interface FoodScannerProps {
  patient: Patient
  online: boolean
  onSaved?: (food: Food) => void
  onAddToPlan?: (food: Food) => void
  /** Предзагруженный анализ (тесты и восстановление после перезагрузки). */
  initialAnalysis?: FoodAnalysis | null
  /** Тестовое состояние загрузки. */
  initialUploading?: boolean
  initialProgress?: number
  /** Тестовое состояние «нет доступа к камере». */
  initialPermissionDenied?: boolean
}

const STATUS_KEY: Record<FoodAnalysisStatus, string> = {
  pending: 'nutrition.scan.status.pending',
  processing: 'nutrition.scan.status.processing',
  needs_review: 'nutrition.scan.status.needsReview',
  done: 'nutrition.scan.status.done',
  failed: 'nutrition.scan.status.failed',
}

/**
 * Сканер этикетки корма (NUTRITION_UX_SPEC §4, Design v2 §9).
 *
 * Загружает фото, показывает прогресс, опрашивает статус анализа и даёт
 * проверить распознанные поля. Корм создаётся только после подтверждения.
 */
export function FoodScanner({
  patient,
  online,
  onSaved,
  onAddToPlan,
  initialAnalysis = null,
  initialUploading = false,
  initialProgress = 0,
  initialPermissionDenied = false,
}: FoodScannerProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [analysis, setAnalysis] = useState<FoodAnalysis | null>(initialAnalysis)
  const [draft, setDraft] = useState<ScanDraft>(() =>
    analysisToScanDraft(initialAnalysis),
  )
  const [draftErrors, setDraftErrors] = useState<string[]>([])
  const [savedFood, setSavedFood] = useState<Food | null>(null)
  const [uploading, setUploading] = useState(initialUploading)
  const [progress, setProgress] = useState(initialProgress)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [pollingTimedOut, setPollingTimedOut] = useState(false)
  const [permissionDenied, setPermissionDenied] = useState(
    initialPermissionDenied,
  )
  const [cameraBusy, setCameraBusy] = useState(false)
  const [offlineNotice, setOfflineNotice] = useState<string | null>(null)
  const [queuedPhotos, setQueuedPhotos] = useState<QueuedPhoto[]>([])
  const abortRef = useRef<AbortController | null>(null)
  const previewRef = useRef<string | null>(null)
  const pollStartRef = useRef<{ id: number; startedAt: number } | null>(null)
  const retryRef = useRef(false)
  const nativeCamera = isCameraAvailable()

  const needsReview = analysisNeedsReview(analysis)
  const resultReady =
    analysis !== null &&
    (analysis.status === 'done' || analysis.status === 'needs_review')
  const analysisId = analysis?.id ?? null
  const analysisStatus = analysis?.status ?? null
  const polling =
    analysisStatus !== null && POLLING_STATUSES.includes(analysisStatus)

  // Синхронизировать черновик, когда polling принёс результат.
  useEffect(() => {
    if (analysis === null) {
      return
    }
    if (analysis.status === 'done' || analysis.status === 'needs_review') {
      // oxlint-disable-next-line react/set-state-in-effect
      setDraft(analysisToScanDraft(analysis))
      // oxlint-disable-next-line react/set-state-in-effect
      setDraftErrors([])
    }
  }, [analysis])

  // Polling статуса: 1,5 с, не дольше 60 с на один анализ.
  useEffect(() => {
    if (analysisId === null || analysisStatus === null) {
      return
    }
    if (!POLLING_STATUSES.includes(analysisStatus)) {
      return
    }
    if (pollStartRef.current?.id !== analysisId) {
      pollStartRef.current = { id: analysisId, startedAt: Date.now() }
    }
    const startedAt = pollStartRef.current.startedAt
    let active = true
    const timer = setInterval(() => {
      if (!active) {
        return
      }
      if (Date.now() - startedAt >= ANALYSIS_POLL_TIMEOUT_MS) {
        setPollingTimedOut(true)
        clearInterval(timer)
        return
      }
      getAnalysis(analysisId)
        .then((next) => {
          if (active) {
            setAnalysis(next)
          }
        })
        .catch((cause: unknown) => {
          if (active && !isAbortError(cause)) {
            setActionError(t(scanErrorKey(errorCode(cause))))
          }
        })
    }, ANALYSIS_POLL_INTERVAL_MS)

    return () => {
      active = false
      clearInterval(timer)
    }
  }, [analysisId, analysisStatus, t])

  // Освободить object URL превью при размонтировании.
  useEffect(
    () => () => {
      if (previewRef.current !== null && typeof URL !== 'undefined') {
        URL.revokeObjectURL(previewRef.current)
      }
    },
    [],
  )

  // Подхватить отложенные фото после перезапуска приложения.
  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect
    setQueuedPhotos(loadOfflinePhotos())
  }, [])

  // При восстановлении сети отправляем первое отложенное фото и очищаем его.
  useEffect(() => {
    if (!online || queuedPhotos.length === 0 || uploading || analysis !== null) {
      return
    }
    if (retryRef.current) {
      return
    }
    const first = queuedPhotos[0]
    if (!first) {
      return
    }

    retryRef.current = true
    const remaining = removeOfflinePhoto(first.id)
    // oxlint-disable-next-line react/set-state-in-effect
    setQueuedPhotos(remaining)
    // oxlint-disable-next-line react/set-state-in-effect
    setOfflineNotice(null)

    let file: File
    try {
      file = queuedPhotoToFile(first)
    } catch {
      setLocalError('nutrition.scan.errors.offlineSaveFailed')
      retryRef.current = false
      return
    }
    void handleFile(file, { fromQueue: true }).finally(() => {
      retryRef.current = false
    })
    // handleFile намеренно не в зависимостях: эффект запускается только
    // при появлении сети/очереди, а не на каждый рендер.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [online, queuedPhotos, uploading, analysis])

  function setPreview(url: string | null) {
    if (previewRef.current !== null && typeof URL !== 'undefined') {
      URL.revokeObjectURL(previewRef.current)
    }
    previewRef.current = url
    setPreviewUrl(url)
  }

  function resetScan() {
    abortRef.current?.abort()
    abortRef.current = null
    setAnalysis(null)
    setSavedFood(null)
    setDraft(emptyScanDraft())
    setDraftErrors([])
    setUploading(false)
    setProgress(0)
    setPreview(null)
    setLocalError(null)
    setActionError(null)
    setNotice(null)
    setConfirmDelete(false)
    setPollingTimedOut(false)
    setPermissionDenied(false)
    setCameraBusy(false)
    setOfflineNotice(null)
  }

  async function handleFile(
    file: File,
    options: { fromQueue?: boolean } = {},
  ) {
    setActionError(null)
    setNotice(null)
    setConfirmDelete(false)
    setPermissionDenied(false)

    if (isOfflineNow(online) && !options.fromQueue) {
      setOfflineNotice(null)
      if (file.size > MAX_OFFLINE_PHOTO_BYTES) {
        setLocalError('nutrition.scan.errors.offlineImageTooLarge')
        return
      }
      const offlineFileError = photoErrorKey(file)
      if (offlineFileError !== null) {
        setLocalError(offlineFileError)
        return
      }
      setLocalError(null)
      const queued = await enqueueOfflinePhoto(file)
      if (queued.ok) {
        setQueuedPhotos(loadOfflinePhotos())
        setOfflineNotice(t('nutrition.scan.offline.saved'))
      } else {
        setLocalError(
          queued.reason === 'too_large'
            ? 'nutrition.scan.errors.offlineImageTooLarge'
            : 'nutrition.scan.errors.offlineSaveFailed',
        )
      }
      return
    }

    const fileError = photoErrorKey(file)
    setLocalError(fileError)
    if (fileError !== null) {
      return
    }

    setSavedFood(null)
    setAnalysis(null)
    setDraft(emptyScanDraft())
    setDraftErrors([])
    setPollingTimedOut(false)

    const prepared = await downscalePhoto(file)
    if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      setPreview(URL.createObjectURL(prepared))
    }

    const controller = new AbortController()
    abortRef.current = controller
    setUploading(true)
    setProgress(0)
    try {
      const result = await uploadFoodPhoto(prepared, {
        signal: controller.signal,
        onProgress: (percent) => setProgress(percent),
      })
      setAnalysis(result)
    } catch (cause) {
      if (!isAbortError(cause)) {
        setActionError(t(scanErrorKey(errorCode(cause))))
      }
    } finally {
      setUploading(false)
      if (abortRef.current === controller) {
        abortRef.current = null
      }
    }
  }

  function handleCancelUpload() {
    abortRef.current?.abort()
    abortRef.current = null
    setUploading(false)
    setProgress(0)
  }

  async function handleNativePhoto(source: 'camera' | 'gallery') {
    if (cameraBusy) {
      return
    }
    setPermissionDenied(false)
    setActionError(null)
    setLocalError(null)
    setCameraBusy(true)
    try {
      const file =
        source === 'camera' ? await takePhoto() : await pickPhoto()
      if (file !== null) {
        await handleFile(file)
      }
    } catch (cause) {
      if (cause instanceof CameraError) {
        if (cause.code === 'permission_denied') {
          setPermissionDenied(true)
          return
        }
        if (cause.code === 'no_camera') {
          setLocalError('nutrition.scan.errors.cameraUnavailable')
          return
        }
      }
      setActionError(t('nutrition.scan.errors.cameraFailed'))
    } finally {
      setCameraBusy(false)
    }
  }

  function updateDraft<K extends keyof ScanDraft>(
    key: K,
    value: ScanDraft[K],
  ) {
    setDraft((previous) => ({ ...previous, [key]: value }))
  }

  function updateValue(field: ScanField, value: string) {
    setDraft((previous) => ({
      ...previous,
      values: { ...previous.values, [field]: value },
    }))
  }

  async function handleDeleteAnalysis() {
    if (analysis === null || deleting || polling) {
      return
    }
    setDeleting(true)
    setActionError(null)
    setNotice(null)
    try {
      await deleteAnalysisAndReset(analysis.id, resetScan)
      setNotice(t('nutrition.scan.deleteNotice'))
    } catch (cause) {
      setConfirmDelete(false)
      setActionError(t(scanDeleteErrorKey(cause)))
    } finally {
      setDeleting(false)
    }
  }

  async function handleConfirm() {
    if (analysis === null || confirming) {
      return
    }
    const validation = scanDraftErrors(draft)
    setDraftErrors(validation)
    setActionError(null)
    if (validation.length > 0) {
      return
    }
    const payload = scanDraftToConfirm(draft, analysis.confidence)
    if (payload === null) {
      return
    }

    setConfirming(true)
    try {
      const food = await confirmAnalysis(analysis.id, payload)
      setSavedFood(food)
      onSaved?.(food)
    } catch (cause) {
      setActionError(t(scanErrorKey(errorCode(cause))))
    } finally {
      setConfirming(false)
    }
  }

  const fieldLabel = 'text-[9.5px] uppercase tracking-wide text-ink-muted'
  const inputClass =
    'mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-2.5 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40'
  const draftErrorsId = 'scan-draft-errors'
  const describedBy = draftErrors.length > 0 ? draftErrorsId : undefined
  const brandError = draftErrors.includes('nutrition.scan.errors.brandRequired')
  const productNameError = draftErrors.includes(
    'nutrition.scan.errors.productNameRequired',
  )
  const numberError =
    draftErrors.includes('nutrition.scan.errors.numberInvalid') ||
    draftErrors.includes('nutrition.scan.errors.gaRange') ||
    draftErrors.includes('nutrition.scan.errors.kcalRange')

  function confidenceBadge(field: ScanField) {
    const level = confidenceLevel(analysisFieldConfidence(analysis, field))
    if (level === null) {
      return null
    }
    const tone =
      level === 'high'
        ? 'border-emerald-500/25 bg-emerald-500/10 text-accent'
        : level === 'medium'
          ? 'border-amber-500/25 bg-amber-500/10 text-warn'
          : 'border-rose-500/25 bg-rose-500/10 text-danger'
    return (
      <span
        className={`rounded-full border px-1.5 py-0.5 text-[9px] font-semibold ${tone}`}
        title={t('nutrition.scan.confidence.label')}
      >
        {t(`nutrition.scan.confidence.${level}`)}
      </span>
    )
  }

  const warningCodes =
    analysis === null
      ? []
      : analysis.warnings.filter((code) => code !== 'low_confidence')

  return (
    <div className="space-y-3.5" aria-live="polite">
      <header className="flex flex-wrap items-end justify-between gap-2">
        <div className="min-w-0">
          <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
            <ScanLine className="h-4 w-4 text-accent-icon" />
            {t('nutrition.scan.title')}
          </h2>
          <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
            {t('nutrition.scan.subtitle')}
          </p>
        </div>
        {analysis !== null && (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="rounded-full border border-line bg-tint px-2 py-0.5 text-[10px] text-ink-muted">
              {t(STATUS_KEY[analysis.status])}
            </span>
            {confirmDelete ? (
              <span className="flex flex-wrap items-center gap-1.5 rounded-xl border border-rose-500/25 bg-rose-500/[0.07] px-2 py-1 text-[10.5px] text-danger">
                <span>{t('nutrition.scan.deleteConfirm')}</span>
                <button
                  type="button"
                  onClick={() => {
                    void handleDeleteAnalysis()
                  }}
                  disabled={deleting || polling || !online}
                  className="inline-flex min-h-11 items-center gap-1 rounded-lg bg-rose-500/15 px-2.5 font-medium text-danger transition-colors hover:bg-rose-500/25 disabled:opacity-50"
                >
                  {deleting && <Loader2 className="h-3 w-3 animate-spin" />}
                  {deleting
                    ? t('nutrition.scan.deleteDeleting')
                    : t('nutrition.scan.deleteYes')}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDelete(false)}
                  disabled={deleting}
                  className="inline-flex min-h-11 items-center rounded-lg border border-line px-2.5 text-ink-soft transition-colors hover:bg-hover disabled:opacity-50"
                >
                  {t('nutrition.scan.deleteNo')}
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                disabled={deleting || polling || !online}
                className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-line px-2.5 text-[10.5px] font-medium text-ink-soft transition-colors hover:bg-rose-500/10 hover:text-danger disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {t('nutrition.scan.delete')}
              </button>
            )}
          </div>
        )}
      </header>

      <p className="flex items-start gap-2 rounded-xl border border-line-soft bg-tint px-3 py-2.5 text-[11px] leading-4 text-ink-muted">
        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn-icon" />
        <span>{t('nutrition.scan.limitations')}</span>
      </p>

      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}
      {localError && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.scan.errors.title')}
          text={t(localError)}
        />
      )}
      {actionError && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.scan.errors.title')}
          text={actionError}
        />
      )}
      {permissionDenied && (
        <WarningBanner
          variant="critical"
          title={t('nutrition.scan.permission.title')}
          text={t('nutrition.scan.permission.text')}
        />
      )}
      {offlineNotice !== null && (
        <WarningBanner
          variant="info"
          title={t('nutrition.scan.offline.savedTitle')}
          text={offlineNotice}
        />
      )}
      {notice && (
        <WarningBanner
          variant="info"
          title={t('nutrition.scan.deleteNoticeTitle')}
          text={notice}
        />
      )}
      {queuedPhotos.length > 0 && (
        <WarningBanner
          variant="info"
          title={t('nutrition.scan.offline.queuedTitle')}
          text={t('nutrition.scan.offline.queued', {
            count: queuedPhotos.length,
          })}
        />
      )}

      {savedFood !== null ? (
        <>
          <section className="rounded-2xl border border-emerald-500/25 bg-emerald-500/[0.07] p-3.5 sm:p-4">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4.5 w-4.5 text-accent" />
              <h3 className="text-[13px] font-semibold text-accent-strong">
                {t('nutrition.scan.savedTitle')}
              </h3>
            </div>
            <p className="mt-1 break-words text-[12.5px] font-medium text-ink">
              {savedFood.brand} · {savedFood.product_name}
            </p>
            <p className="mt-0.5 text-[11px] text-ink-muted">
              {savedFood.kcal_me_per_kg !== null
                ? `${formatNutritionNumber(savedFood.kcal_me_per_kg, language, 0)} ${t('nutrition.food.unitKcalKg')}`
                : t('nutrition.scan.kcalMissing')}
              {' · '}
              {t('nutrition.food.sources.label_photo')}
            </p>
          </section>

          <FoodEvaluation food={savedFood} patient={patient} />

          <div className="flex flex-wrap gap-2">
            {onAddToPlan && (
              <button
                type="button"
                onClick={() => onAddToPlan(savedFood)}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
              >
                {t('nutrition.scan.addToPlan')}
              </button>
            )}
            <button
              type="button"
              onClick={resetScan}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <RefreshCw className="h-4 w-4" />
              {t('nutrition.scan.newScan')}
            </button>
          </div>
        </>
      ) : (
        <>
          {uploading || analysis === null ? (
            <section className="rounded-2xl border border-dashed border-line px-4 py-6 text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
                {uploading ? (
                  <Loader2 className="h-5 w-5 animate-spin" />
                ) : (
                  <Camera className="h-5 w-5" />
                )}
              </div>
              <h3 className="mt-3 text-[13px] font-semibold text-ink-strong">
                {uploading
                  ? t('nutrition.scan.uploading')
                  : t('nutrition.scan.emptyTitle')}
              </h3>
              <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
                {uploading
                  ? t('nutrition.scan.uploadingHint', { percent: progress })
                  : t('nutrition.scan.emptyBody')}
              </p>

              {uploading && (
                <div className="mx-auto mt-3 max-w-sm">
                  <div
                    role="progressbar"
                    aria-label={t('nutrition.scan.uploading')}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={progress}
                    className="h-1.5 w-full overflow-hidden rounded-full bg-tint-3"
                  >
                    <div
                      className="h-full rounded-full bg-emerald-500 transition-all"
                      style={{ width: `${Math.min(100, Math.max(0, progress))}%` }}
                    />
                  </div>
                  <button
                    type="button"
                    onClick={handleCancelUpload}
                    className="mt-2 inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                  >
                    <X className="h-3.5 w-3.5" />
                    {t('nutrition.scan.cancelUpload')}
                  </button>
                </div>
              )}

              {!uploading && (
                <div className="mt-3 flex flex-wrap justify-center gap-2">
                  {nativeCamera ? (
                    <>
                      <button
                        type="button"
                        onClick={() => {
                          void handleNativePhoto('camera')
                        }}
                        disabled={cameraBusy}
                        aria-label={t('nutrition.scan.capture')}
                        className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-wait disabled:opacity-60"
                      >
                        {cameraBusy ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <Camera className="h-4 w-4" />
                        )}
                        {t('nutrition.scan.capture')}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          void handleNativePhoto('gallery')
                        }}
                        disabled={cameraBusy}
                        aria-label={t('nutrition.scan.gallery')}
                        className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:cursor-wait disabled:opacity-60"
                      >
                        <ImagePlus className="h-4 w-4" />
                        {t('nutrition.scan.gallery')}
                      </button>
                    </>
                  ) : (
                    <>
                      <label
                        htmlFor="scan-capture-input"
                        className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-emerald-500"
                      >
                        <Camera className="h-4 w-4" />
                        {t('nutrition.scan.capture')}
                        <input
                          id="scan-capture-input"
                          type="file"
                          accept="image/*"
                          capture="environment"
                          className="sr-only"
                          aria-label={t('nutrition.scan.capture')}
                          onChange={(event) => {
                            const file = event.target.files?.[0]
                            event.target.value = ''
                            if (file) {
                              void handleFile(file)
                            }
                          }}
                        />
                      </label>
                      <label
                        htmlFor="scan-upload-input"
                        className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-emerald-500"
                      >
                        <ImagePlus className="h-4 w-4" />
                        {t('nutrition.scan.upload')}
                        <input
                          id="scan-upload-input"
                          type="file"
                          accept="image/*"
                          className="sr-only"
                          aria-label={t('nutrition.scan.upload')}
                          onChange={(event) => {
                            const file = event.target.files?.[0]
                            event.target.value = ''
                            if (file) {
                              void handleFile(file)
                            }
                          }}
                        />
                      </label>
                    </>
                  )}
                </div>
              )}

              <p className="mt-2 text-[10px] text-ink-faint">
                {t('nutrition.scan.formatsHint')}
              </p>
              {previewUrl !== null && (
                <img
                  src={previewUrl}
                  alt={t('nutrition.scan.previewAlt')}
                  className="mx-auto mt-3 max-h-48 rounded-xl border border-line object-contain"
                />
              )}
            </section>
          ) : polling || analysis.status === 'failed' ? (
            <section className="rounded-2xl border border-line bg-panel/70 px-4 py-6">
              {analysis.status === 'failed' ? (
                <WarningBanner
                  variant="critical"
                  title={t('nutrition.scan.status.failed')}
                  text={t(
                    scanErrorKey(
                      analysis.error === null ? null : analysis.error,
                    ),
                  )}
                  action={{
                    label: t('nutrition.scan.newScan'),
                    onClick: resetScan,
                  }}
                />
              ) : (
                <div className="text-center" aria-hidden="false">
                  {previewUrl !== null && (
                    <img
                      src={previewUrl}
                      alt={t('nutrition.scan.previewAlt')}
                      className="mx-auto mb-3 max-h-40 rounded-xl border border-line object-contain"
                    />
                  )}
                  <Loader2 className="mx-auto h-5 w-5 animate-spin text-accent" />
                  <h3 className="mt-2 text-[13px] font-semibold text-ink-strong">
                    {t(STATUS_KEY[analysis.status])}
                  </h3>
                  <p className="mt-1 text-[11.5px] leading-4 text-ink-muted">
                    {t('nutrition.scan.processingHint')}
                  </p>
                  <div className="mx-auto mt-3 max-w-sm space-y-1.5" aria-hidden="true">
                    {[0, 1, 2].map((index) => (
                      <div
                        key={index}
                        className="h-8 animate-pulse rounded-lg bg-tint-2"
                      />
                    ))}
                  </div>
                  {pollingTimedOut && (
                    <p role="alert" className="mt-3 text-[11px] text-warn">
                      {t('nutrition.scan.timeout')}
                    </p>
                  )}
                  <button
                    type="button"
                    onClick={resetScan}
                    className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                  >
                    <X className="h-3.5 w-3.5" />
                    {t('nutrition.scan.cancelUpload')}
                  </button>
                </div>
              )}
            </section>
          ) : resultReady ? (
            <>
              {needsReview && (
                <WarningBanner
                  variant="warning"
                  title={t('nutrition.scan.checkTitle')}
                  text={t('nutrition.scan.checkText')}
                />
              )}

              {warningCodes.length > 0 && (
                <ul className="flex flex-wrap gap-1.5">
                  {warningCodes.map((code) => (
                    <li
                      key={code}
                      className="rounded-full border border-amber-500/25 bg-amber-500/10 px-2 py-0.5 text-[10px] text-warn"
                    >
                      {t(`nutrition.scan.warnings.${code}`, {
                        defaultValue: code,
                      })}
                    </li>
                  ))}
                </ul>
              )}

              <section className="rounded-2xl border border-line bg-panel/70 p-3.5 sm:p-4">
                <div className="grid gap-2 sm:grid-cols-2">
                  <label htmlFor="scan-brand">
                    <span className={fieldLabel}>
                      {t('nutrition.food.fields.brand')}
                    </span>
                    <input
                      id="scan-brand"
                      type="text"
                      value={draft.brand}
                      maxLength={120}
                      aria-label={t('nutrition.food.fields.brand')}
                      aria-invalid={brandError}
                      aria-describedby={brandError ? describedBy : undefined}
                      onChange={(event) => updateDraft('brand', event.target.value)}
                      className={inputClass}
                    />
                  </label>
                  <label htmlFor="scan-product-name">
                    <span className={fieldLabel}>
                      {t('nutrition.food.fields.productName')}
                    </span>
                    <input
                      id="scan-product-name"
                      type="text"
                      value={draft.product_name}
                      maxLength={200}
                      aria-label={t('nutrition.food.fields.productName')}
                      aria-invalid={productNameError}
                      aria-describedby={
                        productNameError ? describedBy : undefined
                      }
                      onChange={(event) =>
                        updateDraft('product_name', event.target.value)
                      }
                      className={inputClass}
                    />
                  </label>
                  <label htmlFor="scan-species">
                    <span className={fieldLabel}>
                      {t('nutrition.food.fields.species')}
                    </span>
                    <select
                      id="scan-species"
                      value={draft.species}
                      aria-label={t('nutrition.food.fields.species')}
                      onChange={(event) =>
                        updateDraft('species', event.target.value as FoodSpecies)
                      }
                      className={inputClass}
                    >
                      {FOOD_SPECIES.map((value) => (
                        <option key={value} value={value}>
                          {t(`nutrition.food.species.${value}`)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label htmlFor="scan-life-stage">
                    <span className={fieldLabel}>
                      {t('nutrition.food.fields.lifeStage')}
                    </span>
                    <select
                      id="scan-life-stage"
                      value={draft.life_stage}
                      aria-label={t('nutrition.food.fields.lifeStage')}
                      onChange={(event) =>
                        updateDraft('life_stage', event.target.value as LifeStage)
                      }
                      className={inputClass}
                    >
                      {FOOD_LIFE_STAGES.map((value) => (
                        <option key={value} value={value}>
                          {t(`nutrition.food.lifeStages.${value}`)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label htmlFor="scan-form">
                    <span className={fieldLabel}>
                      {t('nutrition.food.fields.form')}
                    </span>
                    <select
                      id="scan-form"
                      value={draft.form}
                      aria-label={t('nutrition.food.fields.form')}
                      onChange={(event) =>
                        updateDraft('form', event.target.value as FoodForm)
                      }
                      className={inputClass}
                    >
                      {FOOD_FORMS.map((value) => (
                        <option key={value} value={value}>
                          {t(`nutrition.food.forms.${value}`)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label htmlFor="scan-completeness">
                    <span className={fieldLabel}>
                      {t('nutrition.food.fields.completeness')}
                    </span>
                    <select
                      id="scan-completeness"
                      value={draft.is_complete}
                      aria-label={t('nutrition.food.fields.completeness')}
                      onChange={(event) =>
                        updateDraft(
                          'is_complete',
                          event.target.value as ScanDraft['is_complete'],
                        )
                      }
                      className={inputClass}
                    >
                      <option value="unknown">{t('nutrition.food.unknown')}</option>
                      <option value="yes">{t('nutrition.food.complete')}</option>
                      <option value="no">{t('nutrition.food.incomplete')}</option>
                    </select>
                  </label>
                </div>

                <h3 className="mt-4 text-[12px] font-semibold text-ink-strong">
                  {t('nutrition.food.ga.title')}
                </h3>
                <div className="mt-1.5 space-y-1.5">
                  {GA_FIELDS.map((field) => (
                    <div
                      key={field}
                      className="flex flex-wrap items-center gap-2 rounded-xl border border-line-soft bg-tint px-2.5 py-1.5"
                    >
                      <label
                        htmlFor={`scan-ga-${field}`}
                        className="min-w-0 flex-1 text-[11.5px] text-ink-soft"
                      >
                        {t(`nutrition.food.ga.${field}`)}
                      </label>
                      {confidenceBadge(field)}
                      <input
                        id={`scan-ga-${field}`}
                        type="number"
                        inputMode="decimal"
                        min={0}
                        max={100}
                        step={0.1}
                        value={draft.values[field]}
                        aria-label={t(`nutrition.food.ga.${field}`)}
                        aria-invalid={numberError}
                        aria-describedby={numberError ? describedBy : undefined}
                        onChange={(event) => updateValue(field, event.target.value)}
                        className="min-h-11 w-24 rounded-lg border border-line bg-panel px-2 text-right text-[12px] text-ink outline-none focus:border-emerald-500/40"
                      />
                      <span className="text-[10px] text-ink-faint">%</span>
                    </div>
                  ))}
                  <div className="flex flex-wrap items-center gap-2 rounded-xl border border-line-soft bg-tint px-2.5 py-1.5">
                    <label
                      htmlFor="scan-kcal"
                      className="min-w-0 flex-1 text-[11.5px] text-ink-soft"
                    >
                      {t('nutrition.food.fields.kcal')}
                    </label>
                    {confidenceBadge('kcal')}
                    <input
                      id="scan-kcal"
                      type="number"
                      inputMode="decimal"
                      min={1}
                      step={1}
                      value={draft.values.kcal}
                      aria-label={t('nutrition.food.fields.kcal')}
                      aria-invalid={numberError}
                      aria-describedby={numberError ? describedBy : undefined}
                      onChange={(event) => updateValue('kcal', event.target.value)}
                      className="min-h-11 w-24 rounded-lg border border-line bg-panel px-2 text-right text-[12px] text-ink outline-none focus:border-emerald-500/40"
                    />
                    <span className="text-[10px] text-ink-faint">
                      {t('nutrition.food.unitKcalKg')}
                    </span>
                  </div>
                </div>

                <label htmlFor="scan-ingredients" className="mt-2 block">
                  <span className={fieldLabel}>
                    {t('nutrition.food.fields.ingredients')}
                  </span>
                  <textarea
                    id="scan-ingredients"
                    value={draft.ingredients}
                    maxLength={4000}
                    rows={3}
                    aria-label={t('nutrition.food.fields.ingredients')}
                    onChange={(event) =>
                      updateDraft('ingredients', event.target.value)
                    }
                    className={`${inputClass} py-2`}
                  />
                </label>
                <label htmlFor="scan-aafco" className="mt-2 block">
                  <span className={fieldLabel}>
                    {t('nutrition.food.fields.aafco')}
                  </span>
                  <textarea
                    id="scan-aafco"
                    value={draft.aafco}
                    maxLength={1000}
                    rows={2}
                    aria-label={t('nutrition.food.fields.aafco')}
                    onChange={(event) => updateDraft('aafco', event.target.value)}
                    className={`${inputClass} py-2`}
                  />
                </label>
              </section>

              {draftErrors.length > 0 && (
                <div id={draftErrorsId}>
                  <WarningBanner
                    variant="warning"
                    title={t('nutrition.scan.errors.title')}
                  >
                    <ul className="list-disc space-y-0.5 pl-4">
                      {draftErrors.map((key) => (
                        <li key={key}>{t(key)}</li>
                      ))}
                    </ul>
                  </WarningBanner>
                </div>
              )}

              <div className="flex flex-wrap justify-between gap-2">
                <button
                  type="button"
                  onClick={resetScan}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                >
                  <RefreshCw className="h-4 w-4" />
                  {t('nutrition.scan.retake')}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    void handleConfirm()
                  }}
                  disabled={confirming || !online}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {confirming ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Save className="h-4 w-4" />
                  )}
                  {t('nutrition.scan.confirm')}
                </button>
              </div>
              <p className="text-[10.5px] leading-4 text-ink-faint">
                {t('nutrition.scan.confirmHint')}
              </p>
            </>
          ) : null}
        </>
      )}
    </div>
  )
}
