/** Нативная оболочка Capacitor: статус-бар, splash, кнопка «Назад», deep links и камера. */

import { Capacitor } from '@capacitor/core'
import type { Photo } from '@capacitor/camera'
import { parseAppRoute } from './deepLinks'
import type { AppRoute } from './deepLinks'

/** Приложение запущено внутри Capacitor (Android), а не в браузере. */
export function isNativeApp(): boolean {
  return Capacitor.isNativePlatform()
}

/** Код ошибки камеры, который UI переводит в понятное сообщение. */
export type CameraFailureCode =
  | 'permission_denied'
  | 'no_camera'
  | 'read_failed'
  | 'camera_failed'
  | 'cancelled'

/** Ошибка нативной камеры/галереи. Отмена пользователем ошибкой не считается. */
export class CameraError extends Error {
  readonly code: CameraFailureCode

  constructor(code: CameraFailureCode, message?: string) {
    super(message ?? code)
    this.name = 'CameraError'
    this.code = code
  }
}

/** Доступна ли нативная камера (только внутри Capacitor). */
export function isCameraAvailable(): boolean {
  return Capacitor.isNativePlatform()
}

// Коды @capacitor/camera 8.2+; на старых версиях плагина проверяем текст ошибки.
const CAMERA_PERMISSION_CODES = new Set([
  'OS-PLUG-CAMR-0003', // CameraPermissionDenied
  'OS-PLUG-CAMR-0005', // GalleryPermissionDenied
])
const CAMERA_CANCEL_CODES = new Set([
  'OS-PLUG-CAMR-0006', // TakePhotoCancelled
  'OS-PLUG-CAMR-0020', // ChooseMediaCancelled
])
const CAMERA_MISSING_CODES = new Set(['OS-PLUG-CAMR-0007']) // NoCameraAvailable

function causeCode(cause: unknown): string | null {
  if (
    typeof cause === 'object' &&
    cause !== null &&
    'code' in cause &&
    typeof (cause as { code?: unknown }).code === 'string'
  ) {
    return (cause as { code: string }).code
  }
  return null
}

function causeMessage(cause: unknown): string {
  if (cause instanceof Error) {
    return cause.message
  }
  if (typeof cause === 'string') {
    return cause
  }
  return ''
}

function toCameraError(cause: unknown): CameraError {
  if (cause instanceof CameraError) {
    return cause
  }
  const code = causeCode(cause)
  const message = causeMessage(cause)
  if ((code !== null && CAMERA_CANCEL_CODES.has(code)) || /cancel/i.test(message)) {
    return new CameraError('cancelled', message)
  }
  if (
    (code !== null && CAMERA_PERMISSION_CODES.has(code)) ||
    /permission|denied|access/i.test(message)
  ) {
    return new CameraError('permission_denied', message)
  }
  if (
    (code !== null && CAMERA_MISSING_CODES.has(code)) ||
    /no camera/i.test(message)
  ) {
    return new CameraError('no_camera', message)
  }
  return new CameraError('camera_failed', message || 'camera_failed')
}

async function photoToFile(photo: Photo): Promise<File> {
  if (!photo.webPath) {
    throw new CameraError('read_failed', 'photo_web_path_missing')
  }

  let blob: Blob
  try {
    const response = await fetch(photo.webPath)
    if (!response.ok) {
      throw new Error(`photo_fetch_${response.status}`)
    }
    blob = await response.blob()
  } catch (cause) {
    if (cause instanceof CameraError) {
      throw cause
    }
    throw new CameraError('read_failed', causeMessage(cause) || 'photo_fetch_failed')
  }

  const format = photo.format === 'jpg' ? 'jpeg' : photo.format || 'jpeg'
  const extension = format === 'jpeg' ? 'jpg' : format
  return new File([blob], `label.${extension}`, {
    type: blob.type || `image/${format}`,
    lastModified: Date.now(),
  })
}

async function getPhotoFile(source: 'camera' | 'gallery'): Promise<File | null> {
  if (!isNativeApp()) {
    // В браузере FoodScanner использует <input type="file" capture>.
    return null
  }

  let photo: Photo
  try {
    const { Camera, CameraResultType, CameraSource } = await import(
      '@capacitor/camera'
    )
    photo = await Camera.getPhoto({
      resultType: CameraResultType.Uri,
      source: source === 'camera' ? CameraSource.Camera : CameraSource.Photos,
      quality: 85,
      width: 2048,
      correctOrientation: true,
    })
  } catch (cause) {
    const error = toCameraError(cause)
    if (error.code === 'cancelled') {
      return null
    }
    throw error
  }

  return photoToFile(photo)
}

/**
 * Снять фото этикетки нативной камерой.
 *
 * Возвращает `null` в браузере, при отмене и если пользователь закрыл камеру.
 * Отказ в разрешении приходит как `CameraError` с кодом `permission_denied`.
 */
export async function takePhoto(): Promise<File | null> {
  return getPhotoFile('camera')
}

/** Выбрать фото этикетки из галереи. Контракт тот же, что у `takePhoto`. */
export async function pickPhoto(): Promise<File | null> {
  return getPhotoFile('gallery')
}

