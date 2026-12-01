-- Migration: Allow Supply Office to submit standalone spare parts & asset requests without a ticket
ALTER TABLE public.parts_requests
    ALTER COLUMN ticket_id DROP NOT NULL,
    ALTER COLUMN requested_by DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS category_id INT REFERENCES public.categories(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS unit TEXT;

ALTER TABLE public.parts_requests
    DROP CONSTRAINT IF EXISTS parts_requests_status_check;

ALTER TABLE public.parts_requests
    ADD CONSTRAINT parts_requests_status_check
    CHECK (status IN ('pending_supply', 'awaiting_budget', 'budget_approved', 'ordered', 'arrived', 'issued', 'claimed', 'stocked', 'budget_rejected', 'cancelled'));
