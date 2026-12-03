# C5 Analytical Model: Deterrence, Fair Settlement and the Price of Splitting

**Status:** v0.1, 2026-11-29. Derivations checked on 2026-11-29 (team review). Not yet frozen; the freeze is at G-D2.
**Scope:** contribution C5 of the research plan (internal, not included), answering RQ-D4. Results go into thesis Chapter III (Section 3.3.4, statements and proofs) and Chapter IV (RQ5, partitioned workflows), and into the DAPS paper.
**Builds on:** ESJ manuscript §3-3 (Propositions 1–3, Equations 3–9). The notation is the same wherever the quantity is the same.

## 1. How the formulas are made (decision of 2026-11-29)

1. **Derived analytically, as extensions of ESJ §3-3.**
   - Each result is a proposition with stated assumptions and a proof, written here first.
   - Anjas checks and owns them. Any change goes through this file.
   - They are not fitted to data or tuned to make results look good.
2. **Parameters are estimated, never assumed.** The quantities marked *estimated* in §2 come from `wpD` runs:
   - separability and honest false-rejection rate per node type, from the frozen checks of RQ-D3;
   - cost and savings from the profiles;
   - fees from Devnet;
   - availability from the traces.

   The ESJ quantities (sampler rA, βA, αk, k) come from the ESJ outputs through `verification.json`.
3. **Checked three ways:**
   - (a) a symbolic check of every closed form, in `daps/daps/theory.py` tests with sympy;
   - (b) a Monte Carlo of the full protocol, extended from `trajver/montecarlo.py`, that must agree with each closed form within its confidence interval;
   - (c) predictions against the testbed. As in ESJ Table 13, the predicted gain of each attack must lie in the 95% interval of the realized gain on the Devnet testbed (runbook §8.2).
4. **Frozen at G-D2.** This file's text is hashed into `freeze_wpD.json` before any attack data is seen. A proposition that the data contradicts is reported as contradicted, not rewritten.
5. **Implementation.** The operator implements §3–§8 in `theory.py` (runbook item 3.11) from this file only. Questions go to Anjas.

## 2. Setting and notation

A workflow is partitioned into **K sub-jobs** j = 1, …, K. The research plan sometimes writes this informally as "k-sub-job". Here K is used throughout, because k already means the number of checked steps in ESJ.

| Symbol | Meaning | Source |
|---|---|---|
| c_j | Provider's cost of honest sub-job j (GPU-seconds × price) | estimated (profiles, energy) |
| P_j | Payment for sub-job j, held in escrow | protocol parameter |
| B_j | Bond posted by sub-job j's provider | protocol parameter |
| L_j = P_j + B_j | Forfeited on a confirmed fraud (as ESJ L = P + B) | — |
| p_j | Probability that sub-job j is sampled for verification | decision variable |
| A | Attack class in scope for sub-job j's node types (AD1–AD9, or ESJ A1–A8 for a sampler) | frozen list |
| β_{A,j} | Share of c_j that attack A saves | estimated |
| q_{A,j} | Probability that a sampled attacked sub-job fails its check | estimated |
| α_j | Probability that a sampled honest sub-job fails its check | estimated |
| v_j | Verifier cost of checking sub-job j once | estimated |
| f | Settlement cost per sub-job (escrow create, commit, draw, close) | Devnet measured, Mainnet calculated |
| d_j | Duration of sub-job j on its provider | estimated |
| λ_j | Departure rate of sub-job j's provider while it is idle-available | estimated (traces) |

**Check type sets q and α:**
- **Sampler sub-job** (ESJ E2-H): q_{A,j} = 1 − (1 − r_A)^k and α_j = α_k (ESJ Equations 4–5, large-T form). The cost is v_j = (k + c₀) c_j / T.
- **Non-sampler sub-job with a tolerance check:** q_{A,j} = r_{A,j}, the probability that the attacked output exceeds the frozen tolerance, and α_j is the honest exceedance rate. The verifier re-executes the sub-job once, so v_j = ρ_j c_j + v₀, where ρ_j is the verifier/provider speed ratio and v₀ the fixed overhead.
- **Non-sampler sub-job with an exact check:** α_j = 0. q_{A,j} = 1 for any attack that changes the output bits.

