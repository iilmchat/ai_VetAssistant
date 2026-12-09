/* oxlint-disable react/only-export-components */
import { AlertTriangle, CheckCircle2, Info, ShieldAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type {
  AdequacyFinding,
  AdequacySeverity,
  RecipeAdequacy,
} from './types'

export type AdequacyTone = 'green' | 'yellow' | 'red' | 'unknown'

export interface RecipeAdequacyProps {
  adequacy: RecipeAdequacy | null
}

/** Цвет панели: критичный дефицит → красный, неполные данные → жёлтый. */
export function adequacyTone(adequacy: RecipeAdequacy | null): AdequacyTone {
  if (!adequacy) {
    return 'unknown'
  }
  const findings = adequacy.findings ?? []
  if (findings.some((finding) => finding.severity === 'critical')) {
    return 'red'
  }
  if (
    adequacy.nutrient_data_incomplete ||
    findings.some((finding) => finding.severity === 'warning')
  ) {
    return 'yellow'
  }
  return 'green'
}

/** Текст находки на языке интерфейса; английский может отсутствовать. */
export function findingMessage(
  finding: AdequacyFinding,
  language: string,
): string {
  if (language.startsWith('en')) {
    return finding.message_en?.trim() || finding.message_ru
  }
  return finding.message_ru
}

const TONE_STYLES: Record<
  AdequacyTone,
  { box: string; title: string; icon: typeof Info }
> = {
  green: {
    box: 'border-emerald-500/25 bg-emerald-500/[0.07]',
    title: 'text-accent',
    icon: CheckCircle2,
  },
  yellow: {
    box: 'border-amber-500/25 bg-amber-500/[0.07]',
    title: 'text-warn',
    icon: AlertTriangle,
  },
  red: {
    box: 'border-rose-500/25 bg-rose-500/[0.07]',
    title: 'text-danger',
    icon: ShieldAlert,
  },
  unknown: {
    box: 'border-line bg-tint',
    title: 'text-ink-muted',
    icon: Info,
  },
}

const SEVERITY_STYLES: Record<AdequacySeverity, string> = {
  critical: 'border-rose-500/25 bg-rose-500/[0.07] text-danger',
  warning: 'border-amber-500/25 bg-amber-500/[0.07] text-warn',
  info: 'border-line-soft bg-panel text-ink-muted',
}

/**
 * Adequacy-панель рецепта (NUTRITION_UX_SPEC §6.4, Design v2 §4.8).
 *
 * Дисклеймер несворачиваемый: панель не является назначением и не заменяет
 * клиническое ревью.
 */
export function RecipeAdequacy({ adequacy }: RecipeAdequacyProps) {
  const { t, i18n } = useTranslation()
  const tone = adequacyTone(adequacy)
  const style = TONE_STYLES[tone]
  const Icon = style.icon

  const summaryKey =
    tone === 'green'
      ? 'nutrition.recipes.adequacy.green'
      : tone === 'yellow'
        ? 'nutrition.recipes.adequacy.yellow'
        : tone === 'red'
          ? 'nutrition.recipes.adequacy.red'
          : 'nutrition.recipes.adequacy.unknown'

  return (
    <section
      aria-label={t('nutrition.recipes.adequacy.title')}
      className={`rounded-2xl border px-3.5 py-3 ${style.box}`}
    >
      <header className="flex items-start gap-2.5">
        <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${style.title}`} />
        <div className="min-w-0 flex-1">
          <h3 className={`text-[12.5px] font-semibold ${style.title}`}>
            {t('nutrition.recipes.adequacy.title')}
          </h3>
          <p className="mt-0.5 text-[11.5px] leading-4 text-ink-soft">
            {t(summaryKey)}
          </p>
        </div>
      </header>

      {adequacy?.nutrient_data_incomplete && (
        <p className="mt-2 rounded-lg border border-amber-500/25 bg-amber-500/[0.07] px-2.5 py-2 text-[11px] leading-4 text-warn">
          {t('nutrition.recipes.adequacy.nutrientDataIncomplete')}
        </p>
      )}

      {adequacy && (adequacy.findings ?? []).length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {(adequacy.findings ?? []).map((finding, index) => (
            <li
              key={`${finding.code}-${finding.nutrient}-${index}`}
              className={`rounded-lg border px-2.5 py-2 ${SEVERITY_STYLES[finding.severity]}`}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[9.5px] font-semibold uppercase tracking-wide">
                  {t(
                    `nutrition.recipes.adequacy.severity.${finding.severity}`,
                  )}
                </span>
                <span className="text-[10px] opacity-80">
                  {t(
                    `nutrition.recipes.nutrients.${finding.nutrient}`,
                    { defaultValue: finding.nutrient },
                  )}
                </span>
              </div>
              <p className="mt-0.5 text-[11.5px] leading-4 text-ink-soft">
                {i18n.language.startsWith('en')
                  ? t(`nutrition.recipes.findings.${finding.code}`, {
                      defaultValue: findingMessage(finding, i18n.language),
                    })
                  : findingMessage(finding, i18n.language)}
              </p>
              <p className="mt-0.5 text-[10.5px] leading-4 text-ink-muted">
                {t('nutrition.recipes.adequacy.discuss')}
              </p>
            </li>
          ))}
        </ul>
      )}

      <p className="mt-2 border-t border-line-soft pt-2 text-[10.5px] leading-4 text-ink-muted">
        {t('nutrition.recipes.adequacy.disclaimer')}
      </p>
    </section>
  )
}
