# Subscription Policy

> SYNTHETIC MERCHANT POLICY for RecoverAI evaluation only. This document is a
> synthetic merchant policy drafted for the RecoverAI project. It is NOT an
> official Razorpay policy and must never be cited as one.

## Subscription Renewal Failures

A failed subscription renewal charge is treated as a payment failure event and
follows the payment failure policy for diagnosis and the retry policy for
attempt limits. Subscription renewals never bypass retry limits.

## Mandate Scope Limit

In RecoverAI V1, subscription mandates must not be created, modified, or
cancelled by the recovery workflow. Mandate management is out of scope and
requires a human operator.

## Subscription Retry Coordination

Retries for subscription renewal failures must use the same backoff schedule
and three-attempt cap as one-time payments. A subscription payment that is
already recovered must never be retried again.
