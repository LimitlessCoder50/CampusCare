-- CampusCare V1 — Add brand and supplier_contact columns to public.assets
-- Run once in Supabase SQL Editor on existing databases.

ALTER TABLE public.assets
    ADD COLUMN IF NOT EXISTS brand TEXT,
    ADD COLUMN IF NOT EXISTS supplier_contact TEXT;
