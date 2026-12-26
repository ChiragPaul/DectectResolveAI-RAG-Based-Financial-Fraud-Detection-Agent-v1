# Retry Policy

> SYNTHETIC MERCHANT POLICY for RecoverAI evaluation only. This document is a
> synthetic merchant policy drafted for the RecoverAI project. It is NOT an
> official Razorpay policy and must never be cited as one.

## Retry Attempt Limits

A payment may be retried at most three times in total. When attempt_count is
three or greater, stop retrying and record stop_reason retry_limit_exceeded.
No further retry may be scheduled after the retry limit is reached.

## Retry Timing and Backoff

Permitted retries must be spaced with an increasing backoff: the first retry
after 30 minutes, the second retry after 2 hours, and the third retry after 6
hours. All retries must occur inside the retry attempt limit window.

## Repeated Failure Handling

A payment that fails across multiple attempts is classified repeated_failure.
It remains retry eligible only while attempt_count is below three; otherwise
the retry limit stop applies.

## High-Value Repeated Failure Escalation

A repeated_failure with amount of 50000 INR or more must not be retried
automatically; it must be escalated to human review under the escalation
policy before any retry is attempted.
