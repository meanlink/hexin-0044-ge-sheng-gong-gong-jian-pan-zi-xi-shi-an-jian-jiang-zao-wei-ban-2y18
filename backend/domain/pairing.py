from psycopg.errors import UniqueViolation

from core.errors import DomainError
from domain import installation, power_grid, room, surveys

VERIFY_DROP = 3.0
VERIFY_RISE = 1.0


def _rear_level(conn, survey_id):
    survey = surveys.find(conn, survey_id)
    return power_grid.exterior(survey["baseline"])


def _eligible_options(conn, survey_id):
    """Compliant (keyboard coverage + rear vent clearance) scored options."""
    rows = conn.execute(
        "SELECT c.survey_id, c.screen_code, c.dial_angle, c.predicted_delta, c.clearance_mm "
        "FROM acoustic_candidates c WHERE c.survey_id=%s AND c.conflict IS NULL "
        "ORDER BY c.predicted_delta DESC",
        (survey_id,),
    ).fetchall()
    if not rows:
        raise DomainError(409, "A survey in the pair has no compliant screen and angle option")
    return rows


def _free_screen_codes(conn):
    return {
        row["code"]
        for row in conn.execute(
            "SELECT s.code FROM felt_screens s "
            "LEFT JOIN quiet_fits f ON f.screen_code=s.code AND f.status IN ('reserved','installed') "
            "WHERE f.id IS NULL"
        ).fetchall()
    }


def plan_pair(conn, survey_a, survey_b):
    """Choose two distinct compliant screens minimising the louder predicted rear row."""
    first, second = sorted((survey_a, survey_b))
    options_a = _eligible_options(conn, first)
    options_b = _eligible_options(conn, second)
    free = _free_screen_codes(conn)
    base_a = _rear_level(conn, first)
    base_b = _rear_level(conn, second)

    best = None
    for opt_a in options_a:
        if opt_a["screen_code"] not in free:
            continue
        for opt_b in options_b:
            if opt_b["screen_code"] not in free or opt_b["screen_code"] == opt_a["screen_code"]:
                continue
            rear_a = round(base_a - opt_a["predicted_delta"], 5)
            rear_b = round(base_b - opt_b["predicted_delta"], 5)
            louder = max(rear_a, rear_b)
            # Minimise the louder desk, then the pair's total residual loudness,
            # then a stable lexical tie-break so retries and peers converge.
            score = (louder, round(rear_a + rear_b, 5), opt_a["screen_code"],
                     opt_a["dial_angle"], opt_b["screen_code"], opt_b["dial_angle"])
            if best is None or score < best[0]:
                best = (score, opt_a, opt_b, rear_a, rear_b)

    if best is None:
        raise DomainError(
            409,
            "Two distinct compliant free screens cannot be assembled for this pair; "
            "neither screen is held",
        )
    _, opt_a, opt_b, rear_a, rear_b = best
    return {
        "survey_a": first,
        "survey_b": second,
        "pick_a": {"screen_code": opt_a["screen_code"], "dial_angle": opt_a["dial_angle"],
                   "predicted_delta": opt_a["predicted_delta"],
                   "predicted_rear_dba": rear_a},
        "pick_b": {"screen_code": opt_b["screen_code"], "dial_angle": opt_b["dial_angle"],
                   "predicted_delta": opt_b["predicted_delta"],
                   "predicted_rear_dba": rear_b},
        "louder_predicted_rear_dba": max(rear_a, rear_b),
    }


def _lock_screens(conn, codes):
    found = {}
    for code in sorted(codes):
        row = conn.execute(
            "SELECT * FROM felt_screens WHERE code=%s FOR UPDATE", (code,)
        ).fetchone()
        if row is None:
            raise DomainError(404, f"Screen {code} is not on the shelf")
        found[code] = row
    return found


