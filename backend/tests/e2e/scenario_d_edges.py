#!/usr/bin/env python3
"""Scenario D: independent witness rule, cannot-assemble all-or-nothing, lookup and validation edges."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import e2e_common
from e2e_common import call, check, login, survey_and_rank  # noqa: E402

operator = login("operator", "operator-hexin-demo")
admin = login("admin", "admin-hexin-demo")
admin2 = login("admin2", "admin2-hexin-demo")

print("== 1. an admin who fitted the pair cannot witness it (independence rule) ==")
sid_a, _ = survey_and_rank(admin, "R-W03", (60.0, 62.0, 61.0))
sid_b, _ = survey_and_rank(admin, "R-W04", (65.0, 67.0, 66.0))
_, pair = call("POST", "/paired-reservations", admin,
               {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": "admin-fitted-pair"},
               expect=201)
good = [v - 4.5 for v in [52.0] * 6 + [60.0, 62.0, 61.0]]
status, err = call("POST", f"/paired-reservations/{pair['id']}/verify", admin,
                   {"after_a": good, "after_b": good}, expect=409)
check("fitter-admin cannot self-witness", status == 409 and "independent" in err["detail"], str(err))
_, signed = call("POST", f"/paired-reservations/{pair['id']}/verify", admin2,
                 {"after_a": good,
                  "after_b": [v - 4.5 for v in [52.0] * 6 + [65.0, 67.0, 66.0]]}, expect=200)
check("second admin completes the pair", signed["status"] == "completed")

print("== 2. installed desks cannot start another survey ==")
status, err = call("POST", "/desks/R-W03/noise-surveys", operator,
                   {"points_dba": [52.0] * 9}, expect=409)
check("installed desk locked", status == 409, str(err))

print("== 3. cannot assemble two distinct free screens -> nothing is held ==")
import psycopg  # noqa: E402
from core.config import DATABASE_URL  # noqa: E402
from core.db import transaction  # noqa: E402
from core.errors import DomainError  # noqa: E402
from domain import pairing  # noqa: E402

with psycopg.connect(DATABASE_URL) as probe:
    probe.execute(
        "INSERT INTO study_desks(code,room,rear_clearance_mm,keyboard_width_mm) VALUES "
        "('T-01','trial-row',200,300),('T-02','trial-row',200,300),('T-03','trial-row',200,300) "
        "ON CONFLICT DO NOTHING"
    )
    probe.execute(
        "INSERT INTO felt_screens(code,serial,base_depth_mm,width_mm,height_mm) VALUES "
        "('T-S1','TS1',50,400,220),('T-S2','TS2',50,400,220) ON CONFLICT DO NOTHING"
    )
    user_id = probe.execute("SELECT id FROM users WHERE username='operator'").fetchone()[0]
    base = [52.0] * 6 + [60.0, 62.0, 61.0]
    s1 = probe.execute(
        "INSERT INTO sound_surveys(desk_code,taken_by,baseline,state) "
        "VALUES ('T-01',%s,%s,'scored') RETURNING id", (user_id, base)).fetchone()[0]
    s2 = probe.execute(
        "INSERT INTO sound_surveys(desk_code,taken_by,baseline,state) "
        "VALUES ('T-02',%s,%s,'scored') RETURNING id", (user_id, base)).fetchone()[0]
    s3 = probe.execute(
        "INSERT INTO sound_surveys(desk_code,taken_by,baseline,state) "
        "VALUES ('T-03',%s,%s,'reserved') RETURNING id", (user_id, [52.0] * 9)).fetchone()[0]
    for sid in (s1, s2, s3):
        for screen in ("T-S1", "T-S2"):
            probe.execute(
                "INSERT INTO acoustic_candidates(survey_id,screen_code,dial_angle,"
                "predicted_delta,clearance_mm) VALUES (%s,%s,0,5.0,150)", (sid, screen))
    # Hold T-S2, leaving only T-S1 free for the T-01/T-T02 pair.
    probe.execute(
        "INSERT INTO quiet_fits(survey_id,screen_code,dial_angle,fitter,status) "
        "VALUES (%s,'T-S2',0,%s,'reserved')", (s3, user_id))
    probe.commit()

    raised = False
    with transaction() as conn:
        try:
            pairing.plan_pair(conn, s1, s2)
        except DomainError as exc:
            raised = True
            print("   refusal detail:", exc.detail)
        stray = conn.execute(
            "SELECT count(*) AS n FROM quiet_fits WHERE survey_id IN (%s,%s)", (s1, s2)
        ).fetchone()["n"]
    check("planner refuses when two distinct free screens cannot be assembled", raised)
    check("refusal leaves zero new holds", stray == 0, f"stray={stray}")

    # Clean up the throwaway dataset.
    probe.execute("DELETE FROM quiet_fits WHERE survey_id IN (%s,%s,%s)", (s1, s2, s3))
    probe.execute("DELETE FROM acoustic_candidates WHERE survey_id IN (%s,%s,%s)", (s1, s2, s3))
    probe.execute("DELETE FROM sound_surveys WHERE id IN (%s,%s,%s)", (s1, s2, s3))
    probe.execute("DELETE FROM felt_screens WHERE code IN ('T-S1','T-S2')")
    probe.execute("DELETE FROM study_desks WHERE code IN ('T-01','T-02','T-03')")
    probe.commit()

print("== 4. missing pair returns 404 ==")
status, _ = call("GET", "/paired-reservations/999999", operator, expect=404)
check("unknown pair is 404", status == 404)

print("== 5. idempotency key and payload validation ==")
status, _ = call("POST", "/paired-reservations", operator,
                 {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": "bad key!"}, expect=422)
check("malformed idempotency key rejected", status == 422)
status, _ = call("POST", "/paired-reservations", operator,
                 {"survey_a": 0, "survey_b": sid_b, "idempotency_key": "valid-key-0001"}, expect=422)
check("non-positive survey id rejected", status == 422)

print("== 6. role rules: viewer blocked from writing, allowed to read ==")
viewer = login("viewer", "viewer-hexin-demo")
status, _ = call("POST", "/paired-reservations", viewer,
                 {"survey_a": 1, "survey_b": 2, "idempotency_key": "viewer-attempt-1"}, expect=403)
check("viewer role blocked", status == 403)
_, readable = call("GET", f"/paired-reservations/{pair['id']}", viewer, expect=200)
check("viewer can still read pair results", readable["id"] == pair["id"])

print(f"\nSCENARIO D: pass={e2e_common.PASS} fail={e2e_common.FAIL}")
sys.exit(1 if e2e_common.FAIL else 0)
