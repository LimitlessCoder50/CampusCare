-- ============================================================================
-- CampusCare V1 — Supabase PostgreSQL Schema
-- Web-Based Campus Asset Reporting and Ticketing System with SMS Integration
--
-- Design Rules Enforced:
--   1. Separate account tables: public.users, public.maintenance_personnel, public.admins
--   2. Strict separate name columns (first_name, middle_name, last_name) — NO full_name
--   3. users has NO phone_number and NO user_type; non-null unique school_id when completed
--   4. tickets uses separate NOT NULL building, room, asset, description (NO title/priority)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ── Helper Functions ────────────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

CREATE SEQUENCE IF NOT EXISTS public.ticket_code_seq START WITH 1 INCREMENT BY 1;

CREATE OR REPLACE FUNCTION public.generate_ticket_code()
RETURNS TEXT
LANGUAGE plpgsql
AS $$
DECLARE
    seq_val BIGINT;
BEGIN
    seq_val := nextval('public.ticket_code_seq');
    RETURN 'EVSU-' || to_char(NOW(), 'YYYY') || '-' || lpad(seq_val::TEXT, 4, '0');
END;
$$;

-- ── 1. Separate Account Tables (1:1 to auth.users) ──────────────────────────

CREATE TABLE IF NOT EXISTS public.users (
    id                UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    school_id         TEXT,
    first_name        TEXT NOT NULL CHECK (length(trim(first_name)) > 0),
    middle_name       TEXT,
    last_name         TEXT NOT NULL CHECK (length(trim(last_name)) > 0),
    email             TEXT NOT NULL UNIQUE,
    profile_completed BOOLEAN NOT NULL DEFAULT FALSE,
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT users_school_id_required_when_completed CHECK (
        profile_completed = FALSE
        OR (school_id IS NOT NULL AND length(trim(school_id)) > 0)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_school_id_unique
    ON public.users (lower(trim(school_id)))
    WHERE school_id IS NOT NULL AND length(trim(school_id)) > 0;

CREATE INDEX IF NOT EXISTS idx_users_email_lower ON public.users (lower(email));

CREATE TRIGGER trg_users_updated_at
    BEFORE UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.maintenance_personnel (
    id           UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    first_name   TEXT NOT NULL CHECK (length(trim(first_name)) > 0),
    middle_name  TEXT,
    last_name    TEXT NOT NULL CHECK (length(trim(last_name)) > 0),
    email        TEXT NOT NULL UNIQUE,
    department   TEXT,
    phone_number TEXT,
    is_available BOOLEAN NOT NULL DEFAULT TRUE,
    is_active    BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_maintenance_email_lower ON public.maintenance_personnel (lower(email));
CREATE INDEX IF NOT EXISTS idx_maintenance_active_avail
    ON public.maintenance_personnel (is_active, is_available);

CREATE TRIGGER trg_maintenance_updated_at
    BEFORE UPDATE ON public.maintenance_personnel
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.admins (
    id          UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    first_name  TEXT NOT NULL CHECK (length(trim(first_name)) > 0),
    middle_name TEXT,
    last_name   TEXT NOT NULL CHECK (length(trim(last_name)) > 0),
    email       TEXT NOT NULL UNIQUE,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_admins_email_lower ON public.admins (lower(email));

CREATE TRIGGER trg_admins_updated_at
    BEFORE UPDATE ON public.admins
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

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

CREATE TRIGGER trg_budget_office_updated_at
    BEFORE UPDATE ON public.budget_office_personnel
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

-- ── 2. Auth Support Tables (OTP, Invitations, Password Resets) ──────────────

CREATE TABLE IF NOT EXISTS public.registration_otps (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email               TEXT NOT NULL UNIQUE,
    first_name          TEXT NOT NULL,
    middle_name         TEXT,
    last_name           TEXT NOT NULL,
    school_id           TEXT NOT NULL,
    password_ciphertext TEXT NOT NULL,
    otp_hash            TEXT NOT NULL,
    attempts            INT NOT NULL DEFAULT 0,
    expires_at          TIMESTAMPTZ NOT NULL,
    last_sent_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_registration_otps_expires ON public.registration_otps (expires_at);

CREATE TABLE IF NOT EXISTS public.categories (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.buildings (
    id         INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name       TEXT NOT NULL CHECK (length(trim(name)) > 0),
    code       TEXT,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_buildings_name_unique
    ON public.buildings (lower(trim(name)));

CREATE TABLE IF NOT EXISTS public.rooms (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    building_id INT NOT NULL REFERENCES public.buildings(id) ON DELETE CASCADE,
    name        TEXT NOT NULL CHECK (length(trim(name)) > 0),
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_rooms_building_name_unique
    ON public.rooms (building_id, lower(trim(name)));

CREATE INDEX IF NOT EXISTS idx_rooms_building_active
    ON public.rooms (building_id, is_active);

CREATE TABLE IF NOT EXISTS public.maintenance_specialties (
    id           INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    personnel_id UUID NOT NULL REFERENCES public.maintenance_personnel(id) ON DELETE CASCADE,
    category_id  INT NOT NULL REFERENCES public.categories(id) ON DELETE CASCADE,
    is_primary   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_personnel_category UNIQUE (personnel_id, category_id)
);

CREATE INDEX IF NOT EXISTS idx_specialties_category ON public.maintenance_specialties (category_id);

CREATE TABLE IF NOT EXISTS public.maintenance_invitations (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email        TEXT NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,
    invited_by   UUID NOT NULL REFERENCES public.admins(id) ON DELETE RESTRICT,
    category_ids INT[] NOT NULL CHECK (cardinality(category_ids) > 0),
    department   TEXT,
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'expired', 'revoked')),
    expires_at   TIMESTAMPTZ NOT NULL,
    used_at      TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_invites_email_status ON public.maintenance_invitations (lower(email), status);

CREATE TABLE IF NOT EXISTS public.password_reset_tokens (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'maintenance', 'supply_office', 'budget_office', 'admin')),
    email      TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at    TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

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

CREATE INDEX IF NOT EXISTS idx_reset_tokens_user_role ON public.password_reset_tokens (user_id, role);
CREATE INDEX IF NOT EXISTS idx_reset_tokens_expires   ON public.password_reset_tokens (expires_at);

-- ── 3. Ticketing, Notification & Audit Tables ───────────────────────────────

CREATE TABLE IF NOT EXISTS public.tickets (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_code          TEXT NOT NULL UNIQUE DEFAULT public.generate_ticket_code(),
    reporter_id          UUID NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    assigned_to          UUID REFERENCES public.maintenance_personnel(id) ON DELETE SET NULL,
    category_id          INT NOT NULL REFERENCES public.categories(id) ON DELETE RESTRICT,
    building             TEXT NOT NULL CHECK (length(trim(building)) > 0),
    room                 TEXT NOT NULL CHECK (length(trim(room)) > 0),
    asset                TEXT NOT NULL CHECK (length(trim(asset)) > 0),
    description          TEXT NOT NULL CHECK (length(trim(description)) > 0),
    status               TEXT NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending', 'in_progress', 'on_hold', 'resolved', 'closed', 'rejected')),
    photo_url            TEXT,
    resolution_photo_url TEXT,
    resolution_notes     TEXT,
    reporter_rating      INT CHECK (reporter_rating BETWEEN 1 AND 5),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at          TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_tickets_reporter_status  ON public.tickets (reporter_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_category_status  ON public.tickets (category_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_assigned_status  ON public.tickets (assigned_to, status);
CREATE INDEX IF NOT EXISTS idx_tickets_open_building_room
    ON public.tickets (lower(trim(building)), lower(trim(room)))
    WHERE status IN ('pending', 'in_progress', 'on_hold');

CREATE TRIGGER trg_tickets_updated_at
    BEFORE UPDATE ON public.tickets
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.ticket_updates (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id  UUID NOT NULL REFERENCES public.tickets(id) ON DELETE CASCADE,
    actor_id   UUID NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    actor_role TEXT NOT NULL CHECK (actor_role IN ('user', 'maintenance', 'supply_office', 'budget_office', 'admin')),
    old_status TEXT,
    new_status TEXT NOT NULL,
    remarks    TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ticket_updates_ticket ON public.ticket_updates (ticket_id, created_at);

CREATE TABLE IF NOT EXISTS public.notification_logs (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id         UUID NOT NULL REFERENCES public.tickets(id) ON DELETE CASCADE,
    recipient_id      UUID NOT NULL REFERENCES public.maintenance_personnel(id) ON DELETE CASCADE,
    channel           TEXT NOT NULL CHECK (channel IN ('sms', 'email_fallback')),
    fallback_reason   TEXT CHECK (fallback_reason IS NULL OR fallback_reason IN ('no_phone', 'sms_failed')),
    recipient_address TEXT NOT NULL,
    message_body      TEXT NOT NULL,
    provider          TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'mocked')),
    provider_response JSONB,
    sent_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_notification_logs_ticket ON public.notification_logs (ticket_id, sent_at DESC);

CREATE TABLE IF NOT EXISTS public.audit_logs (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id    UUID REFERENCES auth.users(id) ON DELETE SET NULL,
    actor_role  TEXT NOT NULL CHECK (actor_role IN ('user', 'maintenance', 'supply_office', 'budget_office', 'admin', 'system')),
    action      TEXT NOT NULL,
    entity_type TEXT NOT NULL CHECK (entity_type IN (
        'ticket', 'user', 'maintenance', 'supply_office', 'budget_office',
        'admin', 'category', 'department', 'asset', 'spare_part',
        'parts_request', 'budget_request', 'department_budget',
        'invitation', 'auth', 'notification'
    )),
    entity_id   TEXT,
    metadata    JSONB NOT NULL DEFAULT '{}'::jsonb,
    ip_address  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON public.audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_actor   ON public.audit_logs (actor_id, created_at DESC);

-- ── 4. Supply Office, Budget Office, Inventory, Assets & Procurement ────────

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

CREATE TRIGGER trg_department_budgets_updated_at
    BEFORE UPDATE ON public.department_budgets
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.assets (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_tag           TEXT NOT NULL UNIQUE,
    name                TEXT NOT NULL CHECK (length(trim(name)) > 0),
    brand               TEXT,
    category_id         INT NOT NULL REFERENCES public.categories(id) ON DELETE RESTRICT,
    department_id       INT REFERENCES public.departments(id) ON DELETE SET NULL,
    building            TEXT CHECK (building IS NULL OR length(trim(building)) > 0),
    room                TEXT CHECK (room IS NULL OR length(trim(room)) > 0),
    serial_number       TEXT,
    supplier            TEXT,
    supplier_contact    TEXT,
    purchase_date       DATE,
    warranty_expires_at DATE,
    status              TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'under_repair', 'replaced', 'retired')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_assets_dept_cat ON public.assets (department_id, category_id);
CREATE INDEX IF NOT EXISTS idx_assets_warranty ON public.assets (warranty_expires_at);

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

CREATE TRIGGER trg_spare_parts_updated_at
    BEFORE UPDATE ON public.spare_parts
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE IF NOT EXISTS public.parts_requests (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_code      TEXT NOT NULL UNIQUE DEFAULT public.generate_parts_request_code(),
    ticket_id         UUID REFERENCES public.tickets(id) ON DELETE CASCADE,
    requested_by      UUID REFERENCES public.maintenance_personnel(id) ON DELETE RESTRICT,
    asset_id          UUID REFERENCES public.assets(id) ON DELETE SET NULL,
    spare_part_id     UUID REFERENCES public.spare_parts(id) ON DELETE SET NULL,
    department_id     INT REFERENCES public.departments(id) ON DELETE SET NULL,
    category_id       INT REFERENCES public.categories(id) ON DELETE SET NULL,
    unit              TEXT,
    request_type      TEXT NOT NULL CHECK (request_type IN ('spare_part', 'asset_replacement')),
    item_name         TEXT NOT NULL CHECK (length(trim(item_name)) > 0),
    quantity          INT NOT NULL DEFAULT 1 CHECK (quantity > 0),
    justification     TEXT NOT NULL CHECK (length(trim(justification)) > 0),
    status            TEXT NOT NULL DEFAULT 'pending_supply'
                          CHECK (status IN ('pending_supply', 'awaiting_budget', 'budget_approved', 'ordered', 'arrived', 'issued', 'claimed', 'stocked', 'supply_rejected', 'budget_rejected', 'cancelled')),
    handled_by_supply UUID REFERENCES public.supply_office_personnel(id) ON DELETE SET NULL,
    supply_remarks    TEXT,
    arrived_at        TIMESTAMPTZ,
    issued_at         TIMESTAMPTZ,
    claimed_at        TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_parts_requests_ticket ON public.parts_requests (ticket_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_parts_requests_status ON public.parts_requests (status, created_at DESC);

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
    status                 TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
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

-- ── 6. Android SMS Gateway Idempotency & Retry Logs ─────────────────────────

CREATE TABLE IF NOT EXISTS public.sms_logs (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    idempotency_key    TEXT NOT NULL UNIQUE,
    ticket_id          UUID REFERENCES public.tickets(id) ON DELETE SET NULL,
    event_type         TEXT NOT NULL CHECK (length(trim(event_type)) > 0),
    recipient_masked   TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'sent', 'failed_permanent', 'skipped')),
    attempt_count      INT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    gateway_message_id TEXT,
    last_error         TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_sms_logs_ticket_created
    ON public.sms_logs (ticket_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_sms_logs_status_created
    ON public.sms_logs (status, created_at DESC);