**Assumptions:**
- **A1 (input binding).** Every sub-job's inputs are hand-off tensors committed by its upstream providers and bound to the job ID (runbook §1). A verifier re-executes sub-job j **from its committed inputs**. So whether j's check passes depends only on j's own work, not on whether its inputs were honest.
- **A2 (independent draws).** Each sub-job's sampling draw comes from its own slot hash and sub-job ID after its commitment is final (ESJ protocol), independently of the other sub-jobs.
- **A3 (per-sub-job escrow).** Each sub-job is a separate ESJ escrow job. A confirmed fraud in j forfeits L_j only.
- **A4 (verifier independence).** The verifier of j is honest, or at least does not belong to any coalition of providers in the same workflow.
- **A5 (risk neutrality)** and **A6 (reputation neglected)**, as in ESJ Proposition 3.

## 3. Proposition D1: deterrence is separable across sub-jobs

**Statement.** Under A1–A3 and A5–A6, a provider of sub-job j who plays attack A has the expected gain of Equation D1. Cheating in the workflow is deterred, for every provider and every attack in scope, if and only if Equation D2 holds for every j.

```
Δ_j(A) = β_{A,j} c_j − p_j (q_{A,j} − α_j) L_j                      (D1)

p_j (q_{A,j} − α_j) L_j ≥ β_{A,j} c_j    for all A in scope          (D2)
```

**Proof.**
- By A1, the probability that j's check fails depends only on j's own execution.
- By A2, j's draw is independent of everything else.
- By A3, a detection forfeits only L_j.
- So provider j's payoff does not depend on the other sub-jobs, and Equation D1 is ESJ Equation 7 at s = 1 for this sub-job.
- For a sampler sub-job with partial faking (0 < s < 1), ESJ Proposition 3 still applies unchanged inside the sub-job: the best response is all-or-nothing, so s = 1 is the binding case.
- Deterrence is Δ_j ≤ 0 for every j and A, which is Equation D2. ∎

**Consequence.** Splitting a workflow does not weaken deterrence by itself. It only adds K separate conditions, each of the ESJ form.

**Minimum sampling rate per sub-job** (from Equation D2, the analogue of ESJ Equation 9):

```
p_j* = min(1, max_A  β_{A,j} c_j / ((q_{A,j} − α_j) L_j))           (D3)
```

If q_{A,j} ≤ α_j for some A, Equation D3 has no solution: the check cannot separate that attack, which is the analogue of ESJ Proposition 1. That attack must then be reported as undeterrable at this check, not hidden.

## 4. Proposition D2: collusion among providers gains nothing under input binding

**Statement.** Let one owner control a set S of the workflow's sub-jobs, for example by running Sybil identities on adjacent partitions, and cheat on any subset of them. That includes fabricating mutually consistent hand-offs (attack AD7). Under A1–A4, the coalition's expected gain equals the sum of the individual gains of Equation D1. So Equation D2 for every j in S also deters the coalition.

**Proof.**
- A fabricated hand-off from j ∈ S to j′ ∈ S is committed by j and becomes j′'s committed input.
- j′'s check re-executes j′ from that input (A1), so j′ passes exactly when j′ itself was honest with respect to it.
- j's check re-executes j from j's own committed inputs. A fabricated output fails it with probability q_{A,j}, whatever j′ did.
- So each member's detection event depends only on its own work. With independent draws (A2) and per-sub-job forfeiture (A3), the coalition's payoff is Σ_{j∈S} Δ_j. ∎

**What this changes in the design.**
- The placement constraint "adjacent sub-jobs go to different owners" is **not needed for deterrence**. It drops from C4's hard constraints and becomes an ablation only.
- The constraint that **is** needed is A4: **a verifier of any sub-job is never the owner of any sub-job in the same workflow.** C4 keeps this as a hard constraint.
- Attack AD7 in the attack study is the empirical test of A1. Its expected result is detection at the same rate as the single-provider attack on the same node.

**What this does not cover.** Perturbations that stay inside the tolerance (AD8) save nothing (β = 0), so deterrence does not apply to them. Their effect on the final output is bounded empirically in RQ-D3, by how a perturbation at the frozen tolerance propagates to the final image. That is reported as an integrity limit.

