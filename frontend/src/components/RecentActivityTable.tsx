import type { DemoActivityItem } from "../types/dashboard";

interface RecentActivityTableProps {
  items: DemoActivityItem[];
}

const categoryStyles: Record<DemoActivityItem["category"], string> = {
  "Duplicate Payment": "bg-rose-50 text-rose-700 border-rose-200",
  Overpayment: "bg-amber-50 text-amber-700 border-amber-200",
  "Invoice Dispute": "bg-blue-50 text-blue-700 border-blue-200",
  "Credit Note": "bg-indigo-50 text-indigo-700 border-indigo-200",
};

export function RecentActivityTable({ items }: RecentActivityTableProps) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold text-slate-900">
              Recent Financial Operations Activity
            </h2>
            <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[10px] font-semibold tracking-wider text-indigo-700 uppercase">
              Demo Data Only
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Sample records illustrating future Zia recommendations and Finance approval workflows.
            No live Zoho Books data is connected.
          </p>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
          <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-5 py-3">
                Reference
              </th>
              <th scope="col" className="px-5 py-3">
                Category
              </th>
              <th scope="col" className="px-5 py-3">
                Vendor / Counterparty
              </th>
              <th scope="col" className="px-5 py-3 text-right">
                Amount
              </th>
              <th scope="col" className="px-5 py-3">
                Workflow State
              </th>
              <th scope="col" className="px-5 py-3">
                Timestamp
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 bg-white">
            {items.map((item) => (
              <tr key={item.id} className="transition hover:bg-blue-50/30">
                <td className="px-5 py-3.5 font-mono text-xs font-medium text-slate-900">
                  {item.reference}
                </td>
                <td className="px-5 py-3.5">
                  <span
                    className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${categoryStyles[item.category]}`}
                  >
                    {item.category}
                  </span>
                </td>
                <td className="px-5 py-3.5 font-medium text-slate-800">{item.vendor}</td>
                <td className="px-5 py-3.5 text-right font-semibold text-slate-900 tabular-nums">
                  {item.amount}
                </td>
                <td className="px-5 py-3.5 text-xs text-slate-600">{item.stageStatus}</td>
                <td className="px-5 py-3.5 text-xs text-slate-500 tabular-nums">
                  {item.timestamp}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