/** Применить нативную тему и скрыть splash после готовности WebView. */
export async function setupNativeShell(): Promise<void> {
  if (!isNativeApp()) {
    return
  }

  try {
    const [{ StatusBar, Style }, { SplashScreen }] = await Promise.all([
      import('@capacitor/status-bar'),
      import('@capacitor/splash-screen'),
    ])
    await StatusBar.setOverlaysWebView({ overlay: true })
    await StatusBar.setStyle({ style: Style.Dark })
    await StatusBar.setBackgroundColor({ color: '#171717' })
    await SplashScreen.hide()
  } catch {
    // Нативные плагины — улучшение: сбой не должен блокировать рендер чата.
  }
}

/** Обработать системную кнопку «Назад». Возвращает функцию отписки. */
export async function registerNativeBack(
  onBack: () => boolean,
): Promise<() => void> {
  if (!isNativeApp()) {
    return () => {}
  }

  try {
    const { App: CapacitorApp } = await import('@capacitor/app')
    const handle = await CapacitorApp.addListener('backButton', () => {
      if (!onBack()) {
        void CapacitorApp.minimizeApp()
      }
    })
    return () => {
      void handle.remove()
    }
  } catch {
    return () => {}
  }
}

/** Маршрут нативной ссылки: карточка питомца, раздел питания или чат. */
export type NativeDeepLink =
  | AppRoute
  | { type: 'nutrition'; patientId: number | null }

/** Обработчики нативных ссылок (T-184, T-220). */
export interface NativeDeepLinkHandlers {
  /** `vetassistant://patient/{id}` и `vetassistant://open?patient={id}`. */
  onPatient: (patientId: number) => void
  /** `vetassistant://nutrition[/{patientId}]`; без id — просто раздел. */
  onNutrition: (patientId: number | null) => void
}

function parsePositiveId(value: string | null | undefined): number | null {
  if (!value) {
    return null
  }
  const id = Number(value)
  return Number.isInteger(id) && id > 0 ? id : null
}

/**
 * Разбор nutrition-ссылки. `undefined` означает «это не nutrition-ссылка»,
 * `null` — «ссылка не распознана».
 */
function parseNutritionLink(
  input: string,
): NativeDeepLink | null | undefined {
  let url: URL
  try {
    url = new URL(input)
  } catch {
    return null
  }

  if (url.protocol !== 'vetassistant:') {
    return undefined
  }
  if (url.hostname.toLowerCase() !== 'nutrition') {
    return undefined
  }

  const queryId = parsePositiveId(
    url.searchParams.get('patient') ?? url.searchParams.get('patient_id'),
  )
  if (queryId !== null) {
    return { type: 'nutrition', patientId: queryId }
  }

  // vetassistant://nutrition и vetassistant://nutrition/7.
  // Ссылки вида /analysis/{id} открывают раздел без выбранного питомца.
  const firstSegment = url.pathname.split('/').filter(Boolean)[0] ?? null
  return { type: 'nutrition', patientId: parsePositiveId(firstSegment) }
}

/**
 * Разобрать ссылку, открывшую приложение: patient/open (T-184),
 * nutrition и nutrition/{patientId} (T-220), HTTPS-путь.
 */
export function parseNativeDeepLink(
  input: string | null | undefined,
): NativeDeepLink | null {
  if (!input) {
    return null
  }

  const nutrition = parseNutritionLink(input)
  if (nutrition !== undefined) {
    return nutrition
  }

  return parseAppRoute(input)
}

// Ссылка, пришедшая до регистрации обработчиков (холодный старт WebView),
// не теряется: храним её и отдаём при регистрации.
let activeHandlers: NativeDeepLinkHandlers | null = null
let pendingDeepLink: NativeDeepLink | null = null
// getLaunchUrl отдаёт один и тот же URL при повторной регистрации слушателя,
// поэтому холодный старт обрабатываем ровно один раз.
let launchUrlConsumed = false

function deliverDeepLink(link: NativeDeepLink): void {
  if (!activeHandlers) {
    pendingDeepLink = link
    return
  }
  if (link.type === 'patient') {
    activeHandlers.onPatient(link.patientId)
    return
  }
  if (link.type === 'nutrition') {
    activeHandlers.onNutrition(link.patientId)
  }
  // chat-ссылку отдельно не обрабатываем: чат — вид по умолчанию.
}

/**
 * Подписаться на deep links (`vetassistant://...`). Возвращает функцию отписки.
 *
 * Холодный старт (запуск по ярлыку/ссылке) читается через `getLaunchUrl`,
 * потому что `appUrlOpen` в этом случае не срабатывает.
 */
export async function registerNativeDeepLinks(
  handlers: NativeDeepLinkHandlers,
): Promise<() => void> {
  if (!isNativeApp()) {
    return () => {}
  }

  activeHandlers = handlers
  if (pendingDeepLink) {
    const pending = pendingDeepLink
    pendingDeepLink = null
    deliverDeepLink(pending)
  }

  try {
    const { App: CapacitorApp } = await import('@capacitor/app')
    const handle = await CapacitorApp.addListener('appUrlOpen', (event) => {
      const link = parseNativeDeepLink(event.url)
      if (link) {
        deliverDeepLink(link)
      }
    })

    if (!launchUrlConsumed) {
      launchUrlConsumed = true
      const launch = await CapacitorApp.getLaunchUrl()
      const link = launch?.url ? parseNativeDeepLink(launch.url) : null
      if (link) {
        deliverDeepLink(link)
      }
    }

    return () => {
      void handle.remove()
      if (activeHandlers === handlers) {
        activeHandlers = null
      }
    }
  } catch {
    if (activeHandlers === handlers) {
      activeHandlers = null
    }
    return () => {}
  }
}
