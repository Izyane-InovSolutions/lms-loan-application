/**
 * The device's position, which every submission records: { point } or { error } saying,
 * in words the applicant can act on, why it couldn't be had.
 */
export const currentPosition = () =>
  new Promise((resolve) => {
    if (!navigator.geolocation) return resolve({ error: 'This browser can’t share a location. Open the application in another browser, such as Chrome, to submit.' })
    navigator.geolocation.getCurrentPosition(
      (position) => resolve({ point: { latitude: position.coords.latitude, longitude: position.coords.longitude, accuracy: position.coords.accuracy } }),
      (failure) =>
        resolve({
          error:
            failure.code === 1
              ? 'We need your location to submit. Allow location for this site (in your browser’s address bar or settings), then press Submit again.'
              : 'We couldn’t get your location. Turn on location (GPS) on your device, then press Submit again.',
        }),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
    )
  })
