# Evaluation behind the README numbers

All numbers in the top README come from the CSV files here; `python3 eval/totals.py` recomputes them.
No note text, session text or prompt is published, only counts. The trial ran on 2026-10-29 on the author's
own Claude Code history; it cannot be re-run from this repository.

## 1. How accurate are model-written notes? (`notes.csv`, `latency.csv`)

The tool measured: claude-mem, which has a model write a note after each tool call.

1. Notes: 30 random notes (fixed seed) from 80 written by a local 27B model, each linked to exactly one tool call.
2. Each note was split into claims (each fact entry, each narrative sentence): 325 claims.
3. Each claim was labelled against the linked tool call's input and output: `supported`, `inferred_ok`
   (reasonable, not stated) or `unsupported` (invented, contradicted, or absent from that call).
4. Result: 19 of 325 claims (5.8%) unsupported; 8 of 30 notes (27%) had at least one.

Limits, stated plainly:

1. One grader, a Claude model; it also did the claim splitting. No person checked the labels, and only 3 notes
   were re-checked by the same model. Treat the 27% as an estimate, not a measurement.
2. A claim can be labelled `unsupported` and still be true: the note writer also saw the user's prompt and
   earlier tool results. The check was against the linked call only.
3. The link between a note and its tool call is by timestamp. One of the 30 notes was linked to the wrong
   call and was scored against the right one.
4. 30 notes is a small sample, from three days of one person's work.
5. Delay (`latency.csv`): median 409 s for the local 27B model against 7.1 s for a hosted small model. The local
   figure includes queue wait on a busy local server, so it says little about the notes idea itself.

## 2. Does searching copied facts find what note-based search finds? (`search.csv`)

Ten questions about the author's own past work, each with a string that must appear in the returned text.
memfacts answered 8 of 10, the note-based tool 9 of 10. The first memfacts try scored 6 of 10 and was changed
(search per task instead of per fact) after seeing those misses, so 8 of 10 is tuned on the same questions
and is not an unbiased estimate. The two misses: the answer lay past the 300-character command cut, and the answer
was only in command output, which memfacts does not keep.

## 3. Optional summary lines (`summaries.csv`)

A local model wrote one line for each of 10 tasks; the name check and the support score then filtered them.
9 were kept, 1 was dropped because it named something not in the facts. Seconds per line: 17.8 to 42.3.
The kept lines were not graded in this repository. A separate by-hand read (not published) found no invented
claim and two soft guesses; that read is the author's word, not something in this repository.
