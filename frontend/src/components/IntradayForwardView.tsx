import { useEffect, useState } from 'react';
import { intradayChecklistApi } from '../services/api';
import { Zap, RefreshCw, Loader2, Info, Radar } from 'lucide-react';
import { StatTile, fmtR, rColor, statusStyle } from './ForwardTestView';

interface Stats { n: number; profitable_pct?: number; avg_R?: number; total_R?: number; ci95?: [number, number] | null }
interface Reason { text: string; impact: number; type: string }
interface LiveEvent {
  symbol: string; side: 'LONG' | 'SHORT'; signal_bar: string; signal_close: number; stop: number;
  probability: number; band: number; n_bands: number; is_signal: boolean; fresh: boolean; reasons: Reason[];
}
interface Trade {
  id: string; symbol: string; trade_date: string; side: string; signal_bar: string; signal_close: number;
  stop: number; probability: number; is_signal: number; band: number | null; n_bands: number | null;
  status: string; skip_reason: string | null; entry_price: number | null; target: number | null;
  exit_price: number | null; exit_bar: string | null; exit_reason: string | null; r_multiple: number | null;
  unrealized_r: number | null;
}
interface Card {
  backtest_period: string | null; signal_threshold: number;
  signals_backtest: { n: number; avg_R: number; profitable_pct: number; ci95: [number, number] } | null;
  tracking_since: string | null; counts: Record<string, number>; signals: Stats; others: Stats;
  bands: { band: number; live: Stats; backtest: { avg_R: number | null; profitable_pct: number | null } }[];
  note: string; last_scan: { time: string; events: LiveEvent[] } | null; trades: Trade[];
}

