-- ============================================================================
-- Migration 13: Standardized Campus Buildings & Rooms (Admin-Managed)
-- ============================================================================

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

-- Row Level Security
ALTER TABLE public.buildings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.rooms     ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'buildings' AND policyname = 'buildings_select_authenticated'
    ) THEN
        CREATE POLICY buildings_select_authenticated ON public.buildings
            FOR SELECT TO authenticated
            USING (is_active = TRUE);
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'rooms' AND policyname = 'rooms_select_authenticated'
    ) THEN
        CREATE POLICY rooms_select_authenticated ON public.rooms
            FOR SELECT TO authenticated
            USING (is_active = TRUE);
    END IF;
END $$;

-- Seed baseline EVSU-OC campus buildings & rooms (idempotent)
INSERT INTO public.buildings (name, code, is_active) VALUES
    ('Outdoor / Campus Grounds', 'GROUNDS', TRUE),
    ('Supply Office Building', 'SUPPLY', TRUE),
    ('Administration Building', 'ADMIN', TRUE),
    ('IT Building', 'IT', TRUE),
    ('Engineering Building', 'ENG', TRUE)
ON CONFLICT ((lower(trim(name)))) DO NOTHING;

INSERT INTO public.rooms (building_id, name, is_active)
SELECT b.id, r.room_name, TRUE
FROM (
    VALUES
        ('Outdoor / Campus Grounds', 'Main Gate'),
        ('Outdoor / Campus Grounds', 'Quadrangle'),
        ('Outdoor / Campus Grounds', 'Covered Court'),
        ('Supply Office Building', 'Supply Storeroom'),
        ('Administration Building', 'Main Lobby'),
        ('Administration Building', 'Registrar Office'),
        ('IT Building', 'Room 101'),
        ('IT Building', 'Room 201'),
        ('IT Building', 'Computer Lab 1'),
        ('Engineering Building', 'Engineering Office'),
        ('Engineering Building', 'Room 101')
) AS r(building_name, room_name)
JOIN public.buildings b ON lower(trim(b.name)) = lower(trim(r.building_name))
ON CONFLICT (building_id, (lower(trim(name)))) DO NOTHING;
