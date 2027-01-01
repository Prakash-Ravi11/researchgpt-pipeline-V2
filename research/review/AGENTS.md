# ResearchGPT V2 blinded review — implementation rules

## Start every task here

On every prompt about this review, including after a model switch, resume, or context reset, first open this file from the active implementation branch. Read the root AGENTS.md and the latest relevant entry in docs/PROGRESS.md. Verify the repository, branch, HEAD, current diff, and paths available to this machine. State in one line the task, the evidence available, and the expected output. Then perform the next authorized step. Never treat chat memory, a previous completion message, or a progress log as proof that a raw artifact exists. If the user explicitly changes the protocol, record the amendment and when it took effect. Keep the original criteria for already-scored material.

## Fixed objective and boundary

Prepare two independent humans to score saved outputs against the source available to the original run. Keep the architecture as it is. Graph development, submission, verifier tuning, inference, candidate regeneration, paid calls, and unseen-paper testing are outside this implementation. The working branch for this task is review-packet. The user authorized pushing review tooling under research/review/ to this branch. Keep generated packets, sources, responses, labels, identities and keys local. Preserve existing files, including ignored run outputs. Open databases read-only. Separate source and output directories. Never overwrite an existing review round or a reviewer's work.

## Cohorts — keep distinct throughout

| Cohort | Unit and purpose | Required evidence |
|---|---|---|
| Attempt 03 quotation repair | Nine frozen candidates from one paper. Exactly three changed from withheld to returned. Test the effect of repair on these three. | Join research/evidence/sprint_quote_replay.json to the original gpu-current-03-bounded generated responses by stable candidate identity and paper/run identity. Verify text, counts and transitions. |
| Six-paper ID selection | Six papers × ten field slots in level2-current-20261209-01. Measure field assignment and missed answerable slots. | Reconcile manifest, checkpoints, evidence_results.json, actual sources, and original selection records. The prior audit reports 34 returns, four full texts, two abstracts and one failed extraction. Recount locally. |
| Optional Ragas relocation | Three reported additions from a different replay. | Include separately only if the raw saved answers and corresponding decisions can be matched. Otherwise record as missing and skip. |

A candidate, a slot, a returned value and a distinct source span are different units. Preserve repeated spans in different fields. A slot with zero candidates contributes to source review but adds zero candidate rows. A failed extraction is a pipeline failure. Record it separately from a deliberate abstention.

## Implementation sequence and expected artifacts

1. Locate the data across relevant local V2 checkouts and available refs. Resolve source paths using the actual local filesystem. Keep a private inventory of run IDs, source versions and missing files. Do not reconstruct model wording from offsets, published papers, normalized quotes or audit prose. For ID selection, resolve an original selected ID to the exact archived text only when the mapping is unambiguous. Track selected-source text separately from generated text in the private key.
2. Implement research/review/build_review_packet.py and score_review.py. Use RUBRIC.md for rating definitions. Reuse existing read-only parsers if their behavior fits. Keep one implementation of each decision, join and metric. Avoid duplicate handlers, parallel scoring paths, app changes and new dependencies without a concrete need.
3. Write outputs/review/sheet_a_source_only.csv with exactly one row per six-paper slot. Include a neutral ID, paper, requested field, reviewer-accessible source path, full-text/abstract-only flag, and blank source-answerability and evidence-location columns. Every reviewer sees the same source version available to the run. Where an additional cohort needs a source-first assessment, supply separate neutral source-only prompts before B. Keep the six-paper denominator at 60.
4. Write outputs/review/sheet_b_candidates.csv with every available original returned or rejected candidate, all nine replay candidates, and eligible Ragas candidates. Use one format, neutral opaque IDs, identical presentation, and a reproducible fixed-seed shuffle. Show paper, requested field, source, candidate text and blank rating columns. Keep decisions, before/after states, corrected offsets, generator or rejection labels, cohort-coded IDs and filenames that disclose outcomes off reviewer sheets. Fail closed on metadata leakage. Preserve original answer text exactly. If its contents or a source path could reveal a decision, flag privately before release.
5. Write outputs/review/key.json for the coordinator alone. Map neutral identifiers to cohort, paper, slot, candidate, source, original text provenance, archived decision(s) and any missing-data reason. Before/after applies only to a matched replay. Keep ratings out of the key at packet creation. Use private paths only in the coordinator's report. Give reviewers source copies or neutral paths they can access without browsing the archive or key.
6. Give A independently to two reviewers who did not tune the cues. Freeze both responses before releasing B. Preserve their original ratings, compute agreement before adjudication, and require an explicit resolved rating for every disagreement before an outcome. The agent prepares materials and never impersonates a reviewer or sends materials without named recipients and authorization.

## Validation and stop conditions

