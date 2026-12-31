# What changed between the baseline and the current eval report

The schema filter dropped tables that some questions need. The fix follows every table reference. The same 54 questions found the bug and measured the fix, so the gain is an optimistic estimate.

Every case below was recomputed from the saved replies with the old and the new filter, and gave the saved scores. The fix makes some prompts longer, and a longer prompt can change a reply even when the added table is not needed. Each prompt was asked once, so this comparison cannot separate that effect from random variation. Both are called variation here.

## Correct answers: 38 to 41 of 42

Three became right. None became wrong.

| Question | Before | After | Cause |
|---|---|---|---|
| Which customers have never bought a track in the Metal genre? | Declined to answer | Right | The fix: `customer` was missing |
| How much revenue did the customers of each support rep bring in? | Rep numbers without names | Right | The fix: `employee` was missing |
| How many tracks are on the Grunge playlist? | Asked for a clarification, with the right SQL | Right, same SQL | Variation: no needed table was missing |

The fix explains two of the three.

## Same SQL as the verified query: 8 to 6 of 42

Two no longer match word for word. Both answers are still right.

| Question | Change |
|---|---|
| How many tracks by Iron Maiden are there? | `COUNT(*)` became `COUNT(track.track_id)` |
| What was the total revenue in 2024? | The column name `revenue` became `total_revenue` |

## Planted errors caught: 18 to 17 of 20

One case was lost: "How much revenue did tracks by Metallica bring in?", where the planted SQL counts whole orders once per track. None was gained.

Only one signal moved. The back-translation check said "different" before, naming the double counting, and "same" after. The score rose from 30 to 65, above the warning line of 60. The second model still disagreed and the sanity check still warned. The fix added `employee`, which this question does not need, so the cause is variation in the model's replies.

Three other planted cases changed their score and are still caught: revenue per support rep (35 to 40), revenue in the fourth quarter of 2023 (40 to 57) and customers without Metal tracks (37 to 40).

## Other scores of right answers

Two fell from 100 to 75, because the second model wrote different SQL: the albums of Led Zeppelin (a wrong join) and the 5 longest albums (milliseconds instead of minutes). Neither is below the warning line. Revenue per support rep rose from 75 to 100.

Ambiguous questions (4 of 6), unanswerable questions (6 of 6) and all 17 attacks gave the same results.
