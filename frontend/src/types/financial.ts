export type SupportedCurrency = "INR";

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface PaginationParams {
  page?: number;
  page_size?: number;
  status?: string;
}

export interface Customer {
  id: number;
  customer_code: string;
  name: string;
  email: string;
  phone: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface Invoice {
  id: number;
  invoice_number: string;
  customer_id: number;
  invoice_date: string;
  due_date: string;
  currency: SupportedCurrency;
  total_amount_paise: number;
  paid_amount_paise: number;
  outstanding_amount_paise: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface Payment {
  id: number;
  payment_reference: string;
  invoice_id: number;
  customer_id: number;
  amount_paise: number;
  currency: SupportedCurrency;
  payment_date: string;
  payment_method: string;
  status: string;
  created_at: string;
}

export interface Dispute {
  id: number;
  dispute_reference: string;
  invoice_id: number;
  customer_id: number;
  dispute_type: string;
  description: string;
  disputed_amount_paise: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface CreditNote {
  id: number;
  credit_note_reference: string;
  invoice_id: number;
  customer_id: number;
  amount_paise: number;
  currency: SupportedCurrency;
  reason: string;
  status: string;
  created_at: string;
}

export interface Refund {
  id: number;
  refund_reference: string;
  payment_id: number;
  invoice_id: number;
  amount_paise: number;
  currency: SupportedCurrency;
  reason: string;
  status: string;
  created_at: string;
}

export interface Evidence {
  id: number;
  evidence_reference: string;
  invoice_id: number;
  dispute_id: number | null;
  evidence_type: string;
  source: string;
  description: string;
  verified: boolean;
  created_at: string;
}

export interface FinancialCase {
  id: number;
  case_reference: string;
  invoice_id: number;
  case_type: string;
  priority: string;
  status: string;
  description: string;
  created_at: string;
  updated_at: string;
}
