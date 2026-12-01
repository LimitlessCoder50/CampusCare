-- Migration: Allow Supply Office assets to be registered without a department until deployed
ALTER TABLE public.assets
    ALTER COLUMN department_id DROP NOT NULL;

ALTER TABLE public.assets
    DROP CONSTRAINT IF EXISTS assets_department_id_fkey;

ALTER TABLE public.assets
    ADD CONSTRAINT assets_department_id_fkey
    FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE SET NULL;