## 5. Proposition D3: allocating stakes across sub-jobs (square-root rule)

The marketplace minimizes the expected verification cost Σ_j p_j* v_j subject to deterrence. With p_j* from Equation D3, the remaining design freedom is how a total stake Λ = Σ_j L_j (payments plus bonds the workflow can carry) is split among the sub-jobs.

**Statement.** Write a_j = v_j · max_A β_{A,j} c_j / (q_{A,j} − α_j). If every p_j* is below 1 (the interior case) and L_j ≥ P_j, the allocation that minimizes the expected verification cost is given by Equation D4, and the minimum cost by Equation D5.

```
L_j* = Λ · √a_j / Σ_i √a_i                                           (D4)

V*   = (Σ_j √a_j)² / Λ                                               (D5)
```

**Proof.**
- Expected verification cost: Σ_j p_j* v_j = Σ_j a_j / L_j.
- Minimize it subject to Σ L_j = Λ. The Lagrangian gives a_j / L_j² = μ, so L_j ∝ √a_j, which is Equation D4.
- Substituting gives Equation D5. It is the minimum by the Cauchy–Schwarz inequality.
- If some L_j* < P_j, set L_j = P_j for those sub-jobs and repeat on the rest (water-filling). ∎

**Reading.**
- For non-sampler sub-jobs re-executed in full, v_j ≈ ρ_j c_j, so a_j ∝ c_j² β/(q − α). The optimal stake is then **proportional to the sub-job's cost, scaled by how attackable it is**, √(β/(q − α)).
- Cheap, exactly checkable nodes need little stake. Expensive sub-jobs with a loose tolerance need the most.

## 6. Proposition D4: fair settlement and the bond floor

**Settlement rule (part of C1).** If sub-job j is confirmed fraudulent:
- **(i)** j is slashed as in ESJ: P_j goes back to the requester, and B_j is forfeited.
- **(ii)** Every honest sub-job is paid in full, upstream or downstream of j, because it computed correctly on its committed input (A1).
- **(iii)** j and every sub-job downstream of it, desc(j), are re-run on other providers, so the requester receives a correct output.
- **(iv)** The requester is compensated from B_j for the downstream sub-jobs it has to pay for twice.

**Statement.** The rule makes two things true:
- **requester fairness:** the requester pays once for a correct output, plus nothing for the fraud;
- **provider fairness:** no honest provider goes unpaid because another provider cheated.

It is budget-balanced if and only if Equation D6 holds for every j.

```
B_j ≥ Σ_{d ∈ desc(j)} P_d                                           (D6)
```

**Proof.**
- Upstream sub-jobs that are not downstream of j produced correct outputs, which the re-run reuses. They are paid once, and the requester pays for them once.
- The requester gets P_j back by (i) and uses it to pay the re-run of j.
- The sub-jobs in desc(j) were honest but built on a faked input, so they are paid (ii) and also re-run (iii). The requester pays Σ_{d∈desc(j)} P_d twice.
- Paying the requester back for that second payment out of B_j is possible exactly when Equation D6 holds. ∎

**Consequences.**
- Equation D6 is a **placement-dependent constraint**. Cutting early in the DAG makes desc(j) large, so upstream providers need a large bond.
- The scheduler respects D6 through C4's bond constraint. It is a reason to prefer cuts near the end of the workflow.
- D6 also gives a lower bound on L_j for Proposition D3.

**Implementation.** The ESJ `trajescrow` program sends a slashed bond to the treasury and has no payout instruction from it (`settle.rs`).
- Step (iv) therefore needs one addition, in a **private DAPS fork** of the program in `daps/program/`.
  - The new instruction is `compensate(slashed_job, requester, amount)`, payable from the treasury.
  - It is allowed only if `slashed_job` is in the slashed state, `amount ≤` its bond, and the job has not been compensated before.
- The ESJ program in `artifact/` is not changed.
- The fork must pass all ESJ program tests unchanged, plus tests for the new instruction. It is deployed to Devnet under its own program ID.

