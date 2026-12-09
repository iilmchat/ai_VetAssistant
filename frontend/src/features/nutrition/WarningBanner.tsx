import type { ReactNode } from 'react'
import { AlertTriangle, Info, ShieldAlert } from 'lucide-react'

/** Тон предупреждения: информация, предупреждение или критично. */
export type WarningVariant = 'info' | 'warning' | 'critical'

export interface WarningAction {
  label: string
  onClick: () => void
}

export interface WarningBannerProps {
  variant?: WarningVariant
  title: string
  /** Короткий текст предупреждения. */
  text?: string
  /** Произвольное содержимое вместо `text` (например, список флагов). */
  children?: ReactNode
  action?: WarningAction
  className?: string
}

const VARIANT_STYLES: Record<
  WarningVariant,
  { box: string; icon: typeof Info; title: string }
> = {
  info: {
    box: 'border-sky-500/25 bg-sky-500/[0.07]',
    icon: Info,
    title: 'text-sky-text',
  },
  warning: {
    box: 'border-amber-500/25 bg-amber-500/[0.07]',
    icon: AlertTriangle,
    title: 'text-warn',
  },
  critical: {
    box: 'border-rose-500/25 bg-rose-500/[0.07]',
    icon: ShieldAlert,
    title: 'text-danger',
  },
}

/**
 * Несворачиваемый баннер предупреждения (NUTRITION_UX_SPEC §2.2, §3.1).
 *
 * Дисклеймер и ветфлаги нельзя прятать в аккордеон: баннер всегда виден.
 */
export function WarningBanner({
  variant = 'info',
  title,
  text,
  children,
  action,
  className = '',
}: WarningBannerProps) {
  const style = VARIANT_STYLES[variant]
  const Icon = style.icon

  return (
    <div
      role={variant === 'info' ? 'status' : 'alert'}
      className={`flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-[12px] leading-5 ${style.box} ${className}`}
    >
      <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${style.title}`} />
      <div className="min-w-0 flex-1">
        <p className={`font-semibold ${style.title}`}>{title}</p>
        {text && <p className="mt-1 text-ink-soft">{text}</p>}
        {children && <div className="mt-1.5 text-ink-soft">{children}</div>}
        {action && (
          <button
            type="button"
            onClick={action.onClick}
            className="mt-2 inline-flex min-h-11 items-center rounded-lg border border-line bg-tint px-3 text-[12px] font-medium text-ink transition-colors hover:bg-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500"
          >
            {action.label}
          </button>
        )}
      </div>
    </div>
  )
}
