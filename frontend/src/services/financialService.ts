import { getJson } from "./apiClient";
import type {
  Customer,
  Dispute,
  FinancialCase,
  Invoice,
  PaginatedResponse,
  PaginationParams,
  Payment,
} from "../types/financial";

export function fetchCustomers(
  params?: PaginationParams,
  signal?: AbortSignal,
): Promise<PaginatedResponse<Customer>> {
  return getJson<PaginatedResponse<Customer>>(
    "/api/v1/customers",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchCustomerById(id: number, signal?: AbortSignal): Promise<Customer> {
  return getJson<Customer>(`/api/v1/customers/${id}`, undefined, signal);
}

export function fetchInvoices(
  params?: PaginationParams & { customer_id?: number },
  signal?: AbortSignal,
): Promise<PaginatedResponse<Invoice>> {
  return getJson<PaginatedResponse<Invoice>>(
    "/api/v1/invoices",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchInvoiceById(id: number, signal?: AbortSignal): Promise<Invoice> {
  return getJson<Invoice>(`/api/v1/invoices/${id}`, undefined, signal);
}

export function fetchPayments(
  params?: PaginationParams & { invoice_id?: number },
  signal?: AbortSignal,
): Promise<PaginatedResponse<Payment>> {
  return getJson<PaginatedResponse<Payment>>(
    "/api/v1/payments",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchPaymentById(id: number, signal?: AbortSignal): Promise<Payment> {
  return getJson<Payment>(`/api/v1/payments/${id}`, undefined, signal);
}

export function fetchDisputes(
  params?: PaginationParams & { invoice_id?: number },
  signal?: AbortSignal,
): Promise<PaginatedResponse<Dispute>> {
  return getJson<PaginatedResponse<Dispute>>(
    "/api/v1/disputes",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchDisputeById(id: number, signal?: AbortSignal): Promise<Dispute> {
  return getJson<Dispute>(`/api/v1/disputes/${id}`, undefined, signal);
}

export function fetchFinancialCases(
  params?: PaginationParams & { priority?: string },
  signal?: AbortSignal,
): Promise<PaginatedResponse<FinancialCase>> {
  return getJson<PaginatedResponse<FinancialCase>>(
    "/api/v1/cases",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchFinancialCaseById(id: number, signal?: AbortSignal): Promise<FinancialCase> {
  return getJson<FinancialCase>(`/api/v1/cases/${id}`, undefined, signal);
}
