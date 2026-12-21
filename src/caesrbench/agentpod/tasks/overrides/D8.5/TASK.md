# D8.5 v4

Drive the dual-arm robot through the first and second door openings in order. Park the full chassis inside the marked finite goal; finish with both doors closed and latched, arms in the declared travel posture and robot stopped for one second. Either arm and legal push/pull/brace strategies are allowed; no solution sequence is prescribed.

Door 2 can unlock only while door 1 is closed. This is one-way unlocking, not guaranteed mutual exclusion after unlocking. Ordinary contact is not penalized. No additional depth or ground-truth base pose is supplied.

Read EVALUATION.md for historical events, independent end conditions and same-action safety priority. INTERFACE.md and the public JSON define control, sensors and fixed-data submission. The rules and parameter values in this engineering revision are fixed for this package. Its release qualification is tracked separately; follow the stated rules without inferring alternative thresholds.
