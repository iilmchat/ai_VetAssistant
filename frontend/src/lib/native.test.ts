import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  CameraError,
  isCameraAvailable,
  parseNativeDeepLink,
  pickPhoto,
  takePhoto,
} from './native'

const coreMock = vi.hoisted(() => ({
  isNativePlatform: vi.fn(() => false),
}))

const cameraMock = vi.hoisted(() => ({
  getPhoto: vi.fn(),
  CameraResultType: { Uri: 'uri' },
  CameraSource: { Camera: 'CAMERA', Photos: 'PHOTOS' },
}))

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: coreMock.isNativePlatform },
}))

vi.mock('@capacitor/camera', () => ({
  Camera: { getPhoto: cameraMock.getPhoto },
  CameraResultType: cameraMock.CameraResultType,
  CameraSource: cameraMock.CameraSource,
}))

function stubPhotoFetch(type = 'image/jpeg', bytes = [1, 2, 3]): void {
  const response = new Response(new Blob([new Uint8Array(bytes)], { type }), {
    status: 200,
  })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response))
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  coreMock.isNativePlatform.mockReturnValue(false)
})

describe('parseNativeDeepLink', () => {
  it('разбирает существующие patient-ссылки (T-184)', () => {
    expect(parseNativeDeepLink('vetassistant://patient/7')).toEqual({
      type: 'patient',
      patientId: 7,
    })
    expect(parseNativeDeepLink('vetassistant://open?patient=7')).toEqual({
      type: 'patient',
      patientId: 7,
    })
  })

  it('открывает раздел питания без питомца', () => {
    expect(parseNativeDeepLink('vetassistant://nutrition')).toEqual({
      type: 'nutrition',
      patientId: null,
    })
  })

  it('разбирает vetassistant://nutrition/{patientId}', () => {
    expect(parseNativeDeepLink('vetassistant://nutrition/12')).toEqual({
      type: 'nutrition',
      patientId: 12,
    })
    expect(parseNativeDeepLink('vetassistant://nutrition/12/plan')).toEqual({
      type: 'nutrition',
      patientId: 12,
    })
    expect(parseNativeDeepLink('vetassistant://nutrition?patient=12')).toEqual({
      type: 'nutrition',
      patientId: 12,
    })
  })

  it('не подставляет пациента в служебные nutrition-ссылки', () => {
    expect(parseNativeDeepLink('vetassistant://nutrition/analysis/3')).toEqual({
      type: 'nutrition',
      patientId: null,
    })
    expect(parseNativeDeepLink('vetassistant://nutrition/abc')).toEqual({
      type: 'nutrition',
      patientId: null,
    })
  })

  it('сохраняет chat и HTTPS-маршруты', () => {
    expect(parseNativeDeepLink('vetassistant://open')).toEqual({ type: 'chat' })
    expect(parseNativeDeepLink('https://app.ai-pets.ru/patient/7')).toEqual({
      type: 'patient',
      patientId: 7,
    })
  })

  it('отвергает неизвестные и некорректные ссылки', () => {
    expect(parseNativeDeepLink('')).toBeNull()
    expect(parseNativeDeepLink('not a url')).toBeNull()
    expect(parseNativeDeepLink('https://other.ru/nutrition/7')).toBeNull()
    expect(parseNativeDeepLink('vetassistant://nutrition/0')).toEqual({
      type: 'nutrition',
      patientId: null,
    })
  })
})

describe('камера', () => {
  it('в браузере камера недоступна и файл не запрашивается', async () => {
    expect(isCameraAvailable()).toBe(false)
    await expect(takePhoto()).resolves.toBeNull()
    await expect(pickPhoto()).resolves.toBeNull()
    expect(cameraMock.getPhoto).not.toHaveBeenCalled()
  })

  it('takePhoto снимает фото и отдаёт File из webPath', async () => {
    coreMock.isNativePlatform.mockReturnValue(true)
    cameraMock.getPhoto.mockResolvedValue({
      webPath: 'https://example.test/photo.jpg',
      format: 'jpeg',
    })
    stubPhotoFetch('image/jpeg', [1, 2, 3])

    const file = await takePhoto()

    expect(isCameraAvailable()).toBe(true)
    expect(file).toBeInstanceOf(File)
    expect(file?.name).toBe('label.jpg')
    expect(file?.type).toBe('image/jpeg')
    expect(file?.size).toBe(3)
    expect(cameraMock.getPhoto).toHaveBeenCalledWith({
      resultType: 'uri',
      source: 'CAMERA',
      quality: 85,
      width: 2048,
      correctOrientation: true,
    })
    expect(fetch).toHaveBeenCalledWith('https://example.test/photo.jpg')
  })

  it('pickPhoto открывает галерею и сохраняет формат', async () => {
    coreMock.isNativePlatform.mockReturnValue(true)
    cameraMock.getPhoto.mockResolvedValue({
      webPath: 'https://example.test/photo.png',
      format: 'png',
    })
    stubPhotoFetch('image/png', [4, 5])

    const file = await pickPhoto()

    expect(file?.name).toBe('label.png')
    expect(file?.type).toBe('image/png')
    expect(file?.size).toBe(2)
    expect(cameraMock.getPhoto).toHaveBeenCalledWith(
      expect.objectContaining({ source: 'PHOTOS' }),
    )
  })

  it('отмена пользователем возвращает null, а не ошибку', async () => {
    coreMock.isNativePlatform.mockReturnValue(true)
    cameraMock.getPhoto.mockRejectedValue(
      Object.assign(new Error('User cancelled photos app'), {
        code: 'OS-PLUG-CAMR-0006',
      }),
    )

    await expect(takePhoto()).resolves.toBeNull()
    await expect(pickPhoto()).resolves.toBeNull()
  })

  it('permission denied превращается в понятный CameraError', async () => {
    coreMock.isNativePlatform.mockReturnValue(true)
    cameraMock.getPhoto.mockRejectedValue(
      Object.assign(new Error('Camera permission denied'), {
        code: 'OS-PLUG-CAMR-0003',
      }),
    )

    const error = await takePhoto().catch((cause: unknown) => cause)

    expect(error).toBeInstanceOf(CameraError)
    expect(error).toMatchObject({
      name: 'CameraError',
      code: 'permission_denied',
    })
  })

  it('нечитаемый webPath даёт read_failed, а не сырую ошибку fetch', async () => {
    coreMock.isNativePlatform.mockReturnValue(true)
    cameraMock.getPhoto.mockResolvedValue({
      webPath: 'https://example.test/photo.jpg',
      format: 'jpeg',
    })
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('network down')))

    const error = await takePhoto().catch((cause: unknown) => cause)

    expect(error).toBeInstanceOf(CameraError)
    expect(error).toMatchObject({ code: 'read_failed' })
  })
})
