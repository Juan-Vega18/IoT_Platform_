// Foto del nodo: la API exige el token, así que se pide como blob y se muestra con un object URL.
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { onboardingApi } from '../api/onboarding'
import { DeviceArt } from './DeviceArt'

export function PhotoImg({ nodeId, photoId, platform, alt }: { nodeId: string; photoId: number | null | undefined; platform: string; alt: string }) {
  const q = useQuery({
    queryKey: ['photo', nodeId, photoId],
    queryFn: () => onboardingApi.photoBlob(nodeId, photoId!),
    enabled: photoId !== null && photoId !== undefined,
    staleTime: Infinity,
  })
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!q.data) return
    const u = URL.createObjectURL(q.data)
    setUrl(u)
    return () => URL.revokeObjectURL(u)
  }, [q.data])
  if (url) return <img className="node-photo" src={url} alt={alt} />
  return (
    <div className="node-photo node-photo--art" role="img" aria-label={`${alt} (dibujo de la plataforma)`}>
      <DeviceArt platform={platform} size={140} />
    </div>
  )
}

export const MAX_PHOTO = 2 * 1024 * 1024
export const PHOTO_TYPES = ['image/jpeg', 'image/png', 'image/webp']
