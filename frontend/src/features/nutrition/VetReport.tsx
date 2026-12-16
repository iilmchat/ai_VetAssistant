/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Download,
  FileText,
  Loader2,
  RefreshCw,
  Stethoscope,
} from 'lucide-react'
import type { Patient } from '../../types'
import { getVetReport } from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import type { VetReport as VetReportData } from './types'
import { WarningBanner } from './WarningBanner'
import {
  dateRangeQuery,
  defaultDayRange,
} from './Diary'

export interface VetReportProps {
  patient: Patient
  online: boolean
  /** Готовый отчёт (например, в тестах); иначе компонент загружает сам. */
  report?: VetReportData | null
  loading?: boolean
  error?: string | null
  onRetry?: () => void
}

/** Скачиваемый Markdown-файл отчёта. */
export interface ReportFile {
  filename: string
  content: string
  mime: string
}

/** Имя и содержимое Markdown-файла отчёта. */
export function buildReportFile(
  patientId: number,
  markdown: string,
): ReportFile {
  return {
    filename: `vetassistant-nutrition-report-${patientId}.md`,
    content: markdown,
    mime: 'text/markdown;charset=utf-8',
  }
}

/** Скачать Markdown через Blob; вне браузера — no-op. */
export function downloadReportFile(file: ReportFile): boolean {
  if (
    typeof document === 'undefined' ||
    typeof URL === 'undefined' ||
    typeof URL.createObjectURL !== 'function'
  ) {
    return false
  }
  const blob = new Blob([file.content], { type: file.mime })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = file.filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
  return true
}

/** Дата и время генерации отчёта в локали интерфейса. */
export function formatReportDateTime(value: string, language: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return '—'
  }
  return date.toLocaleString(
    language.startsWith('en') ? 'en-US' : 'ru-RU',
    {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    },
  )
}

function ReportSkeleton() {
  return (
    <div
      className="animate-pulse rounded-2xl border border-line bg-panel/60 p-4"
      aria-hidden="true"
    >
      <div className="h-3 w-40 rounded bg-tint-3" />
      <div className="mt-3 space-y-2">
        {[0, 1, 2, 3].map((index) => (
          <div key={index} className="h-2.5 rounded bg-tint-2" />
        ))}
      </div>
    </div>
  )
}

/**
 * Отчёт ветеринарному врачу (NUTRITION_UX_SPEC §6.3, Design v2 §11.4).
 *
 * Период (7/30/90 дней или ручные даты), Markdown-предпросмотр, скачивание
 * `.md` через Blob и обязательный дисклеймер. Ошибки и пустое состояние явные.
 */
