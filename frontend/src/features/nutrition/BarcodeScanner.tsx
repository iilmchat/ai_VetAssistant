/* oxlint-disable react/only-export-components */
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Camera, ScanLine, Search } from 'lucide-react'
import { isAbortError } from '../../lib/utils'
import { CameraError, isNativeApp, takePhoto } from '../../lib/native'
import { getCatalogProduct } from '../../lib/nutrition'
import type { Food } from './types'
import { CatalogProductCard } from './CatalogProductCard'
import { WarningBanner } from './WarningBanner'

/** Результат поиска по штрихкоду: найден / нет в каталоге / ошибка сети. */
export type CatalogBarcodeLookup =
  | { status: 'found'; food: Food }
  | { status: 'not_found' }
  | { status: 'error'; error: unknown }

interface DetectedBarcode {
  rawValue: string
}

interface BarcodeDetectorLike {
  detect(source: ImageBitmap): Promise<DetectedBarcode[]>
}

type BarcodeDetectorCtor = new (options?: {
  formats?: string[]
}) => BarcodeDetectorLike

/** Форматы, которые чаще всего встречаются на упаковках кормов. */
const BARCODE_FORMATS = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128']

/** Нормализовать ручной ввод: обрезать пробелы и дефисы. */
export function normalizeBarcode(value: string): string {
  return value.replace(/[\s-]+/g, '').trim()
}

function barcodeDetectorCtor(): BarcodeDetectorCtor | null {
  const candidate = (globalThis as { BarcodeDetector?: unknown }).BarcodeDetector
  return typeof candidate === 'function'
    ? (candidate as BarcodeDetectorCtor)
    : null
}

/**
 * Доступно ли сканирование камерой.
 *
 * Нужны одновременно рабочий нативный `takePhoto` (Capacitor) и
 * `BarcodeDetector` браузера/WebView. Иначе остаётся ручной ввод — он работает
 * всегда.
 */
export function canUseCameraScanner(): boolean {
  return (
    isNativeApp() &&
    typeof takePhoto === 'function' &&
    barcodeDetectorCtor() !== null
  )
}

/** Распознать штрихкод на изображении; `null`, если детектор недоступен. */
export async function detectBarcodeFromFile(
  file: File,
): Promise<string | null> {
  const Detector = barcodeDetectorCtor()
  if (Detector === null || typeof createImageBitmap !== 'function') {
    return null
  }

  const bitmap = await createImageBitmap(file)
  try {
    let codes: DetectedBarcode[]
    try {
      codes = await new Detector({ formats: BARCODE_FORMATS }).detect(bitmap)
    } catch {
      // Некоторые WebView не поддерживают явный список форматов.
      codes = await new Detector().detect(bitmap)
    }
    for (const code of codes) {
      const value = normalizeBarcode(code.rawValue ?? '')
      if (value) {
        return value
      }
    }
    return null
  } finally {
    bitmap.close()
  }
}

/**
 * Найти каталожный корм по штрихкоду.
 *
 * `404` — это не сетевая ошибка, а «нет в каталоге»: UI предлагает снять
 * этикетку. Остальные ошибки возвращаются как `error`, чтобы показать текст.
 */
export async function lookupCatalogBarcode(
  barcode: string,
  signal?: AbortSignal,
): Promise<CatalogBarcodeLookup> {
  const value = normalizeBarcode(barcode)
  if (!value) {
    return { status: 'not_found' }
  }
  try {
    const food = await getCatalogProduct(value, signal)
    return { status: 'found', food }
  } catch (error) {
    if (
      typeof error === 'object' &&
      error !== null &&
      'status' in error &&
      (error as { status?: unknown }).status === 404
    ) {
      return { status: 'not_found' }
    }
    if (isAbortError(error)) {
      throw error
    }
    return { status: 'error', error }
  }
}

export interface BarcodeScannerProps {
  online?: boolean
  onUseInPlan?: (food: Food) => void
  onScanLabel?: () => void
}

/**
 * Ручной и камерный поиск корма по штрихкоду (NUTRITION_UX_SPEC §5.2).
 *
 * Камера включается только при поддержке `BarcodeDetector` и нативного
 * `takePhoto`; иначе остаётся ручной ввод. Найденный продукт показывается
 * карточкой каталога, отсутствие — предложением сфотографировать этикетку.
 */
