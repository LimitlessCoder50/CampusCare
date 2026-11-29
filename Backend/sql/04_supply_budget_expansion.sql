-- ============================================================================
-- CampusCare V1 — Phase 7 Expansion Migration (Supply Office & Budget Office)
-- Idempotent migration script safe to run in Supabase SQL Editor on existing DB.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ── 1. Expand CHECK constraints on existing role / audit tables ───────────────

ALTER TABLE public.password_reset_tokens
    DROP CONSTRAINT IF EXISTS password_reset_tokens_role_check;
ALTER TABLE public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_role_check
    CHECK (role IN ('user', 'maintenance', 'supply_office', 'budget_office', 'admin'));

ALTER TABLE public.ticket_updates
    DROP CONSTRAINT IF EXISTS ticket_updates_actor_role_check;
ALTER TABLE public.ticket_updates
    ADD CONSTRAINT ticket_updates_actor_role_check
    CHECK (actor_role IN ('user', 'maintenance', 'supply_office', 'budget_office', 'admin'));

ALTER TABLE public.audit_logs
    DROP CONSTRAINT IF EXISTS audit_logs_actor_role_check;
ALTER TABLE public.audit_logs
    ADD CONSTRAINT audit_logs_actor_role_check
    CHECK (actor_role IN ('user', 'maintenance', 'supply_office', 'budget_office', 'admin', 'system'));

ALTER TABLE public.audit_logs
    DROP CONSTRAINT IF EXISTS audit_logs_entity_type_check;
ALTER TABLE public.audit_logs
    ADD CONSTRAINT audit_logs_entity_type_check
    CHECK (entity_type IN (
        'ticket', 'user', 'maintenance', 'supply_office', 'budget_office',
        'admin', 'category', 'department', 'asset', 'spare_part',
        'parts_request', 'budget_request', 'department_budget',
        'invitation', 'auth', 'notification'
    ));

-- ── 2. Code Sequences & Generators ───────────────────────────────────────────

CREATE SEQUENCE IF NOT EXISTS public.parts_request_code_seq START WITH 1 INCREMENT BY 1;

CREATE OR REPLACE FUNCTION public.generate_parts_request_code()
RETURNS TEXT
LANGUAGE plpgsql
AS $$
DECLARE
    seq_val BIGINT;
BEGIN
    seq_val := nextval('public.parts_request_code_seq');
    RETURN 'PR-' || to_char(NOW(), 'YYYY') || '-' || lpad(seq_val::TEXT, 4, '0');
END;
$$;

CREATE SEQUENCE IF NOT EXISTS public.budget_request_code_seq START WITH 1 INCREMENT BY 1;

CREATE OR REPLACE FUNCTION public.generate_budget_request_code()
RETURNS TEXT
LANGUAGE plpgsql
AS $$
DECLARE
    seq_val BIGINT;
BEGIN
    seq_val := nextval('public.budget_request_code_seq');
    RETURN 'BR-' || to_char(NOW(), 'YYYY') || '-' || lpad(seq_val::TEXT, 4, '0');
END;
$$;

-- ── 3. Separate Account Tables & Office Invitations (1:1 to auth.users) ──────