export function VetReport({
  patient,
  online,
  report,
  loading,
  error,
  onRetry,
}: VetReportProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [days, setDays] = useState<7 | 30 | 90>(30)
  const [range, setRange] = useState(() => defaultDayRange(30))
  const [loadedReport, setLoadedReport] = useState<VetReportData | null>(null)
  const [internalLoading, setInternalLoading] = useState(
    report === undefined,
  )
  const [internalError, setInternalError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    if (report !== undefined) {
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalError(null)
    getVetReport(patient.id, {
      ...dateRangeQuery(range.from, range.to),
      signal: controller.signal,
    })
      .then((value) => setLoadedReport(value))
      .catch((cause: unknown) => {
        if (!isAbortError(cause)) {
          setInternalError(errorMessage(cause))
        }
      })
      .finally(() => setInternalLoading(false))
    return () => controller.abort()
  }, [patient.id, range.from, range.to, report, reloadKey])

  const current = report !== undefined ? report : loadedReport
  const isLoading = loading ?? (report === undefined ? internalLoading : false)
  const errorText = error !== undefined ? error : internalError
  const hasReport =
    current !== null && current.markdown.trim().length > 0

  function applyDays(nextDays: 7 | 30 | 90) {
    setDays(nextDays)
    setRange(defaultDayRange(nextDays))
  }

  function handleGenerate() {
    if (onRetry) {
      onRetry()
      return
    }
    setReloadKey((key) => key + 1)
  }

  function handleDownload() {
    if (!current) {
      return
    }
    downloadReportFile(buildReportFile(patient.id, current.markdown))
  }

  const fieldClass =
    'min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40'
  const labelClass = 'text-[10px] uppercase tracking-wide text-ink-muted'

  return (
    <div className="space-y-3.5" aria-busy={isLoading}>
      <header>
        <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
          <Stethoscope className="h-4 w-4 text-accent-icon" />
          {t('nutrition.report.title')}
        </h2>
        <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
          {t('nutrition.report.subtitle')}
        </p>
      </header>

      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}

      {errorText && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.report.loadError')}
          text={errorText}
          action={{ label: t('nutrition.retry'), onClick: handleGenerate }}
        />
      )}

      <section className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4">
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex gap-1">
            {([7, 30, 90] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={days === value}
                onClick={() => applyDays(value)}
                className={`inline-flex min-h-11 items-center rounded-xl border px-3 text-[11.5px] font-medium transition-colors ${
                  days === value
                    ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                    : 'border-line bg-tint text-ink-soft hover:bg-hover'
                }`}
              >
                {t(`nutrition.report.period.days${value}`)}
              </button>
            ))}
          </div>
          <label
            htmlFor="report-period-from"
            className="flex min-w-0 flex-1 flex-col gap-1"
          >
            <span className={labelClass}>
              {t('nutrition.report.period.from')}
            </span>
            <input
              id="report-period-from"
              type="date"
              value={range.from}
              onChange={(event) =>
                setRange((previous) => ({
                  ...previous,
                  from: event.target.value,
                }))
              }
              className={fieldClass}
            />
          </label>
          <label
            htmlFor="report-period-to"
            className="flex min-w-0 flex-1 flex-col gap-1"
          >
            <span className={labelClass}>
              {t('nutrition.report.period.to')}
            </span>
            <input
              id="report-period-to"
              type="date"
              value={range.to}
              onChange={(event) =>
                setRange((previous) => ({
                  ...previous,
                  to: event.target.value,
                }))
              }
              className={fieldClass}
            />
          </label>
        </div>

        <button
          type="button"
          onClick={handleGenerate}
          disabled={isLoading || !online}
          className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:opacity-50"
        >
          {isLoading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <FileText className="h-3.5 w-3.5" />
          )}
          {isLoading
            ? t('nutrition.report.generating')
            : t('nutrition.report.generate')}
        </button>
      </section>

      {isLoading && !hasReport ? (
        <ReportSkeleton />
      ) : !hasReport || !current ? (
        <div className="rounded-2xl border border-dashed border-line px-4 py-8 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
            <FileText className="h-5 w-5" />
          </div>
          <h3 className="mt-2 text-[13px] font-semibold text-ink">
            {t('nutrition.report.emptyTitle')}
          </h3>
          <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.report.emptyBody')}
          </p>
        </div>
      ) : (
        <section className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4">
          <header className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <h3 className="text-[12.5px] font-semibold text-ink-strong">
                {t('nutrition.report.preview')}
              </h3>
              <p className="mt-0.5 text-[10.5px] text-ink-muted">
                {t('nutrition.report.generatedAt', {
                  date: formatReportDateTime(current.generated_at, language),
                })}
              </p>
            </div>
            <button
              type="button"
              onClick={handleDownload}
              disabled={!online}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              {t('nutrition.report.download')}
            </button>
          </header>

          <pre className="mt-3 max-h-[420px] overflow-auto whitespace-pre-wrap break-words rounded-xl bg-tint px-3 py-2.5 text-[10.5px] leading-4 text-ink">
            {current.markdown}
          </pre>
        </section>
      )}

      <p className="rounded-xl border border-line-soft bg-tint px-3 py-2.5 text-[11px] leading-4 text-ink-muted">
        {t('nutrition.report.disclaimer')}
      </p>

      <div className="flex justify-center">
        <button
          type="button"
          onClick={handleGenerate}
          disabled={isLoading}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`}
          />
          {t('nutrition.retry')}
        </button>
      </div>
    </div>
  )
}