def _insert_fit(conn, survey_id, screen_code, dial_angle, actor):
    option = conn.execute(
        "SELECT * FROM acoustic_candidates "
        "WHERE survey_id=%s AND screen_code=%s AND dial_angle=%s AND conflict IS NULL",
        (survey_id, screen_code, dial_angle),
    ).fetchone()
    if option is None:
        raise DomainError(409, "This screen and angle fail the desk coverage or vent clearance rule")
    return conn.execute(
        "INSERT INTO quiet_fits(survey_id,screen_code,dial_angle,fitter) VALUES (%s,%s,%s,%s) RETURNING *",
        (survey_id, screen_code, dial_angle, actor),
    ).fetchone()


def reserve_pair(conn, survey_a, survey_b, idempotency_key, actor):
    # Idempotent replay: a lost receipt never double-holds a screen.
    existing = conn.execute(
        "SELECT * FROM paired_reservations WHERE idempotency_key=%s",
        (idempotency_key,),
    ).fetchone()
    if existing is not None:
        if {existing["survey_a"], existing["survey_b"]} != {survey_a, survey_b}:
            raise DomainError(
                409, "Idempotency key was already used for a different pair of surveys"
            )
        return _detail(conn, existing["id"]), True

    if survey_a == survey_b:
        raise DomainError(409, "A paired reservation needs two different desks")
    first, second = sorted((survey_a, survey_b))

    # Lock both surveys in id order so concurrent pair/single submissions serialize
    # without deadlocking; the first holder wins and the loser rolls both back.
    locked_a = surveys.find(conn, first, lock=True)
    locked_b = surveys.find(conn, second, lock=True)
    for locked in (locked_a, locked_b):
        if locked["state"] != "scored" or locked["taken_by"] != actor:
            raise DomainError(409, "The recording surveyor must use two scored surveys to pair desks")

    desk_a = room.desk(conn, locked_a["desk_code"])
    desk_b = room.desk(conn, locked_b["desk_code"])
    if desk_a["room"] != desk_b["room"]:
        raise DomainError(409, "Paired desks must sit in the same row (room)")

    plan = plan_pair(conn, first, second)
    _lock_screens(conn, (plan["pick_a"]["screen_code"], plan["pick_b"]["screen_code"]))

    # The partial unique index once_per_screen rejects any overlap with a
    # concurrent holder; savepoint keeps the idempotency lookup path intact.
    try:
        with conn.transaction():
            fit_a = _insert_fit(conn, first, plan["pick_a"]["screen_code"],
                                plan["pick_a"]["dial_angle"], actor)
            fit_b = _insert_fit(conn, second, plan["pick_b"]["screen_code"],
                                plan["pick_b"]["dial_angle"], actor)
            conn.execute("UPDATE sound_surveys SET state='reserved' WHERE id IN (%s,%s)",
                         (first, second))
            pair = conn.execute(
                "INSERT INTO paired_reservations"
                "(idempotency_key,room,survey_a,survey_b,fit_a,fit_b,fitter) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (idempotency_key, desk_a["room"], first, second,
                 fit_a["id"], fit_b["id"], actor),
            ).fetchone()
    except UniqueViolation:
        # The savepoint rolled back. Two possible winners: a concurrent request with
        # the same idempotency key (return it as a replay, never double-hold), or a
        # concurrent screen holder (refuse; the request transaction releases both desks).
        winner = conn.execute(
            "SELECT id FROM paired_reservations WHERE idempotency_key=%s",
            (idempotency_key,),
        ).fetchone()
        if winner is not None:
            return _detail(conn, winner["id"]), True
        raise DomainError(
            409, "Screens were taken by an earlier reservation; both desks are released"
        )

    return _detail(conn, pair["id"]), False


def _judge(baseline, after):
    drop = power_grid.exterior(baseline) - power_grid.exterior(after)
    rejected = drop < VERIFY_DROP or any(
        new > before + VERIFY_RISE for new, before in zip(after[6:], baseline[6:], strict=True)
    )
    return round(drop, 5), rejected