export function IntradayForwardView() {
  const [data, setData] = useState<Card | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<'' | 'scan' | 'update'>('');
  const [error, setError] = useState<string | null>(null);
  const [onlySignals, setOnlySignals] = useState(false);

  const load = async () => {
    try {
      const res = await intradayChecklistApi.getScorecard();
      setData(res.data); setError(null);
    } catch (e: any) {
      setError(e?.response?.data?.detail || 'Could not load the intraday forward test.');
    } finally { setLoading(false); }
  };
  const run = async (what: 'scan' | 'update') => {
    setBusy(what);
    try { await (what === 'scan' ? intradayChecklistApi.scan() : intradayChecklistApi.update()); await load(); }
    finally { setBusy(''); }
  };
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, []);

  if (loading) return <div className="flex justify-center py-20"><Loader2 className="h-6 w-6 animate-spin text-primary" /></div>;
  if (error || !data) return <div className="py-20 text-center text-sm text-rose-500">{error}</div>;

  const events = (data.last_scan?.events || []).filter(e => !onlySignals || e.is_signal);
  const trades = data.trades.filter(t => !onlySignals || t.is_signal);
  const sb = data.signals_backtest;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-black flex items-center gap-2"><Zap className="h-5 w-5 text-primary" /> Intraday checklist: opening-range breakouts</h2>
          <p className="text-xs text-muted-foreground mt-1 max-w-3xl">
            Scans every 15 minutes from 10:01 to 13:46. An event is the first 15-minute close beyond the 9:15-9:45 range,
            on the VWAP side of the trade. Plan as tested: enter at the next bar's open, stop at the range midpoint
            (0.5-1.5 x 15-min ATR), target 2R, otherwise flat at 3:15. 0.15% costs. No orders are placed.
            {data.tracking_since && <> Tracking since {data.tracking_since}.</>}
          </p>
        </div>
        <div className="flex gap-2">
          <button onClick={() => run('scan')} disabled={!!busy}
            className="px-4 py-2 rounded-lg text-xs font-black tracking-widest uppercase flex items-center gap-2 bg-primary text-primary-foreground disabled:opacity-50">
            {busy === 'scan' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Radar className="h-3 w-3" />} Scan now
          </button>
          <button onClick={() => run('update')} disabled={!!busy}
            className="px-4 py-2 rounded-lg text-xs font-black tracking-widest uppercase flex items-center gap-2 bg-muted border border-border disabled:opacity-50">
            {busy === 'update' ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />} Update
          </button>
        </div>
      </div>

      <div className="grid md:grid-cols-2 gap-3">
        <StatTile title={`Signals (probability >= ${(data.signal_threshold * 100).toFixed(1)}%)`} s={data.signals}
          hint={sb ? `Backtest ${data.backtest_period}: ${fmtR(sb.avg_R)} avg over ${sb.n} trades, ${sb.profitable_pct}% profitable (mostly 2024; 2025-26 flat)` : undefined} />
        <StatTile title="All other events" s={data.others} />
      </div>

      <div className="bg-card border border-border rounded-xl p-4">
        <div className="flex items-center justify-between mb-3">
          <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground">
            Today's events {data.last_scan ? `(last scan ${data.last_scan.time})` : '(no scan yet today)'}
          </div>
          <label className="text-[11px] text-muted-foreground flex items-center gap-1.5 cursor-pointer">
            <input type="checkbox" checked={onlySignals} onChange={e => setOnlySignals(e.target.checked)} /> signals only
          </label>
        </div>
        {events.length === 0 ? (
          <div className="py-6 text-center text-sm text-muted-foreground">No events yet. They appear after 10:00 on trading days.</div>
        ) : (
          <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
            {events.slice(0, 30).map(e => (
              <div key={e.symbol + e.side} className={`rounded-lg border p-3 ${e.is_signal ? 'border-emerald-500/50 bg-emerald-500/5' : 'border-border'}`}>
                <div className="flex items-center justify-between">
                  <div className="font-black">{e.symbol.replace('.NS', '')}
                    <span className={`ml-2 text-[10px] px-1.5 py-0.5 rounded ${e.side === 'LONG' ? 'bg-emerald-500/10 text-emerald-600' : 'bg-rose-500/10 text-rose-600'}`}>{e.side}</span>
                    {e.is_signal && <span className="ml-1 text-[10px] px-1.5 py-0.5 rounded bg-primary text-primary-foreground">SIGNAL</span>}
                  </div>
                  <div className="text-right">
                    <div className="font-black">{(e.probability * 100).toFixed(1)}%</div>
                    <div className="text-[10px] text-muted-foreground">band {e.band}/{e.n_bands}</div>
                  </div>
                </div>
                <div className="mt-1 text-[11px] text-muted-foreground">
                  {e.signal_bar} bar closed ₹{e.signal_close} · stop ₹{e.stop}
                  {e.fresh ? <span className="ml-1 text-amber-600 font-bold">· entry is the next bar's open</span> : ' · entry bar has passed'}
                </div>
                <ul className="mt-2 space-y-0.5">
                  {e.reasons.slice(0, 3).map((r, i) => (
                    <li key={i} className={`text-[11px] ${r.impact > 0 ? 'text-emerald-600' : 'text-rose-600'}`}>{r.impact > 0 ? '+' : '−'} {r.text}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="bg-card border border-border rounded-xl p-4">
        <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground mb-3">Live vs backtest, by probability band</div>
        <table className="w-full text-xs">
          <thead className="text-muted-foreground"><tr className="text-left">
            <th className="py-1 font-semibold">Band</th><th className="py-1 font-semibold text-right">Live closed</th>
            <th className="py-1 font-semibold text-right">Live avg</th><th className="py-1 font-semibold text-right">Backtest profitable</th>
            <th className="py-1 font-semibold text-right">Backtest avg</th></tr></thead>
          <tbody>
            {data.bands.map(b => (
              <tr key={b.band} className="border-t border-border">
                <td className="py-1.5 font-bold">{b.band}{b.band === data.bands.length ? ' (top)' : b.band === 1 ? ' (lowest)' : ''}</td>
                <td className="py-1.5 text-right">{b.live.n}</td>
                <td className={`py-1.5 text-right font-bold ${rColor(b.live.avg_R)}`}>{b.live.n ? fmtR(b.live.avg_R) : '—'}</td>
                <td className="py-1.5 text-right text-muted-foreground">{b.backtest.profitable_pct ?? '—'}%</td>
                <td className={`py-1.5 text-right ${rColor(b.backtest.avg_R)}`}>{fmtR(b.backtest.avg_R)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-3 flex gap-2 text-[11px] text-muted-foreground"><Info className="h-3.5 w-3.5 shrink-0 mt-0.5" />{data.note}</div>
      </div>

      <div className="bg-card border border-border rounded-xl p-4">
        <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground mb-3">Tracked events</div>
        {trades.length === 0 ? (
          <div className="py-6 text-center text-sm text-muted-foreground">Nothing tracked yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-muted-foreground"><tr className="text-left">
                <th className="py-1 font-semibold">Stock</th><th className="py-1 font-semibold">Date / bar</th>
                <th className="py-1 font-semibold text-right">Prob.</th><th className="py-1 font-semibold">Status</th>
                <th className="py-1 font-semibold text-right">Entry</th><th className="py-1 font-semibold text-right">Stop</th>
                <th className="py-1 font-semibold text-right">Target</th><th className="py-1 font-semibold text-right">Result</th></tr></thead>
              <tbody>
                {trades.slice(0, 300).map(t => (
                  <tr key={t.id} className="border-t border-border align-top">
                    <td className="py-1.5"><span className="font-bold">{t.symbol.replace('.NS', '')}</span>
                      <span className={`ml-1 text-[10px] ${t.side === 'LONG' ? 'text-emerald-600' : 'text-rose-600'}`}>{t.side}</span>
                      {t.is_signal ? <span className="ml-1 text-[10px] font-black text-primary">SIGNAL</span> : null}</td>
                    <td className="py-1.5">{t.trade_date} {t.signal_bar}</td>
                    <td className="py-1.5 text-right">{(t.probability * 100).toFixed(1)}%</td>
                    <td className="py-1.5"><span className={`px-2 py-0.5 rounded text-[10px] font-black ${statusStyle[t.status]}`}>{t.status}</span>
                      {t.skip_reason && <div className="text-[10px] text-muted-foreground mt-0.5 max-w-[220px]">{t.skip_reason}</div>}
                      {t.exit_reason && <div className="text-[10px] text-muted-foreground mt-0.5">{t.exit_reason} {t.exit_bar} @ ₹{t.exit_price}</div>}</td>
                    <td className="py-1.5 text-right">{t.entry_price && t.status !== 'SKIPPED' ? `₹${t.entry_price}` : '—'}</td>
                    <td className="py-1.5 text-right">₹{t.stop}</td>
                    <td className="py-1.5 text-right">{t.target ? `₹${t.target}` : '—'}</td>
                    <td className={`py-1.5 text-right font-bold ${rColor(t.status === 'CLOSED' ? t.r_multiple : t.unrealized_r)}`}>
                      {t.status === 'CLOSED' ? fmtR(t.r_multiple) : t.status === 'OPEN' ? fmtR(t.unrealized_r) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
