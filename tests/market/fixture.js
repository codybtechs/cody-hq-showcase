// Synthetic Market Stall snapshot shared by the render test and the browser test. Invented tickers, round numbers,
// 2030 dates; nothing here is, or was derived from, a real balance, trade or id.
'use strict';

const GEN = '2030-02-10T06:00:00Z';
const EVIL = '<script>alert("x")</script> O\'REILLY <img src=x onerror=alert(1)>';

function days(n, f) {
  return Array.from({ length: n }, (_, i) => ({ date: new Date(Date.UTC(2030, 0, 1 + i)).toISOString().slice(0, 10), pnl: f(i) }));
}
// The older guessed shape (bare lists, earlier field names). Kept to prove the alias fallbacks still work.
function legacy() {
  return {
    schema: 1, generated_at: GEN,
    endpoints: {
      dashboard: { mode: 'paper', canary_field: 'CANARY-DASH' },
      status: {
        status: 'ok', mode: 'paper', canary_field: 'CANARY-STATUS',
        jobs: [
          { name: 'scan', interval_seconds: 300, last_success: '2030-02-10T05:58:00Z', status: 'ok' },
          { name: 'settle', interval_minutes: 15, last_success: '2030-02-10T05:00:00Z', status: 'ok' },
          { name: 'sentiment', interval: '1h', last_success: '2030-02-10T05:30:00Z', error: 'timeout once' },
          { name: 'portfolio', status: 'error', last_success: '2030-02-09T00:00:00Z' },
          { name: 'mystery' },
        ],
      },
      paper_stats: { total_pnl: 123.45, wins: 6, losses: 4, total_trades: 10, balance: 1000.5, canary_field: 'CANARY-STATS' },
      paper_daily: days(10, (i) => (i % 3 === 0 ? -2.5 * (i + 1) : 4 * i)),
      paper_trades_open: [
        { market: 'SYNTH-A', side: 'yes', qty: 3, entry_price: 42, opened_at: '2030-02-10T04:00:00Z', unrealized_pnl: -1.5, strategy: 'alpha' },
        { market: EVIL, side: 'no', qty: 1, entry_price: 7, opened_at: '2030-02-10T05:00:00Z', unrealized_pnl: 2 },
      ],
      paper_trades: [
        { market: 'SYNTH-B', side: 'yes', qty: 2, entry_price: 30, exit_price: 55, pnl: 0.5, closed_at: '2030-02-09T10:00:00Z', result: 'win' },
        { market: 'SYNTH-C', side: 'no', qty: 5, entry_price: 60, exit_price: 20, pnl: -2, closed_at: '2030-02-09T12:00:00Z', result: 'loss' },
      ],
      paper_signals: [
        { ticker: 'SYNTH-A', signal: 'buy', strength: 0.8123, created_at: '2030-02-10T05:00:00Z', reason: 'synthetic reason' },
        { ticker: 'SYNTH-B', signal: 'sell', strength: 0.5, created_at: '2030-02-10T05:30:00Z', reason: EVIL },
      ],
      sentiment_latest: { score: 0.25, label: 'Mildly bullish', timestamp: '2030-02-10T05:45:00Z', source: 'synthetic', canary_field: 'CANARY-SENT' },
      broker_portfolio: {
        total_value: 2500, cash: 100, account_number: 'CANARY-ACCT-12345678', canary_field: 'CANARY-PORT',
        holdings: [
          { symbol: 'SYNTHCOIN', quantity: 2, price: 100, value: 200, cost_basis: 150, account_id: 'CANARY-ID' },
          { symbol: 'FAKEBIT', quantity: 0.5, price: 4600, value: 2300, cost_basis: 1000 },
        ],
      },
    },
  };
}

