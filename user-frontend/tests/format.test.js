/**
 * 格式化工具测试（M4.1）。
 */
import { describe, it, expect } from 'vitest'
import { money, dateOnly, dateTime, statusTone } from '../src/format.js'

describe('format', () => {
  it('money：两位小数，空值为破折号', () => {
    expect(money(2280)).toBe('¥2280.00')
    expect(money('1368')).toBe('¥1368.00')
    expect(money(null)).toBe('—')
  })
  it('dateOnly：取前 10 位', () => {
    expect(dateOnly('2026-12-15T00:00:00+08:00')).toBe('2026-12-15')
    expect(dateOnly(null)).toBe('—')
  })
  it('dateTime：非法值原样返回', () => {
    expect(dateTime('not-a-date')).toBe('not-a-date')
    expect(dateTime(null)).toBe('—')
    expect(dateTime('2026-11-02T10:21:00')).toBe('2026-11-02 10:21')
  })
  it('statusTone：配色', () => {
    expect(statusTone('paid')).toBe('ok')
    expect(statusTone('pending')).toBe('warn')
    expect(statusTone('absent')).toBe('bad')
    expect(statusTone('unknown')).toBe('')
  })
})
