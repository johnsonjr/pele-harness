# DEMO_STORY (storyboard before build). PELE has no video; the "demo" is the Kaggle Writeup read start to finish in about 4 minutes.
Audience: an ML researcher with no civil, mechanical or electrical background (official rubric criterion 5).

1. Hook (10 s): "Seventy-three steps, no handoff." Cover image: the template run that did real work and exported no file, next to the gated flow. Source: the organizers' public foundation-strategy trajectory (step 73, empty file list, reward 0).
2. Problem (30 s): scoring reads files on disk, and one broken hard limit caps an item at 0.4 (s = 0.4p + 0.6 G O'). Template baseline 0.4912 over 29 dev tasks; 13 of 29 score at or below 0.4; four zeros split into two kinds (no file vs a file that is wrong). Fig 3 is this chart.
3. Demo, live walkthrough (60 s): circuit B-01 in the public cable submission. 13.4 A voltage-drop load gives 3.9218 V, 1.885%; cumulative 4.633% with 2.748% upstream, 0.367 points under 5%; the 20 A current would fail at 5.562%. Fig 4. Then our agent's trajectory on the same task (filled after our full dev run).
4. How the harness changes the outcome (45 s): Fig 1: draft by 45% of time, completion gate, constraint register, deterministic verifier before done.
5. Result (60 s): ablation table (gate, verifier, checker packs), cross-model table on two families, and Fig 2 score vs cost with the plateau marked. Every number traces to a ledger row. Ideas that failed are stated with their cost.
6. Close (15 s): limitations (29 dev tasks, one trial, no PE review), SHA and repo link, how to reproduce with `kit check` and `eval/run.py`.

Live-demo risk: none (no live component). Fallback if results are thin by Jan 1: keep beats 1 to 3 (already evidence-backed), report beats 4 to 5 as measured-so-far with the gaps named.
