import { useEffect, useState } from 'react';
import { longtermChecklistApi } from '../services/api';
import { Landmark, RefreshCw, Loader2, Info } from 'lucide-react';

interface Cohort {
  cohort: string; stocks: number; top_band: number; status: string; days_held: number;
  top_avg_excess: number | null; rest_avg_excess: number | null;
}
interface Pick { symbol: string; probability: number; status: string; entry_price: number | null; excess_pct: number | null; days_held: number | null }
interface Port { top_minus_all: number; months_top_beat_all_pct: number; top_minus_all_ci95: [number, number] }
interface Card {
  verdict: string; validation: Port | null; test: Port | null; cohorts: Cohort[];
  latest_cohort: string | null; latest_top_band: Pick[]; finished_cohorts: number;
  top_beat_rest_pct: number | null; note: string;
}

const pct = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`);
const col = (v: number | null | undefined) => (v === null || v === undefined ? 'text-muted-foreground' : v > 0 ? 'text-emerald-500' : v < 0 ? 'text-rose-500' : '');

export function LongTermForwardView() {
  const [data, setData] = useState<Card | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    try { const r = await longtermChecklistApi.getScorecard(); setData(r.data); setError(null); }
    catch (e: any) { setError(e?.response?.data?.detail || 'Could not load the long-term forward test.'); }
    finally { setLoading(false); }
  };
  const run = async () => { setBusy(true); try { await longtermChecklistApi.run(); await load(); } finally { setBusy(false); } };
  useEffect(() => { load(); }, []);

  if (loading) return <div className="flex justify-center py-20"><Loader2 className="h-6 w-6 animate-spin text-primary" /></div>;
  if (error || !data) return <div className="py-20 text-center text-sm text-rose-500">{error}</div>;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-black flex items-center gap-2"><Landmark className="h-5 w-5 text-primary" /> Long-term checklist: monthly cohorts</h2>
          <p className="text-xs text-muted-foreground mt-1 max-w-3xl">
            On the first trading day of each month every stock is scored as of the previous month-end, bought at that
            day's open and held 126 trading days (~6 months). Result = stock return minus Nifty, minus 0.25% costs.
            Each month's top band is compared with the other stocks scored that same month. No orders are placed.
          </p>
        </div>
        <button onClick={run} disabled={busy}
          className="px-4 py-2 rounded-lg text-xs font-black tracking-widest uppercase flex items-center gap-2 bg-muted border border-border disabled:opacity-50">
          {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />} Update now
        </button>
      </div>

      <div className="grid md:grid-cols-3 gap-3">
        {[['Validation 2020-22', data.validation], ['Test 2023-26', data.test]].map(([t, p]: any) => (
          <div key={t} className="bg-card border border-border rounded-xl p-4">
            <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground">{t}: top fifth by rank vs same-month average</div>
            <div className={`mt-1 text-2xl font-black ${col(p?.top_minus_all)}`}>{p ? `${p.top_minus_all >= 0 ? '+' : ''}${p.top_minus_all}pp` : '—'}</div>
            <div className="text-xs text-muted-foreground">{p ? `per 6 months · won ${p.months_top_beat_all_pct}% of months · range ${p.top_minus_all_ci95[0]} to ${p.top_minus_all_ci95[1]}` : ''}</div>
          </div>
        ))}
        <div className="bg-card border border-border rounded-xl p-4">
          <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground">Live: finished cohorts</div>
          <div className="mt-1 text-2xl font-black">{data.finished_cohorts}</div>
          <div className="text-xs text-muted-foreground">
            {data.top_beat_rest_pct === null ? 'First result about 7 months after tracking starts' : `top band beat the rest in ${data.top_beat_rest_pct}% of them`}
          </div>
        </div>
      </div>
      <div className="flex gap-2 text-[11px] text-muted-foreground"><Info className="h-3.5 w-3.5 shrink-0 mt-0.5" />{data.verdict} {data.note}</div>

      <div className="bg-card border border-border rounded-xl p-4">
        <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground mb-3">Cohorts</div>
        {data.cohorts.length === 0 ? (
          <div className="py-6 text-center text-sm text-muted-foreground">No cohort yet. The first one is logged after the next close.</div>
        ) : (
          <table className="w-full text-xs">
            <thead className="text-muted-foreground"><tr className="text-left">
              <th className="py-1 font-semibold">Month</th><th className="py-1 font-semibold text-right">Stocks</th>
              <th className="py-1 font-semibold text-right">Top band</th><th className="py-1 font-semibold">Status</th>
              <th className="py-1 font-semibold text-right">Day</th><th className="py-1 font-semibold text-right">Top band vs Nifty</th>
              <th className="py-1 font-semibold text-right">Rest vs Nifty</th></tr></thead>
            <tbody>
              {data.cohorts.map(c => (
                <tr key={c.cohort} className="border-t border-border">
                  <td className="py-1.5 font-bold">{c.cohort}</td><td className="py-1.5 text-right">{c.stocks}</td>
                  <td className="py-1.5 text-right">{c.top_band}</td><td className="py-1.5">{c.status}</td>
                  <td className="py-1.5 text-right">{c.days_held}/126</td>
                  <td className={`py-1.5 text-right font-bold ${col(c.top_avg_excess)}`}>{pct(c.top_avg_excess)}</td>
                  <td className={`py-1.5 text-right ${col(c.rest_avg_excess)}`}>{pct(c.rest_avg_excess)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {data.latest_top_band.length > 0 && (
        <div className="bg-card border border-border rounded-xl p-4">
          <div className="text-[10px] font-black tracking-widest uppercase text-muted-foreground mb-3">Top band in cohort {data.latest_cohort}</div>
          <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-2">
            {data.latest_top_band.map(p => (
              <div key={p.symbol} className="rounded-lg border border-border p-2">
                <div className="font-bold text-xs">{p.symbol.replace('.NS', '')}</div>
                <div className="text-[10px] text-muted-foreground">{(p.probability * 100).toFixed(1)}% · {p.entry_price ? `₹${p.entry_price}` : 'pending'}</div>
                <div className={`text-xs font-bold ${col(p.excess_pct)}`}>{pct(p.excess_pct)} vs Nifty</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