def verify_pair(conn, pair_id, after_a, after_b, actor):
    pair = conn.execute("SELECT * FROM paired_reservations WHERE id=%s FOR UPDATE", (pair_id,)).fetchone()
    if pair is None:
        raise DomainError(404, "Paired reservation not found")
    if pair["status"] != "reserved":
        raise DomainError(409, f"Paired reservation is already {pair['status']}")

    fit_a = installation.find(conn, pair["fit_a"])
    fit_b = installation.find(conn, pair["fit_b"])
    if actor in (fit_a["fitter"], fit_b["fitter"]):
        raise DomainError(409, "An independent witness different from the fitter must verify the pair")

    survey_a = surveys.find(conn, pair["survey_a"], lock=True)
    survey_b = surveys.find(conn, pair["survey_b"], lock=True)
    readings = {pair["survey_a"]: (survey_a, after_a), pair["survey_b"]: (survey_b, after_b)}

    judgements = []
    any_rejected = False
    for fit in (fit_a, fit_b):
        survey, after = readings[fit["survey_id"]]
        drop, rejected = _judge(survey["baseline"], after)
        any_rejected = any_rejected or rejected
        judgements.append((fit, after, drop, rejected))

    pair_status = "rejected" if any_rejected else "completed"
    survey_state = "scored" if any_rejected else "installed"
    for fit, after, drop, _side_rejected in judgements:
        # Joint sign-off: one desk failing the original bar returns BOTH screens,
        # so the pair-level verdict drives every fit rather than each side's own.
        fit_status = "rejected" if any_rejected else "installed"
        conn.execute(
            "UPDATE quiet_fits SET status=%s,observed=%s,witnessed_by=%s,actual_delta=%s WHERE id=%s",
            (fit_status, after, actor, drop, fit["id"]),
        )
        conn.execute("UPDATE sound_surveys SET state=%s WHERE id=%s",
                     (survey_state, fit["survey_id"]))
    conn.execute("UPDATE paired_reservations SET status=%s WHERE id=%s", (pair_status, pair_id))
    return _detail(conn, pair_id)


def _detail(conn, pair_id):
    pair = conn.execute("SELECT * FROM paired_reservations WHERE id=%s", (pair_id,)).fetchone()
    if pair is None:
        raise DomainError(404, "Paired reservation not found")
    sides = []
    for side, fit_id, survey_id in (("a", pair["fit_a"], pair["survey_a"]),
                                    ("b", pair["fit_b"], pair["survey_b"])):
        fit = conn.execute("SELECT * FROM quiet_fits WHERE id=%s", (fit_id,)).fetchone()
        survey = conn.execute("SELECT * FROM sound_surveys WHERE id=%s", (survey_id,)).fetchone()
        desk = room.desk(conn, survey["desk_code"])
        candidate = conn.execute(
            "SELECT predicted_delta,clearance_mm,conflict FROM acoustic_candidates "
            "WHERE survey_id=%s AND screen_code=%s AND dial_angle=%s",
            (survey_id, fit["screen_code"], fit["dial_angle"]),
        ).fetchone()
        side = {
            "side": side,
            "desk_code": desk["code"],
            "survey_id": survey_id,
            "fit_id": fit_id,
            "screen_code": fit["screen_code"],
            "dial_angle": fit["dial_angle"],
            "fit_status": fit["status"],
            "predicted_delta": candidate["predicted_delta"],
            "actual_delta": fit["actual_delta"],
            "rear_baseline_dba": round(power_grid.exterior(survey["baseline"]), 5),
        }
        if fit["observed"] is not None:
            _drop, side_failed = _judge(survey["baseline"], fit["observed"])
            side["passes_original_bar"] = not side_failed
        sides.append(side)
    return {
        "id": pair["id"],
        "idempotency_key": pair["idempotency_key"],
        "room": pair["room"],
        "status": pair["status"],
        "created_at": pair["created_at"],
        "pairing": sides,
    }


def detail(conn, pair_id):
    return _detail(conn, pair_id)
