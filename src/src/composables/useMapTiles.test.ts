import { describe, expect, it } from 'vitest'
import { tileUrl } from './useMapTiles'
import { CARTO_API_KEY, CARTO_BASEMAP_STYLE } from '../utils/constants'

describe('tileUrl', () => {
  it('passes the CARTO basemap key via the `key` query parameter', () => {
    const url = new URL(tileUrl(3, 4, 2))
    expect(url.hostname).toBe('a.basemaps.cartocdn.com')
    expect(url.pathname).toBe(`/${CARTO_BASEMAP_STYLE}/3/4/2.png`)
    expect(url.searchParams.get('key')).toBe(CARTO_API_KEY)
    expect(url.searchParams.has('api_key')).toBe(false)
  })
})
