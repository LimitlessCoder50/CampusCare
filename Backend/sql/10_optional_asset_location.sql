-- Migration: Make building and room optional when registering campus assets
ALTER TABLE public.assets
    ALTER COLUMN building DROP NOT NULL,
    ALTER COLUMN room DROP NOT NULL;

ALTER TABLE public.assets
    DROP CONSTRAINT IF EXISTS assets_building_check,
    DROP CONSTRAINT IF EXISTS assets_room_check;

ALTER TABLE public.assets
    ADD CONSTRAINT assets_building_check CHECK (building IS NULL OR length(trim(building)) > 0),
    ADD CONSTRAINT assets_room_check CHECK (room IS NULL OR length(trim(room)) > 0);
