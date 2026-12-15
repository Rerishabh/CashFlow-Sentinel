import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowRight, Info } from "lucide-react";
import { fetchIntelligenceResults } from "../services/intelligenceService";
import type { DetectionResult, SeverityLevel } from "../types/intelligence";

export type CategorySectionId =
  | "duplicate-payments"
  | "overpayments"
  | "invoice-disputes"
  | "credit-notes";

interface CategoryMeta {
  title: string;
  description: string;
  ruleCode: string | null;
  emptyTitle: string;
  emptyMessage: string;
}

const PAGE_SIZE = 100;

const CATEGORY_META: Record<CategorySectionId, CategoryMeta> = {
  "duplicate-payments": {
    title: "Duplicate Payments",
    description:
      "Active duplicate payment-reference and suspicious collision findings from the Intelligence Engine.",
    ruleCode: "RULE_1_DUPLICATE_PAYMENT",
    emptyTitle: "No active duplicate payment findings",
    emptyMessage:
      "Run an Intelligence Engine scan to evaluate recent payments for duplicate references or matching collisions.",
  },
  overpayments: {
    title: "Overpayments",
    description:
      "Invoices where completed payments exceed invoice totals after accounting for refunds and reversals.",
    ruleCode: "RULE_2_OVERPAYMENT",
    emptyTitle: "No active overpayment findings",
    emptyMessage:
      "Run an Intelligence Engine scan to evaluate invoices for excess completed payment amounts.",
  },
  "invoice-disputes": {
    title: "Invoice Disputes",
    description:
      "Dedicated category view for invoice dispute intelligence findings.",
    ruleCode: null,
    emptyTitle: "No standalone detection rule configured",
    emptyMessage:
      "No standalone Intelligence Engine detection rule is currently configured for Invoice Disputes. Dispute-backed credit-note opportunities are evaluated in the Intelligence Engine and Credit Notes views.",
  },
  "credit-notes": {
    title: "Credit Notes",
    description:
      "Open dispute-backed credit-note opportunities identified by the Intelligence Engine.",
    ruleCode: "RULE_6_CREDIT_NOTE_OPPORTUNITY",
    emptyTitle: "No active credit-note opportunity findings",
    emptyMessage:
      "Run an Intelligence Engine scan to evaluate open disputes for credit-note opportunities.",
  },
};

const SEVERITY_BADGE_CLASSES: Record<SeverityLevel, string> = {
  critical: "border-rose-300 bg-rose-50 text-rose-800",
  high: "border-amber-300 bg-amber-50 text-amber-800",
  medium: "border-blue-200 bg-blue-50 text-blue-700",
  low: "border-slate-200 bg-slate-100 text-slate-700",
};

const INR_FORMATTER = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function formatInrFromPaiseBigInt(paise: bigint): string {
  const maxSafe = BigInt(Number.MAX_SAFE_INTEGER);
  const minSafe = BigInt(Number.MIN_SAFE_INTEGER);
  if (paise <= maxSafe && paise >= minSafe) {
    return INR_FORMATTER.format(Number(paise) / 100);
  }
  const sign = paise < 0n ? "-" : "";
  const absPaise = paise < 0n ? -paise : paise;
  const wholeRupees = (absPaise / 100n).toString();
  const remPaise = (absPaise % 100n).toString().padStart(2, "0");
  return `${sign}\u20B9${wholeRupees}.${remPaise} (exact)`;
}

function formatInrFromPaise(paise: number): string {
  if (!Number.isSafeInteger(paise)) {
    return "Invalid amount";
  }
  return INR_FORMATTER.format(paise / 100);
}

