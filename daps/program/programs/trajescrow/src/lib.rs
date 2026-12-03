//! Escrow program for trajectory-verified diffusion jobs (runbook docs/07-runbook.md section 7 item 1).
//! The state machine follows the table there one to one; see code/program/README.md.
//!
//! PRIVATE DAPS FORK (daps/program/): a copy of artifact/code/program at commit
//! 10a800730714b4ff6c9b6cdf6295ff0801939081 (v2.1) with ONE added instruction, `compensate`
//! (docs/daps/03-c5-analytical-model.md §6), and its own program id (a placeholder until the
//! operator generates the fork's deploy keypair: `anchor keys sync`). Nothing else is changed.
pub mod error;
pub mod instructions;
pub mod state;

use anchor_lang::prelude::*;

pub use instructions::*;
pub use state::*;

declare_id!("6FPrRqQCR3E5FKVb8mATvvYAH6BSGR2xtab5xT4GeRq6");

#[program]
pub mod trajescrow {
    use super::*;

    pub fn initialize_config(ctx: Context<InitializeConfig>, params: ConfigParams) -> Result<()> {
        instructions::config::handle_initialize_config(ctx, params)
    }

    pub fn update_config(ctx: Context<UpdateConfig>, params: ConfigParams) -> Result<()> {
        instructions::config::handle_update_config(ctx, params)
    }

    pub fn open_bond(ctx: Context<OpenBond>) -> Result<()> {
        instructions::bond::handle_open_bond(ctx)
    }

    pub fn deposit_bond(ctx: Context<MoveBond>, amount: u64) -> Result<()> {
        instructions::bond::handle_deposit_bond(ctx, amount)
    }

    pub fn withdraw_bond(ctx: Context<MoveBond>, amount: u64) -> Result<()> {
        instructions::bond::handle_withdraw_bond(ctx, amount)
    }

    pub fn create_job(ctx: Context<CreateJob>, job_id: u64, payment: u64, verifier_fee: u64, bond: u64) -> Result<()> {
        instructions::job::handle_create_job(ctx, job_id, payment, verifier_fee, bond)
    }

    pub fn accept_job(ctx: Context<AcceptJob>) -> Result<()> {
        instructions::job::handle_accept_job(ctx)
    }

    pub fn commit_result(ctx: Context<CommitResult>, merkle_root: [u8; 32], output_digest: [u8; 32]) -> Result<()> {
        instructions::job::handle_commit_result(ctx, merkle_root, output_digest)
    }

    pub fn draw_sample(ctx: Context<DrawSample>) -> Result<()> {
        instructions::draw::handle_draw_sample(ctx)
    }

    pub fn submit_verdict(ctx: Context<VerifierAction>, msg: VerdictMsg) -> Result<()> {
        instructions::verdict::handle_submit_verdict(ctx, msg)
    }

    pub fn escalate(ctx: Context<Escalate>) -> Result<()> {
        instructions::verdict::handle_escalate(ctx)
    }

    pub fn final_verdict(ctx: Context<VerifierAction>, msg: VerdictMsg) -> Result<()> {
        instructions::verdict::handle_final_verdict(ctx, msg)
    }

    pub fn release(ctx: Context<Settle>) -> Result<()> {
        instructions::settle::handle_release(ctx)
    }

    pub fn refund(ctx: Context<Settle>) -> Result<()> {
        instructions::settle::handle_refund(ctx)
    }

    pub fn slash(ctx: Context<Settle>) -> Result<()> {
        instructions::settle::handle_slash(ctx)
    }

    pub fn timeout_refund(ctx: Context<Settle>) -> Result<()> {
        instructions::settle::handle_timeout_refund(ctx)
    }

    /// DAPS fork: treasury -> requester for a slashed job, at most its bond, once (C5 spec §6 iv).
    pub fn compensate(ctx: Context<Compensate>, amount: u64) -> Result<()> {
        instructions::compensate::handle_compensate(ctx, amount)
    }
}
