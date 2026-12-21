import { describe, expect, it } from 'vitest'
import { MOCK_CURRENT, MOCK_INCOMING, MOCK_SETTINGS, applySync, describeSummary, diffRecords, formatValue, settingsGaps, sourceById, syncSummary } from '../src/features/settings/lib/dataSourcesMock.js'

const products = sourceById('products')

describe('data sources (sample data)', () => {
  it('diffs records by key: new, changed (with the fields), missing and unchanged, changes first', () => {
    const diff = diffRecords(MOCK_CURRENT.products, MOCK_INCOMING.products, 'code', products.fields)
    expect(diff.map((row) => [row.id, row.change])).toEqual([
      ['PL-MED', 'new'],
      ['PL-SAL', 'changed'],
      ['PL-EDU', 'missing'],
      ['PL-VEH', 'same'],
      ['BL-WC', 'same'],
      ['BL-EQP', 'same'],
    ])
    expect(diff.find((row) => row.id === 'PL-SAL').changedFields).toEqual(['interestRate'])
  })

  it('leaves out records already switched off here', () => {
    const current = [{ code: 'A', name: 'Old', retired: true }]
    expect(diffRecords(current, [], 'code', [{ key: 'name' }])).toEqual([])
  })

  it('retires records gone from the source, or keeps them, as set', () => {
    const diff = diffRecords(MOCK_CURRENT.products, MOCK_INCOMING.products, 'code', products.fields)
    expect(syncSummary(diff, 'retire')).toEqual({ added: 1, updated: 1, retired: 1, kept: 0, unchanged: 3 })
    expect(syncSummary(diff, 'keep')).toMatchObject({ retired: 0, kept: 1 })
    expect(describeSummary(syncSummary(diff, 'retire'), 'product')).toBe('1 added, 1 updated, 1 switched off.')
    expect(describeSummary({ added: 0, updated: 0, retired: 0, kept: 0, unchanged: 4 }, 'type')).toMatch(/every type matches/)

    const retired = applySync(MOCK_CURRENT.products, MOCK_INCOMING.products, 'code', 'retire')
    expect(retired.find((record) => record.code === 'PL-EDU').retired).toBe(true)
    expect(retired.find((record) => record.code === 'PL-SAL').interestRate).toBe(0.045)
    expect(applySync(MOCK_CURRENT.products, MOCK_INCOMING.products, 'code', 'keep').find((record) => record.code === 'PL-EDU').retired).toBeUndefined()
  })

  it('a synced list then matches its source', () => {
    for (const id of ['products', 'collateralTypes', 'collateralItems']) {
      const source = sourceById(id)
      const synced = applySync(MOCK_CURRENT[id], MOCK_INCOMING[id], source.key, 'retire')
      expect(syncSummary(diffRecords(synced, MOCK_INCOMING[id], source.key, source.fields), 'retire')).toMatchObject({ added: 0, updated: 0, retired: 0 })
    }
  })

  it('starts every list typed in here, never synced', () => {
    expect(Object.values(MOCK_SETTINGS).map((settings) => [settings.kind, settings.lastSync])).toEqual([
      ['workspace', null],
      ['workspace', null],
      ['workspace', null],
    ])
  })

  it('says what a source lacks before it can sync', () => {
    expect(settingsGaps(MOCK_SETTINGS.collateralTypes, sourceById('collateralTypes'))).toEqual([])
    expect(settingsGaps(MOCK_SETTINGS.products, products)).toEqual([])
    expect(settingsGaps({ ...MOCK_SETTINGS.products, kind: 'lms' }, products)).toEqual([])
    expect(settingsGaps({ ...MOCK_SETTINGS.products, kind: 'lms', path: ' ' }, products)).toEqual(['the LMS path'])
    expect(settingsGaps({ ...MOCK_SETTINGS.products, kind: 'api', baseUrl: 'http://x', apiKeySet: false, mapping: { ...MOCK_SETTINGS.products.mapping, name: '' } }, products)).toEqual([
      'an https address',
      'an API key',
      'a source field for name',
    ])
  })

  it('formats values by column', () => {
    expect(formatValue('percent', 0.045)).toBe('4.5%')
    expect(formatValue('money', 50000)).toBe('K50,000')
    expect(formatValue('type', 'motor_vehicle', { motor_vehicle: 'Motor vehicle' })).toBe('Motor vehicle')
    expect(formatValue('text', '')).toBe('—')
  })
})
