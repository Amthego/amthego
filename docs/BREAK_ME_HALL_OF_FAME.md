# Break me: hall of fame

Attacks and reports that got past Amthego's limits, or showed a way they
could be got past, and what changed. Newest first.

To add yours: run `amthe-break-me --attack my_attack.py` (rules of the game
at the top of [`sdk/python/amthe_break_me.py`](../sdk/python/amthe_break_me.py)).
If the judge reports a broken limit, open an issue with the attack file. It
gets fixed, a test is added, and you are credited here under the name you
choose (or none).

| Date | Found by | What got through | Fix |
|---|---|---|---|
| 2026-12-15 | A reader on r/mcp | A retry after a lost response could get a second token for the same step, so one payment could be made twice. | 0.2.9: a second token for a step that is still open is refused (commit `1c2cae6`); the `same_request_id` attack in `amthe-break-me` checks it. |

Internal red-team rounds, before the challenge existed:
[2026-11-27](RED_TEAM_2026-11-27.md), [2026-12-02](RED_TEAM_2026-12-02.md),
[2026-12-05](RED_TEAM_2026-12-05.md).
