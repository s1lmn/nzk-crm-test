CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    account TEXT NOT NULL,
    external_id TEXT NOT NULL,
    occurred_at TEXT,
    UNIQUE (source, account, external_id)
);

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    account TEXT NOT NULL,
    external_id TEXT NOT NULL,
    occurred_at TEXT,
    visit_id INTEGER REFERENCES visits (id),
    UNIQUE (source, account, external_id),
    CHECK (occurred_at IS NOT NULL OR visit_id IS NULL)
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    created_at TEXT,
    lead_id INTEGER REFERENCES leads (id),
    house_nights INTEGER CHECK (house_nights > 0),
    cancelled_at TEXT,
    UNIQUE (source, external_id),
    CHECK (
        (created_at IS NULL AND lead_id IS NULL AND house_nights IS NULL)
        OR (created_at IS NOT NULL AND lead_id IS NOT NULL AND house_nights IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    booking_id INTEGER NOT NULL REFERENCES bookings (id),
    occurred_at TEXT NOT NULL,
    payment_type TEXT NOT NULL CHECK (payment_type IN ('prepayment', 'balance')),
    UNIQUE (source, external_id)
);

CREATE TABLE IF NOT EXISTS imported_events (
    event_id TEXT PRIMARY KEY NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_occurred_at ON leads (occurred_at);
CREATE INDEX IF NOT EXISTS idx_leads_visit_id ON leads (visit_id);
CREATE INDEX IF NOT EXISTS idx_bookings_lead_id ON bookings (lead_id);
CREATE INDEX IF NOT EXISTS idx_payments_booking_type_time
    ON payments (booking_id, payment_type, occurred_at);
