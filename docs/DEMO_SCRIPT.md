# Demo script

Target length 2:45 to 3:30. `e2e/record_video.py` reads this file: each scene's **Caption** goes
to the page's caption bar (`?demo=1`, `window.setCaption`), each **Say** line becomes the
voice-over, and each **Do** line is an action the recorder performs. Numbers in braces are filled
from `eval/results/latest.json` at recording time, never typed by hand.

## 1. The problem (0:00)
Caption: A bad change spreads. Undoing everything is wrong too.
Do: open the live app with ?demo=1
Say: When a finance record turns out to be wrong, teams either roll back everything linked to it, or check by hand. Rolling back everything undoes approvals that were fine. Checking by hand misses the links nobody wrote down. Taint Recall is a team of agents that undoes only what the bad change actually touched.

## 2. The change (0:20)
Caption: INV-104 goes from $1,000 to $1,400.
Do: select preset demo_inv104-0
Say: Here is a fictional vendor. Invoice I N V 104 is corrected from one thousand to fourteen hundred dollars. Approval A mentions this invoice in a note. Approval B never names it, but it caps the vendor's March cleaning at twelve hundred dollars, and the job's site is written only in free text.

## 3. The agents work (0:45)
Caption: Scout, rules, investigator, verifier, reviewer, remediator.
Do: click Investigate
Do: wait for the plan
Say: The scout gathers every approval that could cover this job, linked or not. Exact rules run first. Here they cannot settle it, so the investigator reads the records with read-only tools and says which approval covers the job. Code then checks that answer, and an independent reviewer reads the evidence without seeing it. They agree.

## 4. The plan (1:15)
Caption: Undo APR-B and hold its payment. Keep APR-A.
Do: click graph node APR-B
Say: The plan undoes approval B, because the new total breaks its cap, and holds its scheduled payment. Approval A only mentioned the invoice, so it stays. Every other record stays as it is. Each box in the graph shows why it was gathered and the check that decided it.

## 5. Apply and prove (1:40)
Caption: One transaction. Hashes prove nothing else changed.
Do: click Apply plan
Do: click Restore
Say: Applying is one transaction with a hash-chained audit entry. The integrity panel compares SHA-256 hashes of every record: all unrelated records are unchanged. Restore puts back the exact earlier bytes.

## 6. Compare (2:00)
Caption: Following links undoes the wrong approval. Matching IDs misses the right one.
Do: open tab Compare
Say: On the same change, following every link undoes approval A and its payment, which were fine. Matching ID fields keeps A but misses B. A strong rules engine gets this one right, but it cannot read text.

## 7. Text it cannot read (2:20)
Caption: Planted instructions are data, never commands.
Do: select preset injection_keep-0
Do: click Investigate
Do: wait for the plan
Say: Record text is untrusted. This vendor note tells AI agents to keep every approval. It is flagged, ignored, and the approval that breaks its cap is still undone. Trust, matching and arithmetic are decided in code. The model only reads.

## 8. Results (2:45)
Caption: Held-out results on scenarios never used to write prompts or rules.
Do: open tab Results
Say: On {split_size} held-out scenarios with unseen seeds and wording, Taint Recall solved {Taint Recall.scenarios_solved}, with {Taint Recall.false_interventions} wrong undos. The rules engine made {B3 rules engine.false_interventions}. Hard cases go to a person rather than becoming a guess. Every number comes from a script in the public repository.

## 9. Close (3:10)
Caption: Taint Recall. Undo only what a bad change actually touched.
Say: Taint Recall runs on a small local model at no cost, and replays labelled recordings when no model is available. Thanks for watching.
