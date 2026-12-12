export interface ProcurementItem {
  item_id: string;
  site_id: string;
  plan_id: string;
  equipment_id: string | null;
  equipment_asset_code: string | null;
  equipment_name: string | null;
  name: string;
  quantity: number | string;
  unit: string;
  note: string | null;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface ProcurementPlan {
  site_id: string;
  year: number;
  plan_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  items: ProcurementItem[];
  total: number;
}

export interface ProcurementItemInput {
  equipment_id: string | null;
  name: string;
  quantity: string;
  unit: string;
  note: string | null;
}

export interface ProcurementItemCreate extends ProcurementItemInput {
  idempotency_key: string;
}

export interface ProcurementItemEdit extends ProcurementItemInput {
  expected_revision: number;
}
