// DAPS fork only: tests for the added `compensate` instruction (docs/daps/03-c5-analytical-model.md §6).
// The ESJ tests in trajescrow.ts run unchanged; this file runs after them (alphabetical order) and
// reuses the same Config (Escrow.init loads an existing one).
import * as anchor from "@anchor-lang/core";
import { BN } from "@anchor-lang/core";
import { Keypair } from "@solana/web3.js";
import { expect } from "chai";
import { createHash } from "crypto";
import { ConfigParams, Escrow, anchorError, pdas, stateName } from "../client/escrow";

const P = 1_000_000;
const FEE = 100_000;
const B = 500_000;

const provider = anchor.AnchorProvider.env();
const admin = (provider.wallet as anchor.Wallet).payer;
const esc = new Escrow(provider.connection, admin);
esc.measure = false;

const requester = Keypair.generate();
const prov = Keypair.generate();
const v1 = Keypair.generate();
const v2 = Keypair.generate();
const orch = Keypair.generate();
const stranger = Keypair.generate();
let nextId = 2_000_000_000 + (Date.now() % 1_000_000);
const newId = () => new BN(nextId++);
const h32 = (s: string) => createHash("sha256").update(s).digest();

const base: ConfigParams = {
  orchestrator: orch.publicKey, sampleProb: 1, drawDelay: 2, execTimeout: 40, disputeTimeout: 150,
  verifiers: [v1.publicKey, v2.publicKey],
};

async function expectErr(p: Promise<any>, code: string) {
  try {
    await p;
  } catch (e) {
    expect(anchorError(e)).to.contain(code);
    return;
  }
  throw new Error(`expected ${code}`);
}

/** A job that ends slashed: both verifiers fail it, then `slash` moves B to the treasury. */
async function slashedJob(settle = true) {
  const id = newId();
  await esc.createJob(requester, id, P, FEE, B);
  await esc.acceptJob(prov, id);
  await esc.commitResult(prov, id, h32(`root${id}`), h32(`out${id}`));
  await esc.drawSample(admin, id);
  await esc.submitVerdict(v1, id, { commit: h32(`c1${id}`) });
  await esc.submitVerdict(v1, id, { reveal: "fail" });
  await esc.escalate(requester, id);
  await esc.finalVerdict(v2, id, { commit: h32(`c2${id}`) });
  await esc.finalVerdict(v2, id, { reveal: "fail" });
  if (settle) await esc.settle("slash", stranger, id);
  return id;
}

const bal = (k: anchor.web3.PublicKey) => esc.tokenBalance(esc.ata(k));

describe("DAPS fork: compensate (C5 spec §6 iv)", () => {
  before(async () => {
    for (const k of [requester, prov, v1, v2, orch, stranger]) await esc.airdrop(k.publicKey);
    await esc.init(base);
    await esc.fundTokens(requester.publicKey, 100_000_000);
    await esc.fundTokens(prov.publicKey, 50_000_000);
    await esc.openBond(prov);
    await esc.depositBond(prov, 20_000_000);
    for (const k of [v1, v2, stranger, orch]) await esc.fundTokens(k.publicKey, 0);
  });

  it("slashed job → compensate by the orchestrator: treasury → requester, at most B", async () => {
    const id = await slashedJob();
    const j = await esc.job(id);
    expect(stateName(j.state)).to.eq("closedRefunded");
    expect(j.slashed && j.settled).to.eq(true);
    const amount = B - 123;                                  // e.g. Σ P_d of the downstream sub-jobs
    const [r0, t0] = [await bal(requester.publicKey), await esc.tokenBalance(pdas.treasury())];
    await esc.compensate(orch, id, amount);
    expect(await bal(requester.publicKey)).to.eq(r0 + BigInt(amount));
    expect(await esc.tokenBalance(pdas.treasury())).to.eq(t0 - BigInt(amount));
    const c = await (esc.program.account as any).compensation.fetch(pdas.compensation(pdas.job(id)));
    expect(c.amount.toNumber()).to.eq(amount);
    expect(c.requester.toBase58()).to.eq(requester.publicKey.toBase58());
  });

  it("a second compensation of the same job is rejected", async () => {
    const id = await slashedJob();
    await esc.compensate(admin, id, 1000);
    const t0 = await esc.tokenBalance(pdas.treasury());
    let failed = false;
    try {
      await esc.compensate(admin, id, 1000);
    } catch (e) {
      failed = true;                                         // the Compensation PDA already exists
      expect(String(anchorError(e))).to.match(/already in use|0x0|custom program error/);
    }
    expect(failed).to.eq(true);
    expect(await esc.tokenBalance(pdas.treasury())).to.eq(t0);
  });

  it("more than the bond is rejected (ExceedsBond)", async () => {
    const id = await slashedJob();
    await expectErr(esc.compensate(orch, id, B + 1), "ExceedsBond");
  });

  it("only for a slashed, settled job (NotSlashed)", async () => {
    const unsettled = await slashedJob(false);               // slashed verdicts, bond not yet moved
    await expectErr(esc.compensate(orch, unsettled, 1), "NotSlashed");
    const id = newId();                                      // an honest job, closed paid
    await esc.updateConfig({ ...base, sampleProb: 0 });
    await esc.createJob(requester, id, P, FEE, B);
    await esc.acceptJob(prov, id);
    await esc.commitResult(prov, id, h32(`root${id}`), h32(`out${id}`));
    await esc.drawSample(admin, id);
    await esc.settle("release", stranger, id);
    await expectErr(esc.compensate(orch, id, 1), "NotSlashed");
    await esc.updateConfig(base);
  });

  it("only the admin or the orchestrator may compensate (Unauthorized)", async () => {
    const id = await slashedJob();
    await expectErr(esc.compensate(stranger, id, 1), "Unauthorized");
    await expectErr(esc.compensate(requester, id, 1), "Unauthorized");
  });
});