export function BarcodeScanner({
  online = true,
  onUseInPlan,
  onScanLabel,
}: BarcodeScannerProps) {
  const { t } = useTranslation()
  const [barcode, setBarcode] = useState('')
  const [searching, setSearching] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [product, setProduct] = useState<Food | null>(null)
  const [notFound, setNotFound] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const cameraAvailable = canUseCameraScanner()

  async function runLookup(value: string) {
    setSearching(true)
    setError(null)
    setNotFound(false)
    setProduct(null)
    try {
      const outcome = await lookupCatalogBarcode(value)
      if (outcome.status === 'found') {
        setProduct(outcome.food)
      } else if (outcome.status === 'not_found') {
        setNotFound(true)
      } else {
        setError(t('nutrition.catalog.barcode.error'))
      }
    } catch (cause) {
      if (!isAbortError(cause)) {
        setError(t('nutrition.catalog.barcode.error'))
      }
    } finally {
      setSearching(false)
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (searching) {
      return
    }
    const value = normalizeBarcode(barcode)
    if (!value) {
      setError(t('nutrition.catalog.barcode.empty'))
      return
    }
    setBarcode(value)
    await runLookup(value)
  }

  async function handleCameraScan() {
    if (scanning || searching) {
      return
    }
    setScanning(true)
    setError(null)
    setNotFound(false)
    setProduct(null)
    try {
      const file = await takePhoto()
      if (file === null) {
        setError(t('nutrition.catalog.barcode.cameraUnavailable'))
        return
      }
      const value = await detectBarcodeFromFile(file)
      if (value === null) {
        setError(t('nutrition.catalog.barcode.cameraEmpty'))
        return
      }
      setBarcode(value)
      await runLookup(value)
    } catch (cause) {
      if (cause instanceof CameraError && cause.code === 'cancelled') {
        return
      }
      setError(t('nutrition.catalog.barcode.cameraFailed'))
    } finally {
      setScanning(false)
    }
  }

  return (
    <div className="space-y-3.5">
      <header className="flex flex-wrap items-end justify-between gap-2">
        <div className="min-w-0">
          <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
            <ScanLine className="h-4 w-4 text-accent-icon" />
            {t('nutrition.catalog.barcode.title')}
          </h2>
          <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
            {t('nutrition.catalog.barcode.subtitle')}
          </p>
        </div>
      </header>

      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}

      <form onSubmit={handleSubmit} className="grid gap-2 sm:grid-cols-[1fr_auto]">
        <label htmlFor="barcode-input" className="block">
          <span className="sr-only">{t('nutrition.catalog.barcode.label')}</span>
          <input
            id="barcode-input"
            type="text"
            inputMode="numeric"
            autoComplete="off"
            value={barcode}
            placeholder={t('nutrition.catalog.barcode.placeholder')}
            aria-label={t('nutrition.catalog.barcode.label')}
            aria-invalid={error !== null}
            onChange={(event) => setBarcode(event.target.value)}
            className="min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40"
          />
        </label>
        <div className="flex flex-wrap gap-1.5">
          <button
            type="submit"
            disabled={searching || scanning}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Search className="h-4 w-4" />
            {searching
              ? t('nutrition.catalog.barcode.searching')
              : t('nutrition.catalog.barcode.submit')}
          </button>
          {cameraAvailable && (
            <button
              type="button"
              onClick={() => {
                void handleCameraScan()
              }}
              disabled={scanning || searching}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Camera className="h-4 w-4" />
              {scanning
                ? t('nutrition.catalog.barcode.scanning')
                : t('nutrition.catalog.barcode.scanCamera')}
            </button>
          )}
        </div>
      </form>

      {!cameraAvailable && (
        <p className="text-[10.5px] leading-4 text-ink-faint">
          {t('nutrition.catalog.barcode.cameraUnavailable')}
        </p>
      )}

      {error && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.catalog.loadError')}
          text={error}
        />
      )}

      {notFound && (
        <div className="rounded-2xl border border-dashed border-line px-4 py-6 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
            <ScanLine className="h-5 w-5" />
          </div>
          <h3 className="mt-2.5 text-[13.5px] font-semibold text-ink-strong">
            {t('nutrition.catalog.barcode.notFoundTitle')}
          </h3>
          <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.catalog.barcode.notFoundBody')}
          </p>
          {onScanLabel && (
            <button
              type="button"
              onClick={onScanLabel}
              className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <Camera className="h-4 w-4" />
              {t('nutrition.catalog.scanLabel')}
            </button>
          )}
        </div>
      )}

      {product && (
        <CatalogProductCard
          food={product}
          onUseInPlan={onUseInPlan}
          onScanLabel={
            onScanLabel
              ? () => onScanLabel()
              : undefined
          }
        />
      )}
    </div>
  )
}
