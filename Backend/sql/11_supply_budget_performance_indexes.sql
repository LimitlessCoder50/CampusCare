-- ============================================================================
-- CampusCare V1 — Supply Office & Budget Office Query Performance Indexes
-- Idempotent migration script safe to run in Supabase SQL Editor.
-- ============================================================================

-- Speed up parts_requests lookups, joins, and default created_at DESC sorting
CREATE INDEX IF NOT EXISTS idx_parts_requests_created_at
    ON public.parts_requests (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_parts_requests_department_id
    ON public.parts_requests (department_id);
CREATE INDEX IF NOT EXISTS idx_parts_requests_asset_id
    ON public.parts_requests (asset_id);
CREATE INDEX IF NOT EXISTS idx_parts_requests_spare_part_id
    ON public.parts_requests (spare_part_id);
CREATE INDEX IF NOT EXISTS idx_parts_requests_requested_by
    ON public.parts_requests (requested_by);

-- Speed up budget_requests default listing and PostgREST relational embeds
CREATE INDEX IF NOT EXISTS idx_budget_requests_created_at
    ON public.budget_requests (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_budget_requests_requested_by_supply
    ON public.budget_requests (requested_by_supply);

-- Speed up department_budgets filtering by fiscal_year ordered by department_id
CREATE INDEX IF NOT EXISTS idx_department_budgets_fy_dept
    ON public.department_budgets (fiscal_year, department_id);

-- Speed up recent inventory ledger listing and request-linked lookups
CREATE INDEX IF NOT EXISTS idx_inventory_tx_created_at
    ON public.inventory_transactions (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_inventory_tx_parts_request
    ON public.inventory_transactions (parts_request_id);
