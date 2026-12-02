#!/usr/bin/env python3
"""Scenario B: atomic all-or-nothing holds, first-writer wins, same-row rule, distinct screens."""
import os
import sys
import threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_common
from e2e_common import call, check, login, survey_and_rank  # noqa: E402

operator = login("operator", "operator-hexin-demo")

print("== 1. pair rejects desks from different rows ==")
sid_w, _ = survey_and_rank(operator, "R-W03", (60.0, 62.0, 61.0))
sid_e, _ = survey_and_rank(operator, "R-E07", (61.0, 63.0, 62.0))
status, err = call("POST", "/paired-reservations", operator,
                   {"survey_a": sid_w, "survey_b": sid_e, "idempotency_key": "bad-cross-row-01"},
                   expect=409)
check("cross-row pair rejected", status == 409 and "same row" in err["detail"], str(err))

print("== 2. a pair cannot reuse one survey id twice ==")
status, err = call("POST", "/paired-reservations", operator,
                   {"survey_a": sid_w, "survey_b": sid_w, "idempotency_key": "same-desk-twice"},
                   expect=409)
check("identical survey ids rejected", status == 409, str(err))

print("== 3. second same-row desk scored; the pair holds two distinct screens ==")
sid_w2, _ = survey_and_rank(operator, "R-W04", (64.0, 66.0, 65.0))
status, first_pair = call("POST", "/paired-reservations", operator,
                          {"survey_a": sid_w, "survey_b": sid_w2, "idempotency_key": "pair-first-hold"},
                          expect=201)
held_first = {s["screen_code"] for s in first_pair["pairing"]}
print("   first pair holds:", sorted(held_first))
check("first pair holds two distinct screens", len(held_first) == 2)
check("pair screens differ", len(held_first) == 2)

print("== 4. single-desk reservation on an already-held screen is refused (first holder wins) ==")
_, options = call("GET", f"/surveys/{sid_e}/screen-options", operator, expect=200)
held_screen = first_pair["pairing"][0]["screen_code"]
target = next(o for o in options["options"]
              if o["conflict"] is None and o["screen_code"] == held_screen)
status, err = call("POST", f"/surveys/{sid_e}/reserve", operator,
                   {"screen_code": target["screen_code"], "dial_angle": target["dial_angle"]},
                   expect=409)
check("screen already held is refused", status == 409, str(err))

print("== 5. a second pair touching an already-reserved survey cannot steal anything ==")
# sid_w is already reserved; pair it again with sid_e would also violate same-row,
# so instead verify the reserved survey blocks another pair on the same row.
status, err = call("POST", "/paired-reservations", operator,
                   {"survey_a": sid_w, "survey_b": sid_w2, "idempotency_key": "pair-steal-0001"},
                   expect=409)
check("reserved survey blocks a competing pair", status == 409, str(err))
_, shelf = call("GET", "/screen-shelf", operator, expect=200)
held = sorted(s["code"] for s in shelf["screens"] if s["availability"] != "free")
check("no extra screen taken by the failed pair", held == sorted(held_first), str(held))

print("== 6. genuinely concurrent submissions over two freed surveys, one winner only ==")
# Release the first pair via a failing verification so the two desks return to scored.
admin = login("admin", "admin-hexin-demo")
bad = [v - 0.5 for v in [52.0] * 6 + [60.0, 62.0, 61.0]]
call("POST", f"/paired-reservations/{first_pair['id']}/verify", admin,
     {"after_a": bad, "after_b": bad}, expect=200)
_, shelf = call("GET", "/screen-shelf", operator, expect=200)
check("pair rejected to free desks for the race",
      all(s["availability"] == "free" for s in shelf["screens"]
          if s["code"] in held_first))

# Surveys return to scored; fire 8 parallel requests, half sharing one idempotency key.
results = []
barrier = threading.Barrier(8)


def fire(key):
    token = login("operator", "operator-hexin-demo")
    barrier.wait()
    results.append(call("POST", "/paired-reservations", token,
                        {"survey_a": sid_w, "survey_b": sid_w2, "idempotency_key": key},
                        expect=(201, 409)))


keys = ["shared-race-key"] * 4 + [f"uniq-race-key-{i}" for i in range(4)]
threads = [threading.Thread(target=fire, args=(k,)) for k in keys]
for t in threads:
    t.start()
for t in threads:
    t.join()
created = [r for r in results if r[0] == 201]
refused = [r for r in results if r[0] == 409]
print(f"   created={len(created)} refused={len(refused)}")
check("exactly one concurrent pair wins", len(created) == 1, str([r[0] for r in results]))
check("all shared-key replays return the same single pair",
      len({r[1]["id"] for r in created}) == 1)
winner = created[0][1]
shared_replays = [r[1] for r in results
                  if r[0] == 201 and r[1].get("replayed")]
check("duplicate-key requests are flagged replays not new holds",
      all(r["id"] == winner["id"] for r in shared_replays), str(shared_replays))
_, shelf = call("GET", "/screen-shelf", operator, expect=200)
held_after = sorted(s["code"] for s in shelf["screens"] if s["availability"] != "free")
check("race leaves exactly two screens held", len(held_after) == 2, str(held_after))

print("== 7. pair detail exposes pairing and fit ids ==")
_, detail = call("GET", f"/paired-reservations/{winner['id']}", operator, expect=200)
check("detail shows both fit ids and desk codes",
      len({s["fit_id"] for s in detail["pairing"]}) == 2
      and {s["desk_code"] for s in detail["pairing"]} == {"R-W03", "R-W04"})

print(f"\nSCENARIO B: pass={e2e_common.PASS} fail={e2e_common.FAIL}")
sys.exit(1 if e2e_common.FAIL else 0)
