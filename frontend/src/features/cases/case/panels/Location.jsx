import React, { useState } from 'react'
import { Loader2, MapPin } from 'lucide-react'
import { Button } from '@/shared/ui/button'
import { cn } from '@/shared/lib/utils'
import { Panel, dateTime } from '@/shared/ui/workspace'
import { LocationMap } from '../LocationMap'
import { AddressComparison } from './Qualification'

export function LocationPanel({ points, facts, onLogVisit }) {
  // What the rules compared: the GPS position, and the home address the applicant typed.
  const location = facts?._notes?.location || null
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const logVisit = () => {
    setError('')
    if (!navigator.geolocation) {
      setError('This device cannot share its location.')
      return
    }
    setBusy(true)
    navigator.geolocation.getCurrentPosition(
      async (position) => {
        try {
          await onLogVisit({ latitude: position.coords.latitude, longitude: position.coords.longitude, accuracy: position.coords.accuracy })
        } catch (visitError) {
          setError(visitError.message)
        } finally {
          setBusy(false)
        }
      },
      () => {
        setError('Location permission was refused. Allow it in the browser to log a visit.')
        setBusy(false)
      },
      { enableHighAccuracy: true, timeout: 15000 }
    )
  }

  return (
    <Panel
      title="Location"
      action={
        onLogVisit ? (
          <Button variant="outline" size="sm" onClick={logVisit} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : <MapPin />}
            Log a visit here
          </Button>
        ) : null
      }
    >
      {points.length ? (
        <>
          <LocationMap points={points} />
          <ul className="mt-3 space-y-2.5 text-xs text-muted-foreground">
            {points.map((point) => {
              const coordinates = `${Number(point.latitude).toFixed(6)}, ${Number(point.longitude).toFixed(6)}`
              const compared = location?.gps && Number(location.gps.latitude).toFixed(5) === Number(point.latitude).toFixed(5) && Number(location.gps.longitude).toFixed(5) === Number(point.longitude).toFixed(5)
              return (
                <li key={point.id} className="flex items-start gap-2">
                  <span className={cn('mt-1 size-2 shrink-0 rounded-full', point.source === 'applicant' ? 'bg-primary' : 'bg-brand')} aria-hidden="true" />
                  <span className="min-w-0">
                    <span className="block text-foreground">
                      {point.source === 'applicant' ? 'Applicant at submission' : `Visit by ${point.capturedByName || 'staff'}`}
                      {point.note ? `: ${point.note}` : ''}
                    </span>
                    <span className="block">
                      GPS <span className="font-mono text-foreground">{coordinates}</span>
                      {point.accuracyMeters ? `, accurate to about ${point.accuracyMeters} m` : ''}
                      {compared && location.gps.place ? `, near ${location.gps.place}` : ''}
                    </span>
                    <span className="block">
                      {dateTime(point.capturedAt)} ·{' '}
                      <a href={`https://www.google.com/maps?q=${point.latitude},${point.longitude}`} target="_blank" rel="noreferrer" className="font-medium text-primary hover:underline">
                        Open in Google Maps
                      </a>
                    </span>
                  </span>
                </li>
              )
            })}
          </ul>
          <AddressComparison location={location} />
        </>
      ) : (
        <p className="text-sm text-muted-foreground">No location was shared with this application.</p>
      )}
      {error ? (
        <p role="alert" className="mt-2 text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </Panel>
  )
}
