import type { KpiCardItem } from "../types/dashboard";

interface KpiCardProps {
  item: KpiCardItem;
}

export function KpiCard({ item }: KpiCardProps) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-indigo-200">
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
          {item.title}
        </p>
        <span className="inline-flex shrink-0 items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[10px] font-semibold tracking-wider text-indigo-700 uppercase">
          Demo Data
        </span>
      </div>

      <p className="mt-3 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">
        {item.value}
      </p>

      <div className="mt-2 flex items-center justify-between gap-2 text-xs">
        <span className="text-slate-600">{item.subtitle}</span>
        <span className="font-medium text-indigo-600">{item.trendLabel}</span>
      </div>
    </div>
  );
}
