//! DAPS fork only (docs/daps/03-c5-analytical-model.md §6, step iv): `compensate` pays the requester
//! of a slashed sub-job from the treasury, for the downstream sub-jobs it has to pay for twice.
//! Allowed only if the job is slashed (Closed-refunded with the bond forfeited and settled), for
//! at most its bond, and once: the `Compensation` PDA of the job is created here, so a second call
//! fails because the account already exists. Signed by the config admin or the orchestrator, which
//! computes the amount (Σ P_d over the job's downstream sub-jobs) off chain.
use anchor_lang::prelude::*;
use anchor_spl::token::{self, Token, TokenAccount, Transfer};

use crate::error::EscrowError;
use crate::state::*;

#[derive(Accounts)]
pub struct Compensate<'info> {
    #[account(mut)]
    pub caller: Signer<'info>,
    #[account(seeds = [CONFIG_SEED], bump = config.bump)]
    pub config: Box<Account<'info, Config>>,
    #[account(seeds = [JOB_SEED, job.job_id.to_le_bytes().as_ref()], bump = job.bump)]
    pub job: Box<Account<'info, Job>>,
    #[account(init, payer = caller, space = 8 + Compensation::INIT_SPACE,
              seeds = [COMPENSATION_SEED, job.key().as_ref()], bump)]
    pub compensation: Box<Account<'info, Compensation>>,
    #[account(mut, address = config.treasury)]
    pub treasury: Box<Account<'info, TokenAccount>>,
    #[account(mut, token::mint = config.mint, token::authority = job.requester)]
    pub requester_token: Box<Account<'info, TokenAccount>>,
    pub token_program: Program<'info, Token>,
    pub system_program: Program<'info, System>,
}

pub fn handle_compensate(ctx: Context<Compensate>, amount: u64) -> Result<()> {
    let a = &ctx.accounts;
    let caller = a.caller.key();
    require!(caller == a.config.admin || caller == a.config.orchestrator, EscrowError::Unauthorized);
    let j = &a.job;
    require!(j.state == JobState::ClosedRefunded && j.slashed && j.settled, EscrowError::NotSlashed);
    require!(amount <= j.bond, EscrowError::ExceedsBond);
    let seeds: &[&[u8]] = &[CONFIG_SEED, &[a.config.bump]];
    if amount > 0 {
        token::transfer(
            CpiContext::new_with_signer(
                a.token_program.key(),
                Transfer {
                    from: a.treasury.to_account_info(),
                    to: a.requester_token.to_account_info(),
                    authority: a.config.to_account_info(),
                },
                &[seeds],
            ),
            amount,
        )?;
    }
    let (job_id, requester) = (j.job_id, j.requester);
    let c = &mut ctx.accounts.compensation;
    c.job_id = job_id;
    c.requester = requester;
    c.amount = amount;
    c.slot = Clock::get()?.slot;
    c.bump = ctx.bumps.compensation;
    emit!(Compensated { job_id, requester, amount });
    Ok(())
}
