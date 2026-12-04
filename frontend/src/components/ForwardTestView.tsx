import { useEffect, useState } from 'react';
import { forwardTestApi } from '../services/api';
import { FlaskConical, RefreshCw, Loader2, Info } from 'lucide-react';
import { IntradayForwardView } from './IntradayForwardView';
import { LongTermForwardView } from './LongTermForwardView';

interface Stats {
  n: number;
  profitable_pct?: number;
  avg_R?: number;
  total_R?: number;
  ci95?: [number, number] | null;
  profit_factor?: number | null;
}

interface BandRow {
  band: number;
  live: Stats;
  backtest: { n: number | null; avg_R: number | null; profitable_pct: number | null };
}

interface Trade {
  id: string;
  symbol: string;
  sector: string | null;
  signal_date: string;
  signal_close: number;
  stop: number;
  probability: number;
  band: number;
  n_bands: number;
  status: 'PENDING' | 'OPEN' | 'CLOSED' | 'SKIPPED';
  skip_reason: string | null;
  entry_date: string | null;
  entry_price: number | null;
  target: number | null;
  exit_date: string | null;
  exit_price: number | null;
  exit_reason: string | null;
  r_multiple: number | null;
  days_held: number | null;
  last_price: number | null;
  unrealized_r: number | null;
}

interface Scorecard {
  model_version: string | null;
  backtest_period: string | null;
  tracking_since: string | null;
  counts: Record<string, number>;
  top_band: Stats;
  lower_bands: Stats;
  bands: BandRow[];
  note: string;
  trades: Trade[];
}

export const fmtR = (r: number | null | undefined) =>
  r === null || r === undefined ? '—' : `${r >= 0 ? '+' : ''}${r.toFixed(2)}R`;
export const rColor = (r: number | null | undefined) =>
  r === null || r === undefined ? 'text-muted-foreground' : r > 0 ? 'text-emerald-500' : r < 0 ? 'text-rose-500' : 'text-foreground';

export const statusStyle: Record<string, string> = {
  PENDING: 'bg-amber-500/10 text-amber-600',
  OPEN: 'bg-sky-500/10 text-sky-600',
  CLOSED: 'bg-muted text-foreground',
  SKIPPED: 'bg-muted text-muted-foreground',
};

export function StatTile({ title, s, hint }: { title: string; s: Stats; hint?: string }) {
  return (
    <div className="bg-card border border-border rounded-xl p-4">
      <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground">{title}</div>
      {s.n === 0 ? (
        <div className="mt-2 text-sm text-muted-foreground">No closed trades yet</div>
      ) : (
        <>
          <div className={`mt-1 text-2xl font-black ${rColor(s.avg_R)}`}>{fmtR(s.avg_R)} <span className="text-xs font-semibold text-muted-foreground">avg / trade</span></div>
          <div className="mt-1 text-xs text-muted-foreground">
            {s.n} closed · {s.profitable_pct}% profitable · total {fmtR(s.total_R)}
            {s.ci95 && <> · 95% range {fmtR(s.ci95[0])} to {fmtR(s.ci95[1])}</>}
          </div>
        </>
      )}
      {hint && <div className="mt-2 text-[11px] text-muted-foreground">{hint}</div>}
    </div>
  );
}