**Departure is not fraud.**
- A provider that leaves before committing forfeits no bond. Its sub-job times out to a refund through the ESJ path and is re-placed.
- A provider that leaves after committing cannot dodge verification, because the verifier re-executes from committed inputs and outputs, which are uploaded before the commitment is final.
- Finished honest sub-jobs are paid whatever happens later. This is the fairness claim tested by H8.

## 7. Proposition D5: verification is scale-free, settlement is not, and the best number of cuts

**Statement.** If stakes are proportional to cost (L_j = κ c_j, which D3 gives when all sub-jobs are equally attackable), then:
- the deterring rate p_j* = max_A β_{A,j} / ((q_{A,j} − α_j) κ) does not depend on how the work is split;
- the expected verification cost Σ_j p_j* v_j changes with K only through the fixed per-check overhead v₀.

The requester's expected overhead of a K-way split is therefore Equation D7, and the best number of cuts solves Equation D8, where w is the requester's value of time and M(K) the makespan from RQ-D2.

```
O(K) = K f + p* K v₀ + h(K)                                          (D7)

K* = argmin_K  [ w · M(K) + O(K) ]                                   (D8)
```

Here h(K) is the measured cost of hand-off commitments and transfer for the chosen cuts.

**Proof.**
- With L_j = κ c_j, the factor c_j cancels in Equation D3.
- With v_j = ρ c_j + v₀, Σ_j p* v_j = p* ρ Σ_j c_j + p* K v₀. The first term is fixed by the workflow, the second grows with K.
- Settlement adds f per sub-job. ∎

**Reading.**
- Splitting finer costs nothing extra in deterrence. It costs fixed per-sub-job overheads: settlement fees, check overhead and hand-off costs.
- M(K) is measured and K* is found numerically. The proposition gives the structure, and the testbed gives the numbers.
- This is the scheduler's settlement term (e), which therefore uses f per cut.

## 8. Expected loss from provider departure (the scheduler's term (f))

**Model.** While a provider is idle-available, its owner returns at rate λ_j (exponential availability; the traces test this fit). Re-placement takes a delay δ.

```
P(complete) = e^{−λ_j d_j}                                           (D9)

E[work lost | departure] = 1/λ_j − d_j e^{−λ_j d_j} / (1 − e^{−λ_j d_j})   (D10)

E[cost of departure] = (1 − e^{−λ_j d_j}) · (E[work lost | departure] + δ)   (D11)
```

**Derivation.**
- The departure time t is exponential, and the sub-job completes if t > d_j, which gives Equation D9.
- Equation D10 is the mean of an exponential truncated to [0, d_j].
- Equation D11 adds the re-placement delay, weighted by the departure probability. ∎

**Validation.**
- If the traces reject the exponential fit, use the empirical survival function S_j(t): P(complete) = S_j(d_j), with the truncated mean computed numerically. The paper reports which one was used.
- This term enters EFT_eff as an expected delay. It is not a proposition; it is a model whose fit is reported.

## 9. Economics (definitions, calculated not measured)

| Quantity | Definition |
|---|---|
| Requester cost per image | Σ_j P_j + K f + Σ_j p_j* × verifier fee_j |
| Provider earnings per idle hour | (P_j − E_j × electricity price) / d_j, where E_j is the measured energy of sub-job j |
| Comparison | Requester cost per image against a dated, sourced cloud GPU rental price × measured single-GPU time for the same workflow |

Every price comes from `experiments/configs/prices.json`, with source and date.

## 10. What is tested where

| Result | Symbolic check | Monte Carlo | Testbed |
|---|---|---|---|
| D1/D3 separable deterrence, minimum rates | ✓ | ✓ per sub-job and joint | Predicted against realized gain per attack (§8.2) |
| D2 collusion | — | ✓ coalitions of 2–3 | AD7 detection rate against the single-provider rate |
| D3 square-root stake rule | ✓ | ✓ against a grid search | — (analysis only) |
| D4 bond floor and fair settlement | ✓ (ledger identity) | ✓ fraud at every position | Devnet runs with fraud upstream: refunds and payments per sub-job |
| D5 cut-count trade-off | ✓ | — | M(K) and the fees measured; K* reported |
| D9–D11 departure model | ✓ | ✓ against trace replay | Reclaim runs (§8.1): predicted against observed work lost |