function validatePageResponse(
  data: {
    items: DetectionResult[];
    total: number;
    page: number;
    page_size: number;
    total_pages: number;
  },
  expectedPage: number,
): void {
  if (
    !Array.isArray(data.items) ||
    !Number.isInteger(data.total) ||
    data.total < 0 ||
    !Number.isInteger(data.total_pages) ||
    data.total_pages < 0 ||
    !Number.isInteger(data.page) ||
    !Number.isInteger(data.page_size)
  ) {
    throw new Error("Invalid pagination metadata received from Intelligence Engine.");
  }
  if (data.page !== expectedPage) {
    throw new Error(
      `Invalid pagination metadata: expected page ${expectedPage}, got ${data.page}.`,
    );
  }
  if (data.page_size !== PAGE_SIZE) {
    throw new Error(
      `Invalid pagination metadata: expected page_size ${PAGE_SIZE}, got ${data.page_size}.`,
    );
  }
  if (data.total === 0) {
    if (data.items.length !== 0 || (data.total_pages !== 0 && data.total_pages !== 1)) {
      throw new Error(
        "Invalid pagination metadata: total=0 requires empty items and total_pages 0 or 1.",
      );
    }
    return;
  }

  const expectedTotalPages = Math.ceil(data.total / data.page_size);
  if (data.total_pages !== expectedTotalPages) {
    throw new Error(
      `Invalid pagination metadata: expected total_pages ${expectedTotalPages}, got ${data.total_pages}.`,
    );
  }
  if (expectedPage < 1 || expectedPage > data.total_pages) {
    throw new Error(
      `Invalid pagination metadata: page ${expectedPage} out of range 1..${data.total_pages}.`,
    );
  }
  if (data.items.length === 0) {
    throw new Error("Invalid pagination metadata: total > 0 with empty page items.");
  }
}

interface CategoryFindingsPageProps {
  categoryId: CategorySectionId;
  onOpenIntelligence: () => void;
}