CREATE TABLE IF NOT EXISTS public.supply_office_personnel (
    id           UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    first_name   TEXT NOT NULL CHECK (length(trim(first_name)) > 0),
    middle_name  TEXT,
    last_name    TEXT NOT NULL CHECK (length(trim(last_name)) > 0),
    email        TEXT NOT NULL UNIQUE,
    phone_number TEXT,
    is_active    BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_supply_office_email_lower ON public.supply_office_personnel (lower(email));

DROP TRIGGER IF EXISTS trg_supply_office_updated_at ON public.supply_office_personnel;
CREATE TRIGGER trg_supply_office_updated_at
    BEFORE UPDATE ON public.supply_office_personnel
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.budget_office_personnel (
    id           UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    first_name   TEXT NOT NULL CHECK (length(trim(first_name)) > 0),
    middle_name  TEXT,
    last_name    TEXT NOT NULL CHECK (length(trim(last_name)) > 0),
    email        TEXT NOT NULL UNIQUE,
    phone_number TEXT,
    is_active    BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_budget_office_email_lower ON public.budget_office_personnel (lower(email));

DROP TRIGGER IF EXISTS trg_budget_office_updated_at ON public.budget_office_personnel;
CREATE TRIGGER trg_budget_office_updated_at
    BEFORE UPDATE ON public.budget_office_personnel
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.office_invitations (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    role       TEXT NOT NULL CHECK (role IN ('supply_office', 'budget_office')),
    email      TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    invited_by UUID NOT NULL REFERENCES public.admins(id) ON DELETE RESTRICT,
    status     TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'expired', 'revoked')),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at    TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_office_invites_email_status ON public.office_invitations (lower(email), role, status);

-- ── 4. Departments, Budgets, Assets & Spare Parts Inventory ──────────────────

CREATE TABLE IF NOT EXISTS public.departments (
    id         INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL UNIQUE,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.department_budgets (
    id               INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    department_id    INT NOT NULL REFERENCES public.departments(id) ON DELETE CASCADE,
    fiscal_year      INT NOT NULL CHECK (fiscal_year BETWEEN 2020 AND 2100),
    allocated_amount NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (allocated_amount >= 0),
    committed_amount NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (committed_amount >= 0 AND committed_amount <= allocated_amount),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_dept_budget_year UNIQUE (department_id, fiscal_year)
);

DROP TRIGGER IF EXISTS trg_department_budgets_updated_at ON public.department_budgets;
CREATE TRIGGER trg_department_budgets_updated_at
    BEFORE UPDATE ON public.department_budgets
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.assets (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_tag           TEXT NOT NULL UNIQUE,
    name                TEXT NOT NULL CHECK (length(trim(name)) > 0),
    category_id         INT NOT NULL REFERENCES public.categories(id) ON DELETE RESTRICT,
    department_id       INT NOT NULL REFERENCES public.departments(id) ON DELETE RESTRICT,
    building            TEXT NOT NULL CHECK (length(trim(building)) > 0),
    room                TEXT NOT NULL CHECK (length(trim(room)) > 0),
    serial_number       TEXT,
    supplier            TEXT,
    purchase_date       DATE,
    warranty_expires_at DATE,
    status              TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'under_repair', 'replaced', 'retired')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_assets_dept_cat ON public.assets (department_id, category_id);
CREATE INDEX IF NOT EXISTS idx_assets_warranty ON public.assets (warranty_expires_at);

DROP TRIGGER IF EXISTS trg_assets_updated_at ON public.assets;
CREATE TRIGGER trg_assets_updated_at
    BEFORE UPDATE ON public.assets
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.spare_parts (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sku              TEXT NOT NULL UNIQUE,
    name             TEXT NOT NULL CHECK (length(trim(name)) > 0),
    category_id      INT NOT NULL REFERENCES public.categories(id) ON DELETE RESTRICT,
    quantity_on_hand INT NOT NULL DEFAULT 0 CHECK (quantity_on_hand >= 0),
    reorder_level    INT NOT NULL DEFAULT 2 CHECK (reorder_level >= 0),
    unit             TEXT NOT NULL DEFAULT 'pcs',
    unit_cost        NUMERIC(12,2) CHECK (unit_cost IS NULL OR unit_cost >= 0),
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_spare_parts_category ON public.spare_parts (category_id, is_active);

DROP TRIGGER IF EXISTS trg_spare_parts_updated_at ON public.spare_parts;
CREATE TRIGGER trg_spare_parts_updated_at
    BEFORE UPDATE ON public.spare_parts
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.parts_requests (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_code      TEXT NOT NULL UNIQUE DEFAULT public.generate_parts_request_code(),
    ticket_id         UUID NOT NULL REFERENCES public.tickets(id) ON DELETE CASCADE,
    requested_by      UUID NOT NULL REFERENCES public.maintenance_personnel(id) ON DELETE RESTRICT,
    asset_id          UUID REFERENCES public.assets(id) ON DELETE SET NULL,
    spare_part_id     UUID REFERENCES public.spare_parts(id) ON DELETE SET NULL,
    department_id     INT REFERENCES public.departments(id) ON DELETE SET NULL,
    request_type      TEXT NOT NULL CHECK (request_type IN ('spare_part', 'asset_replacement')),
    item_name         TEXT NOT NULL CHECK (length(trim(item_name)) > 0),
    quantity          INT NOT NULL DEFAULT 1 CHECK (quantity > 0),
    justification     TEXT NOT NULL CHECK (length(trim(justification)) > 0),
    status            TEXT NOT NULL DEFAULT 'pending_supply'
                          CHECK (status IN ('pending_supply', 'awaiting_budget', 'ordered', 'arrived', 'issued', 'budget_rejected', 'cancelled')),
    handled_by_supply UUID REFERENCES public.supply_office_personnel(id) ON DELETE SET NULL,
    supply_remarks    TEXT,
    arrived_at        TIMESTAMPTZ,
    issued_at         TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_parts_requests_ticket ON public.parts_requests (ticket_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_parts_requests_status ON public.parts_requests (status, created_at DESC);

DROP TRIGGER IF EXISTS trg_parts_requests_updated_at ON public.parts_requests;
CREATE TRIGGER trg_parts_requests_updated_at
    BEFORE UPDATE ON public.parts_requests
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.budget_requests (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    budget_code            TEXT NOT NULL UNIQUE DEFAULT public.generate_budget_request_code(),
    parts_request_id       UUID NOT NULL UNIQUE REFERENCES public.parts_requests(id) ON DELETE CASCADE,
    department_id          INT NOT NULL REFERENCES public.departments(id) ON DELETE RESTRICT,
    fiscal_year            INT NOT NULL,
    requested_by_supply    UUID NOT NULL REFERENCES public.supply_office_personnel(id) ON DELETE RESTRICT,
    estimated_cost         NUMERIC(12,2) NOT NULL CHECK (estimated_cost > 0),
    approved_amount        NUMERIC(12,2) CHECK (approved_amount IS NULL OR approved_amount >= 0),
    quotation_notes        TEXT NOT NULL CHECK (length(trim(quotation_notes)) > 0),
    status                 TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved_ordered', 'rejected')),
    reviewed_by_budget     UUID REFERENCES public.budget_office_personnel(id) ON DELETE SET NULL,
    order_reference        TEXT,
    expected_delivery_date DATE,
    budget_remarks         TEXT,
    reviewed_at            TIMESTAMPTZ,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_budget_requests_status ON public.budget_requests (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_budget_requests_dept   ON public.budget_requests (department_id, fiscal_year);

DROP TRIGGER IF EXISTS trg_budget_requests_updated_at ON public.budget_requests;
CREATE TRIGGER trg_budget_requests_updated_at
    BEFORE UPDATE ON public.budget_requests
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.inventory_transactions (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    spare_part_id    UUID NOT NULL REFERENCES public.spare_parts(id) ON DELETE CASCADE,
    parts_request_id UUID REFERENCES public.parts_requests(id) ON DELETE SET NULL,
    actor_id         UUID NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('stock_in', 'issued', 'adjustment', 'arrival')),
    quantity_delta   INT NOT NULL,
    balance_after    INT NOT NULL CHECK (balance_after >= 0),
    remarks          TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_inventory_tx_part ON public.inventory_transactions (spare_part_id, created_at DESC);

-- ── 5. Row Level Security ────────────────────────────────────────────────────

ALTER TABLE public.supply_office_personnel ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.budget_office_personnel ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.office_invitations      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.departments             ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.department_budgets      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assets                  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.spare_parts             ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.parts_requests          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.budget_requests         ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.inventory_transactions  ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS supply_office_select_self ON public.supply_office_personnel;
CREATE POLICY supply_office_select_self ON public.supply_office_personnel
    FOR SELECT TO authenticated
    USING (auth.uid() = id);

DROP POLICY IF EXISTS budget_office_select_self ON public.budget_office_personnel;
CREATE POLICY budget_office_select_self ON public.budget_office_personnel
    FOR SELECT TO authenticated
    USING (auth.uid() = id);

DROP POLICY IF EXISTS departments_select_authenticated ON public.departments;
CREATE POLICY departments_select_authenticated ON public.departments
    FOR SELECT TO authenticated
    USING (is_active = TRUE);

-- ── 6. Seed Default EVSU-OC Departments ──────────────────────────────────────

INSERT INTO public.departments (code, name, is_active) VALUES
    ('COE', 'College of Engineering', TRUE),
    ('CCS', 'College of Computer Studies', TRUE),
    ('COED', 'College of Education', TRUE),
    ('CAS', 'College of Arts & Sciences', TRUE),
    ('ADMIN', 'Administration & General Services', TRUE)
ON CONFLICT (code) DO NOTHING;