- Verify input versions, uniqueness, every join, candidate-to-slot links, counts per cohort and decision, and absence of leaks in exported headers and values. Test repeatability, missing input, duplicate IDs, blank/incomplete ratings, shuffling and successful adjudication. Reject unknown labels, mismatched reviewer rounds and silently dropped records. Use clearly labeled synthetic data only for testing the tools.
- If archives or sources are missing, continue independent implementation and tests. Report blocked real-data steps and exact missing paths. Keep incomplete packets private and mark them unready. Never fill a missing answer with a placeholder presented as a real candidate. If the checkout or review-packet branch is unavailable, resolve the correct checkout before writing. Preserve dirty trees and local-only outputs.
- Before reviewers score, verify each can open the correct sources. Never expose decisions in reviewer instructions, sample IDs, filenames, order, exports or logs they receive. Rubric examples must come from outside the scored material.
- Score raw agreement as identical ratings / paired ratings for each question; list disagreements by item and dimension. Track missing or unassessable ratings separately. After resolution, report replay outcomes for the three newly accepted candidates, six-paper field relevance (yes/partly/no) among returned values, and answerable slots with no returned answer. Separate failed extractions from verifier abstentions and report full-text and abstract-only denominators. Keep Ragas separate.
- Frozen pass rule: if any of the three newly accepted attempt-03 candidates is below yes on field relevance or claim support, repair needs a fix before unseen-paper testing. If any rating is unresolved, the decision is pending. If all three are yes on both dimensions, advance to the unseen-paper test as a separate phase. Report three case outcomes; never extrapolate a population accuracy rate.
- End each implementation turn with actual changed files, checks executed, counts by cohort, missing inputs and the next dependent action. Print absolute Windows paths only when resolved on the Windows host. Distinguish tools tested, packet generated, human review completed, and results scored.

## What completion looks like

| Recipient | Deliverable | Ready when |
|---|---|---|
| Two independent reviewers | Source-only Sheet A, then shuffled Sheet B and reviewer-safe rubric | All source files open; A is locked before B is released |
| Coordinator only | Private key, inventory, agreement and disagreements | Every score maps to one item without disclosing decisions to reviewers |
| Project owner | Counts, missing inputs, resolved outcomes and pass/fix/pending decision | Each count names its cohort and denominator; pending labels stay pending |

For the initial implementation, stop at validated packets and a counts/missing-items report. Human ratings are a genuine dependency for scientific results.

## Verify and continue on the Windows coordinator machine

Use this loop when asked to run or resume the human review. The current round is `outputs/review-03` (Attempt 03 only). The combined six-paper packet stays on hold. Ragas remains excluded pending matched raw evidence. These cohorts never block an otherwise eligible replay-only round.

**Loop.** Inspect the private round, evaluate the table from the top, perform the first outstanding action with verified prerequisites, verify its outputs, and restart the scan. Carry out consecutive eligible actions in the same session without requesting another prompt. Keep the original launch folder, round ID and reviewer order fixed. Use one coordinator session per round. At a human dependency, give one specific handoff. While the local session is running and monitoring was requested, wait for a relevant file change or recheck the expected input paths at a modest interval. Remain responsive to cancellation. Do not repeat notifications, regenerate packets or rerun writes while waiting. On a resumed session, reconstruct the state from verified files. Markdown alone does not run a background process.

Use the existing `research/review/score_review.py` CLI from the repo root. Its argument order is `python research/review/score_review.py <round-folder> <command>`. Read the local CLI help for the exact flags. Keep the coordinator inbox private. Record which completed CSV belongs to which reviewer and round when it arrives. Treat blank handouts, partial downloads and auto-save files as unfinished. Confirm independence, lack of cue tuning and ability to open the staged PDF for each person before setting the attestation flag. An elapsed timeout, a filename, or a model-generated answer cannot establish those facts.

| Stage | Verify first | Action and proof before advancing |
|---|---|---|
| 1. Source review | Confirm replay-only cohort, round ID, original PDF and packet hashes, eligibility, nine source prompts and nine candidates. Verify the stage-A directory contains only blinded source materials. | Prepare separate copies of the stage-A handout. Obtain real access confirmations and two completed source responses. Run command `A` with private reviewer codes in fixed order. Validate the new `A/lock.json` against both responses. |
| 2. Candidate review | Revalidate the round and both A locks/response hashes. | Run `release-b` once. Verify the released CSV matches the frozen blinded B sheet. Give the two reviewers access only to the handout; external delivery still needs named recipients and authorization. After both completed B sheets arrive, use command `B` with the same reviewer codes/order. Verify `B/lock.json`. |
| 3. Agreement and outcome | Validate both stage locks and confirm they belong to the same round and reviewer pair. | Run `agreement` once. Verify paired counts, `agreement.json` and `resolve.csv`. If disagreements exist, wait for a separate human-completed copy with each required resolution, reason and locator. If there are none, use the validated header-only resolution template. Run `resolve` once. Verify `outcomes.json` includes exactly the three changed replay cases and the frozen decision follows their resolved ratings. Stop and report the result. |

**Recovery.** An existing verified output means that step is complete. For a partial write, changed source or response, wrong-round input, early B submission, disagreement about reviewer identity, or inconsistent existing output, preserve the evidence and isolate the affected step. Never delete a lock, edit human ratings, overwrite a response, switch cohorts, or attest on a reviewer's behalf to move the loop forward. Ask only for the missing evidence or decision. Keep private reviewer material out of Git. No automatic distribution, unseen-paper run, graph changes or submission follows the loop.

**Status format.** Report the round, last verified stage, completed/expected input count, outstanding human input, and the next eligible action. The final result includes agreement and its denominator for each dimension, the three resolved case outcomes, and the pass/fix decision. An interrupted or incomplete round stays pending.