export function CategoryFindingsPage({
  categoryId,
  onOpenIntelligence,
}: CategoryFindingsPageProps) {
  const meta = CATEGORY_META[categoryId];
  const [results, setResults] = useState<DetectionResult[]>([]);
  const [totalCount, setTotalCount] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(meta.ruleCode !== null);
  const [error, setError] = useState<string | null>(null);
  const activeRequestIdRef = useRef<number>(0);

  const loadCategoryResults = useCallback(
    async (ruleCode: string, requestId: number, signal?: AbortSignal) => {
      const isCurrent = () =>
        !signal?.aborted && activeRequestIdRef.current === requestId;

      try {
        const firstPage = await fetchIntelligenceResults(
          { page: 1, page_size: PAGE_SIZE, rule_code: ruleCode },
          signal,
        );
        if (!isCurrent()) {
          return;
        }
        validatePageResponse(firstPage, 1);

        const deduped = new Map<string, DetectionResult>();
        for (const item of firstPage.items) {
          deduped.set(item.detection_id, item);
        }

        for (let page = 2; page <= firstPage.total_pages; page += 1) {
          const nextPage = await fetchIntelligenceResults(
            { page, page_size: PAGE_SIZE, rule_code: ruleCode },
            signal,
          );
          if (!isCurrent()) {
            return;
          }
          validatePageResponse(nextPage, page);
          for (const item of nextPage.items) {
            deduped.set(item.detection_id, item);
          }
        }

        if (!isCurrent()) {
          return;
        }
        setResults(Array.from(deduped.values()));
        setTotalCount(firstPage.total);
      } catch (err) {
        if (
          !isCurrent() ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return;
        }
        setResults([]);
        setTotalCount(0);
        setError(err instanceof Error ? err.message : "Failed to load category findings");
      } finally {
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    const requestId = ++activeRequestIdRef.current;
    setResults([]);
    setTotalCount(0);
    setError(null);

    if (!meta.ruleCode) {
      setLoading(false);
      return;
    }

    setLoading(true);
    const controller = new AbortController();
    void loadCategoryResults(meta.ruleCode, requestId, controller.signal);
    return () => controller.abort();
  }, [categoryId, meta.ruleCode, loadCategoryResults]);

  let totalExposurePaise = 0n;
  let invalidAmountDetected = false;
  for (const item of results) {
    if (!Number.isSafeInteger(item.detected_amount_paise)) {
      invalidAmountDetected = true;
      break;
    }
    totalExposurePaise += BigInt(item.detected_amount_paise);
  }

  const severityCounts = results.reduce<Record<SeverityLevel, number>>(
    (acc, item) => {
      if (item.severity in acc) {
        acc[item.severity] += 1;
      }
      return acc;
    },
    { critical: 0, high: 0, medium: 0, low: 0 },
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">{meta.title}</h2>
          <p className="mt-1 text-sm text-slate-600">{meta.description}</p>
        </div>
        <button
          type="button"
          onClick={onOpenIntelligence}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50"
        >
          <span>Open Intelligence Engine</span>
          <ArrowRight className="h-4 w-4" />
        </button>
      </div>

      {meta.ruleCode === null ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-slate-100 text-slate-600">
            <Info className="h-5 w-5" />
          </div>
          <h3 className="mt-4 text-base font-semibold text-slate-900">{meta.emptyTitle}</h3>
          <p className="mx-auto mt-2 max-w-xl text-sm text-slate-600">{meta.emptyMessage}</p>
          <button
            type="button"
            onClick={onOpenIntelligence}
            className="mt-5 inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700"
          >
            <span>Go to Intelligence Engine</span>
            <ArrowRight className="h-4 w-4" />
          </button>
        </div>
      ) : (
        <>
          {error && (
            <div className="flex items-start gap-2.5 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Matching Findings
              </p>
              <p className="mt-2 text-2xl font-semibold text-slate-900">{totalCount}</p>
              <p className="mt-1 text-xs text-slate-500">Rule: {meta.ruleCode}</p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Total Exposure
              </p>
              <p className="mt-2 text-2xl font-semibold text-slate-900">
                {invalidAmountDetected
                  ? "Invalid amount"
                  : formatInrFromPaiseBigInt(totalExposurePaise)}
              </p>
              <p className="mt-1 text-xs text-slate-500">Integer paise INR aggregation</p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Severity Breakdown
              </p>
              <div className="mt-2 flex flex-wrap gap-2 text-xs">
                <span className="rounded-md border border-rose-200 bg-rose-50 px-2 py-0.5 font-medium text-rose-800">
                  Critical: {severityCounts.critical}
                </span>
                <span className="rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 font-medium text-amber-800">
                  High: {severityCounts.high}
                </span>
                <span className="rounded-md border border-blue-200 bg-blue-50 px-2 py-0.5 font-medium text-blue-700">
                  Medium: {severityCounts.medium}
                </span>
                <span className="rounded-md border border-slate-200 bg-slate-100 px-2 py-0.5 font-medium text-slate-700">
                  Low: {severityCounts.low}
                </span>
              </div>
            </div>
          </div>

          {loading ? (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-xs">
              Loading {meta.title.toLowerCase()} findings...
            </div>
          ) : results.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
              <h3 className="text-base font-semibold text-slate-900">{meta.emptyTitle}</h3>
              <p className="mx-auto mt-2 max-w-xl text-sm text-slate-600">{meta.emptyMessage}</p>
            </div>
          ) : (
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th className="px-4 py-3">Detection ID</th>
                      <th className="px-4 py-3">Invoice / Case</th>
                      <th className="px-4 py-3">Severity</th>
                      <th className="px-4 py-3">Finding</th>
                      <th className="px-4 py-3">Amount</th>
                      <th className="px-4 py-3">Recommended Action</th>
                      <th className="px-4 py-3">Evidence</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {results.map((item) => (
                      <tr key={item.detection_id} className="align-top hover:bg-slate-50">
                        <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-700">
                          {item.detection_id}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-700">
                          <div>{item.invoice_reference ?? "-"}</div>
                          <div className="text-slate-400">{item.case_reference ?? "-"}</div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-3">
                          <span
                            className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium capitalize ${
                              SEVERITY_BADGE_CLASSES[item.severity]
                            }`}
                          >
                            {item.severity}
                          </span>
                        </td>
                        <td className="max-w-xs px-4 py-3">
                          <div className="font-medium text-slate-900">{item.title}</div>
                          <div className="mt-0.5 text-xs text-slate-600">{item.description}</div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 font-medium text-slate-900">
                          {formatInrFromPaise(item.detected_amount_paise)}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-700">
                          {item.recommended_action}
                        </td>
                        <td className="px-4 py-3 text-xs text-slate-600">
                          {item.evidence_references.length > 0
                            ? item.evidence_references.join(", ")
                            : "-"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
