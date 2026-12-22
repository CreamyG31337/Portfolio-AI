// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { formatDollars, sortPoliticians, type RankedPolitician } from './congress_ranking';

const person = (politician: string, rating: number, high_dollars: number): RankedPolitician => ({
    politician, rating, high_dollars, party: '', state: '', chamber: 'House', high_trades: 0,
    high_pct: 0, scored: 5, trades: 5, last_trade: '2026-01-01', top_tickers: [],
});
const rows = [person('Bea', 25, 78e6), person('Al', 71, 4e6), person('Cy', 40, 4e6)];
const names = (list: RankedPolitician[]) => list.map(r => r.politician);

describe('politician ranking', () => {
    it('sorts by any column, both ways', () => {
        expect(names(sortPoliticians(rows, 'rating', true))).toEqual(['Al', 'Cy', 'Bea']);
        expect(names(sortPoliticians(rows, 'politician', false))).toEqual(['Al', 'Bea', 'Cy']);
    });
    it('breaks ties by rating and leaves the input alone', () => {
        expect(names(sortPoliticians(rows, 'high_dollars', true))).toEqual(['Bea', 'Al', 'Cy']);
        expect(names(rows)).toEqual(['Bea', 'Al', 'Cy']);
    });
    it('formats dollars without a "$1000K"', () => {
        expect([0, 24000, 999_900, 78.2e6].map(formatDollars)).toEqual(['-', '$24K', '$1.0M', '$78.2M']);
    });
});