// The bot's real shapes (wrappers, field names), with invented values. Ids and account numbers are planted on purpose
// (CANARY-*, long digit runs): the page must never draw any of them.
const MINUTE = 60000;
const at = (m) => new Date(Date.parse(GEN) + m * MINUTE).toISOString();
function tradeRow(i, o) {
  return Object.assign({ id: 100 + i, date: '2030-02-10', symbol: 'SYNA', direction: 'long', status: 'open', shares: 3, entry_price: 42.5,
    entry_time: at(-120), exit_price: null, exit_time: null, exit_reason: null, result_usd: null, result_pct: null, stop_loss: 40,
    take_profit1: 45, take_profit2: 48, composite_score: 0.71, tf1_score: 0.5, tf2_score: 0.4, tf3_score: 0.3, majority_tfs: 2,
    chop_clear: true, signal_id: 7, strategy_id: 2 }, o || {});
}
function signalRow(i, o) {
  return Object.assign({ id: 500 + i, symbol: 'SYNA', signal: 'buy', timestamp: at(-30 + i), composite: 0.62, tf1_score: 0.5, tf2_score: 0.4,
    tf3_score: 0.3, majority: 2, market_bias: 'bullish', vix: 17.5, fg_value: 61, filter_score: 0.8, atr: 1.2, is_choppy: false, sl: 40,
    tp1: 45, tp2: 48, strategy_id: 2 }, o || {});
}
// 99 days, deliberately not in date order. Day i (0 = 2029-11-01) has pnl +4..+8 when i is odd, -2..-8 when i is even.
function dayPnl(i) { return i % 2 ? 4 + (i % 5) : -(2 + (i % 7)); }
function realDays() {
  const n = 99, rows = [];
  for (let i = 0; i < n; i++) {
    rows.push({ date: new Date(Date.UTC(2029, 10, 1 + i)).toISOString().slice(0, 10), daily_pnl: dayPnl(i), trades_taken: 3, wins: 2, losses: 1,
      win_rate: 0.5, symbols: ['SYNA', 'SYNB'], best_trade: { symbol: 'SYNA', direction: 'long', exit_reason: 'tp1', id: 1, result_usd: 5 },
      worst_trade: { symbol: 'SYNB', direction: 'short', exit_reason: 'stop', id: 2, result_usd: -3 } });
  }
  return rows.map((r, i) => rows[(i * 7) % n]);       // 7 is coprime with 99, so this is a permutation
}
function snap() {
  const holdings = [
    { asset: 'SYNB', available_qty: 1.5, current_price: 100, id: 'CANARY-ID-99887766', pct: 12, price_usd: 100, quantity: 1.5,
      timestamp: at(-2), value: 150, value_usd: 150, account_number: 'CANARY-ACCT-12345678' },
  ];
  return {
    schema: 1, generated_at: GEN,
    endpoints: {
      dashboard: {
        live_signals: [{ composite: 0.62, signal: 'buy', strategy_name: 'momo', symbol: 'SYNA', timestamp: at(-5) }],
        open_trades: [tradeRow(1), tradeRow(2, { symbol: 'SYNC', direction: 'short', entry_time: at(-60) })],
        broker: { buying_power: 50, total_value: 1250, account_number: 'CANARY-ACCT-12345678', holdings },
        sentiment: { fg_label: 'Greed', fg_value: 61, market_bias: 'bullish', vix: 17.5, vix_label: 'low' },
        strategy_today: [{ losses: 1, name: 'momo', pnl: -3.25, strategy_id: 2, wins: 2 }],
        system: { active_strategies: 2, bot_running: true, discord_alerts_enabled: false, last_signal_at: at(-5), next_run: at(20) },
        today_performance: { best_trade: { pnl: 5, symbol: 'SYNA' }, losses: 1, total_pnl: 12.5, trades_taken: 3, win_rate: 0.6667, wins: 2,
          worst_trade: { pnl: -3.25, symbol: 'SYNB' } },
      },
      status: {
        bot_version: '0.0.0-synth', healthy: true, scheduler_running: true, kalshi_connected: true, news_connected: false,
        claude_connected: true, open_positions: 0, total_trades: 40, started_at: at(-60 * 24), next_run: at(20),
        schedule_interval_hours: 0.5, account_number: 'CANARY-ACCT-12345678',
        jobs: [
          { id: 'paper_trader', interval_seconds: 300, healthy: true, overdue: false, stale: false, paused: false, runs: 120, failures: 2,
            consecutive_failures: 0, missed_runs: 0, last_run_at: at(-2), last_success_at: at(-2), last_error: null, last_error_at: null,
            last_missed_at: null, next_run_time: at(3) },
          { id: 'rh_monitor', interval_seconds: 300, healthy: true, overdue: true, stale: false, paused: false, runs: 50, failures: 0,
            consecutive_failures: 0, missed_runs: 4, last_run_at: at(-2), last_success_at: at(-2), next_run_time: at(3) },
          { id: 'sentiment', interval_seconds: 600, healthy: false, overdue: false, stale: false, paused: false, runs: 30, failures: 9,
            consecutive_failures: 3, missed_runs: 0, last_run_at: at(-2), last_success_at: at(-90), last_error: 'timeout',
            last_error_at: at(-2) },
          { id: 'signal_tracker', interval_seconds: 900, healthy: true, overdue: false, stale: false, paused: true, runs: 5, failures: 0 },
          { id: 'kalshi_scan', interval_seconds: 300, last_success_at: at(-40) },
        ],
        last_scan: { error: null, id: 77, markets_seen: 120, opportunities: 4, ran_at: at(-2), summary: 'synthetic scan summary', trades_taken: 1,
          trigger: 'schedule' },
        tickers: [
          { symbol: 'SYNA', asset_type: 'stock', stale: false, last_outcome: 'scored', last_polled_at: at(-3), last_scored_at: at(-3),
            last_success_at: at(-3), consecutive_failures: 0 },
          { symbol: 'SYNC', asset_type: 'crypto', stale: true, last_outcome: 'no data', last_polled_at: at(-200), last_success_at: at(-200),
            consecutive_failures: 0 },
          { symbol: 'SYND', asset_type: 'stock', stale: false, last_outcome: 'error', consecutive_failures: 4, last_error: 'no quote',
            last_error_at: at(-1) },
        ],
      },
      paper_stats: { total_pnl: 123.45, total_trades: 40, wins: 22, losses: 18, win_rate: 0.55, account_id: 'CANARY-ACCT-ID-5555',
        latest_signal: signalRow(0) },
      paper_daily: { days: realDays() },
      paper_trades_open: { trades: [tradeRow(1), tradeRow(2, { symbol: 'SYNC', direction: 'short', entry_time: at(-60), strategy_id: 9 }),
        tradeRow(5, { symbol: 'SYNOLD', entry_time: at(-60 * 24 * 3 - 5) })] },
      paper_trades: { trades: [
        tradeRow(3, { symbol: 'SYNB', status: 'closed', exit_price: 48, exit_time: at(-300), exit_reason: 'tp1', result_usd: 5.5, result_pct: 12.9 }),
        tradeRow(4, { symbol: 'SYNE', direction: 'short', status: 'closed', exit_price: 44, exit_time: at(-200), exit_reason: 'stop', result_usd: -2.25, result_pct: -4.5 }),
      ] },
      paper_signals: { signals: [signalRow(1), signalRow(2, { symbol: 'SYNB', signal: 'sell', composite: -0.4, is_choppy: true })] },
      sentiment_latest: { fg_value: 61, fg_label: 'Greed', market_bias: 'bullish', vix: 17.5, vix_label: 'low', btc_momentum: 0.012,
        spy_momentum: -0.004, timestamp: at(-4) },
      broker_portfolio: {
        account: { buying_power: 50, portfolio_value: 1250, status: 'active', timestamp: at(-2), id: 'CANARY-ACCT-ID-5555',
          account_number: '123456789012' },
        fetched_at: at(-2),
        holdings: [{ asset: 'SYNB', quantity: 1.5, value: 150, id: 'CANARY-ID-99887766', account_number: 'CANARY-ACCT-12345678' },
                   { asset: 'SYNE', quantity: 10, value: 1000, id: 'CANARY-ID-11223344' }],
      },
    },
  };
}

module.exports = { GEN, EVIL, days, snap, legacy, tradeRow, signalRow, at, dayPnl };
