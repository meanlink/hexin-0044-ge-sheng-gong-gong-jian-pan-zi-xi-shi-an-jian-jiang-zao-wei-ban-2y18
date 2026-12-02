#!/usr/bin/env python3
"""Scenario C: joint sign-off - either desk fails the original bar and both screens return."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_common
from e2e_common import call, check, login, survey_and_rank  # noqa: E402

operator = login("operator", "operator-hexin-demo")
admin = login("admin", "admin-hexin-demo")
admin2 = login("admin2", "admin2-hexin-demo")

sid_a, _ = survey_and_rank(operator, "R-W03", (60.0, 62.0, 61.0))
sid_b, _ = survey_and_rank(operator, "R-W04", (65.0, 67.0, 66.0))
_, pair = call("POST", "/paired-reservations", operator,
               {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": "pair-verify-001"},
               expect=201)
pair_id = pair["id"]
held = sorted(s["screen_code"] for s in pair["pairing"])
print("pair", pair_id, "holds", held)

print("== 1. fitter cannot witness their own pair (independent re-test) ==")
# operator is the fitter; operator cannot even reach the endpoint (403 role rule).
status, _ = call("POST", f"/paired-reservations/{pair_id}/verify", operator,
                 {"after_a": [50.0] * 9, "after_b": [50.0] * 9}, expect=403)
check("fitter role blocked", status == 403)

print("== 2. one desk fails (drop < 3 dB): both screens must be returned ==")
good = [v - 4.5 for v in [52.0] * 6 + [60.0, 62.0, 61.0]]
bad_drop = [v - 1.0 for v in [52.0] * 6 + [65.0, 67.0, 66.0]]  # only ~1 dB drop
_, rejected = call("POST", f"/paired-reservations/{pair_id}/verify", admin,
                   {"after_a": good, "after_b": bad_drop}, expect=200)
check("pair marked rejected", rejected["status"] == "rejected", rejected["status"])
fit_states = {s["desk_code"]: s["fit_status"] for s in rejected["pairing"]}
print("   fit states:", fit_states)
check("both fits rejected together", all(v == "rejected" for v in fit_states.values()), str(fit_states))
check("actual delta recorded for both", all(s["actual_delta"] is not None for s in rejected["pairing"]))

_, shelf = call("GET", "/screen-shelf", operator, expect=200)
free_now = sorted(s["code"] for s in shelf["screens"] if s["availability"] == "free")
print("   free screens after rejection:", free_now)
check("both screens returned to the shelf", all(c in free_now for c in held), str(free_now))

for s in rejected["pairing"]:
    _, survey = call("GET", f"/surveys/{s['survey_id']}", operator, expect=200)
    check(f"survey {s['desk_code']} back to scored", survey["state"] == "scored", survey["state"])

print("== 3. rejected pair cannot be verified again ==")
status, err = call("POST", f"/paired-reservations/{pair_id}/verify", admin2,
                   {"after_a": good, "after_b": good}, expect=409)
check("closed pair refuses re-verify", status == 409, str(err))

print("== 4. point-rise rule (>1 dB at any rear point) also fails the pair ==")
_, pair2 = call("POST", "/paired-reservations", operator,
                {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": "pair-verify-002"},
                expect=201)
rise_grid = [v - 4.5 for v in [52.0] * 6 + [60.0, 62.0, 61.0]]
rise_grid[8] = 61.0 + 1.5  # last rear point rises 1.5 dB even though the mean drop is fine
_, rejected2 = call("POST", f"/paired-reservations/{pair2['id']}/verify", admin2,
                    {"after_a": rise_grid, "after_b": good}, expect=200)
check("point-rise failure rejects the whole pair", rejected2["status"] == "rejected",
      str(rejected2["pairing"]))
_, shelf = call("GET", "/screen-shelf", operator, expect=200)
held2 = {s["screen_code"] for s in pair2["pairing"]}
check("screens freed again", all(
    s["availability"] == "free" for s in shelf["screens"] if s["code"] in held2))

print("== 5. fresh pair passing both desks signs together ==")
_, pair3 = call("POST", "/paired-reservations", operator,
                {"survey_a": sid_a, "survey_b": sid_b, "idempotency_key": "pair-verify-003"},
                expect=201)
_, done = call("POST", f"/paired-reservations/{pair3['id']}/verify", admin2,
               {"after_a": good, "after_b": [v - 4.5 for v in [52.0] * 6 + [65.0, 67.0, 66.0]]},
               expect=200)
check("pair completed when both desks pass", done["status"] == "completed")
check("both fits installed", all(s["fit_status"] == "installed" for s in done["pairing"]))
_, detail = call("GET", f"/paired-reservations/{pair3['id']}", admin, expect=200)
check("signed pair retrievable with actual deltas",
      detail["status"] == "completed" and all(s["actual_delta"] >= 3 for s in detail["pairing"]))

print(f"\nSCENARIO C: pass={e2e_common.PASS} fail={e2e_common.FAIL}")
sys.exit(1 if e2e_common.FAIL else 0)