function SwingForwardView() {
  const [data, setData] = useState<Scorecard | null>(null);
  const [loading, setLoading] = useState(true);
  const [updating, setUpdating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<'ALL' | 'TOP' | 'OPEN' | 'CLOSED'>('ALL');

  const load = async () => {
    try {
      const res = await forwardTestApi.getScorecard();
      setData(res.data);
      setError(null);
    } catch (e: any) {
      setError(e?.response?.data?.detail || 'Could not load the forward test.');
    } finally {
      setLoading(false);
    }
  };

  const refresh = async () => {
    setUpdating(true);
    try {
      await forwardTestApi.update();
      await load();
    } finally {
      setUpdating(false);
    }
  };

  useEffect(() => { load(); }, []);

  if (loading) {
    return <div className="flex justify-center py-20"><Loader2 className="h-6 w-6 animate-spin text-primary" /></div>;
  }
  if (error || !data) {
    return <div className="py-20 text-center text-sm text-rose-500">{error}</div>;
  }

  const trades = data.trades.filter(t =>
    filter === 'ALL' ? true :
    filter === 'TOP' ? t.band === t.n_bands :
    filter === 'OPEN' ? (t.status === 'OPEN' || t.status === 'PENDING') :
    t.status === 'CLOSED');

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-black flex items-center gap-2"><FlaskConical className="h-5 w-5 text-primary" /> Swing checklist: forward test</h2>
          <p className="text-xs text-muted-foreground mt-1 max-w-3xl">
            Every confirmed end-of-day checklist breakout (all bands) is followed with the exact backtested plan:
            buy at the next open unless it gaps more than 2% up or opens below the stop; exit at the stop, the 2R target,
            or the close of day 20. Includes 0.3% costs. No orders are placed.
            {data.tracking_since && <> Tracking since {data.tracking_since}.</>}
          </p>
        </div>
        <button onClick={refresh} disabled={updating}
          className="px-4 py-2 rounded-lg text-xs font-black tracking-widest uppercase flex items-center gap-2 bg-muted border border-border hover:text-primary disabled:opacity-50">
          {updating ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />} Update now
        </button>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {(['PENDING', 'OPEN', 'CLOSED', 'SKIPPED'] as const).map(k => (
          <div key={k} className="bg-card border border-border rounded-xl p-3">
            <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground">
              {k === 'PENDING' ? 'Waiting for next open' : k === 'SKIPPED' ? 'Skipped at the open' : k}
            </div>
            <div className="text-2xl font-black">{data.counts[k] ?? 0}</div>
          </div>
        ))}
      </div>

      <div className="grid md:grid-cols-2 gap-3">
        <StatTile title="Top band (BUY signals)" s={data.top_band}
          hint={`Backtest ${data.backtest_period ?? ''}: ${fmtR(data.bands[data.bands.length - 1]?.backtest.avg_R)} avg, ${data.bands[data.bands.length - 1]?.backtest.profitable_pct ?? '—'}% profitable`} />
        <StatTile title="Lower bands (HOLD / watch)" s={data.lower_bands} />
      </div>

      <div className="bg-card border border-border rounded-xl p-4">
        <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground mb-3">Live vs backtest, by probability band</div>
        <table className="w-full text-xs">
          <thead className="text-muted-foreground">
            <tr className="text-left">
              <th className="py-1 font-semibold">Band</th>
              <th className="py-1 font-semibold text-right">Live closed</th>
              <th className="py-1 font-semibold text-right">Live profitable</th>
              <th className="py-1 font-semibold text-right">Live avg</th>
              <th className="py-1 font-semibold text-right">Backtest profitable</th>
              <th className="py-1 font-semibold text-right">Backtest avg</th>
            </tr>
          </thead>
          <tbody>
            {data.bands.map(b => (
              <tr key={b.band} className="border-t border-border">
                <td className="py-1.5 font-bold">{b.band}{b.band === data.bands.length ? ' (top)' : b.band === 1 ? ' (lowest)' : ''}</td>
                <td className="py-1.5 text-right">{b.live.n}</td>
                <td className="py-1.5 text-right">{b.live.n ? `${b.live.profitable_pct}%` : '—'}</td>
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
        <div className="flex items-center justify-between mb-3">
          <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground">Tracked breakouts</div>
          <div className="flex gap-1">
            {(['ALL', 'TOP', 'OPEN', 'CLOSED'] as const).map(f => (
              <button key={f} onClick={() => setFilter(f)}
                className={`px-2.5 py-1 rounded-md text-[10px] font-black tracking-widest ${filter === f ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'}`}>
                {f === 'TOP' ? 'TOP BAND' : f === 'OPEN' ? 'ACTIVE' : f}
              </button>
            ))}
          </div>
        </div>
        {trades.length === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            Nothing here yet. Breakouts are logged when a swing scan runs after the 3:30 PM close
            (the scheduled 6:30 PM scan does this).
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-muted-foreground">
                <tr className="text-left">
                  <th className="py-1 font-semibold">Stock</th>
                  <th className="py-1 font-semibold">Signal</th>
                  <th className="py-1 font-semibold text-right">Prob.</th>
                  <th className="py-1 font-semibold">Status</th>
                  <th className="py-1 font-semibold text-right">Entry</th>
                  <th className="py-1 font-semibold text-right">Stop</th>
                  <th className="py-1 font-semibold text-right">Target</th>
                  <th className="py-1 font-semibold text-right">Day</th>
                  <th className="py-1 font-semibold text-right">Result</th>
                </tr>
              </thead>
              <tbody>
                {trades.map(t => (
                  <tr key={t.id} className="border-t border-border align-top">
                    <td className="py-1.5">
                      <div className="font-bold">{t.symbol.replace('.NS', '')}</div>
                      <div className="text-[10px] text-muted-foreground">{t.sector}</div>
                    </td>
                    <td className="py-1.5">{t.signal_date}<div className="text-[10px] text-muted-foreground">close ₹{t.signal_close}</div></td>
                    <td className="py-1.5 text-right">
                      {(t.probability * 100).toFixed(1)}%
                      <div className={`text-[10px] ${t.band === t.n_bands ? 'text-emerald-500 font-bold' : 'text-muted-foreground'}`}>band {t.band}/{t.n_bands}</div>
                    </td>
                    <td className="py-1.5">
                      <span className={`px-2 py-0.5 rounded text-[10px] font-black ${statusStyle[t.status]}`}>{t.status}</span>
                      {t.skip_reason && <div className="text-[10px] text-muted-foreground mt-0.5 max-w-[220px]">{t.skip_reason}</div>}
                      {t.exit_reason && <div className="text-[10px] text-muted-foreground mt-0.5">{t.exit_reason} on {t.exit_date} @ ₹{t.exit_price}</div>}
                    </td>
                    <td className="py-1.5 text-right">{t.entry_price && t.status !== 'SKIPPED' ? `₹${t.entry_price}` : '—'}<div className="text-[10px] text-muted-foreground">{t.status !== 'SKIPPED' ? t.entry_date ?? '' : ''}</div></td>
                    <td className="py-1.5 text-right">₹{t.stop}</td>
                    <td className="py-1.5 text-right">{t.target ? `₹${t.target}` : '—'}</td>
                    <td className="py-1.5 text-right">{t.days_held ? `${t.days_held}/20` : '—'}</td>
                    <td className={`py-1.5 text-right font-bold ${rColor(t.status === 'CLOSED' ? t.r_multiple : t.unrealized_r)}`}>
                      {t.status === 'CLOSED' ? fmtR(t.r_multiple) : t.status === 'OPEN' ? <>{fmtR(t.unrealized_r)}<div className="text-[10px] font-normal text-muted-foreground">open</div></> : '—'}
                    </td>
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

export function ForwardTestView() {
  const [which, setWhich] = useState<'swing' | 'intraday' | 'longterm'>('swing');
  return (
    <div className="space-y-4">
      <div className="flex bg-muted p-1 rounded-xl border border-border w-fit">
        {(['swing', 'intraday', 'longterm'] as const).map(w => (
          <button key={w} onClick={() => setWhich(w)}
            className={`px-5 py-1.5 rounded-lg text-xs font-black tracking-widest uppercase ${which === w ? 'bg-card shadow-sm text-primary' : 'text-muted-foreground'}`}>
            {w === 'longterm' ? 'long-term' : w}
          </button>
        ))}
      </div>
      {which === 'swing' ? <SwingForwardView /> : which === 'intraday' ? <IntradayForwardView /> : <LongTermForwardView />}
    </div>
  );
}
