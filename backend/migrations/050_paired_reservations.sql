CREATE TABLE paired_reservations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    room text NOT NULL,
    survey_a bigint NOT NULL REFERENCES sound_surveys(id),
    survey_b bigint NOT NULL REFERENCES sound_surveys(id),
    fit_a bigint NOT NULL REFERENCES quiet_fits(id),
    fit_b bigint NOT NULL REFERENCES quiet_fits(id),
    fitter bigint NOT NULL REFERENCES users(id),
    status text NOT NULL DEFAULT 'reserved' CHECK (status IN ('reserved','rejected','completed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (survey_a < survey_b),
    CHECK (fit_a <> fit_b)
);
CREATE INDEX paired_fit_a ON paired_reservations(fit_a);
CREATE INDEX paired_fit_b ON paired_reservations(fit_b);
