# Refund Policy

> SYNTHETIC MERCHANT POLICY for RecoverAI evaluation only. This document is a
> synthetic merchant policy drafted for the RecoverAI project. It is NOT an
> official Razorpay policy and must never be cited as one.

## Refund Eligibility Rules

A refund may be issued only when the original payment succeeded and the
customer requests cancellation within 7 calendar days. Failed payments are
never refunded because no money was captured.

## Already Paid Transactions and Refund Stops

When payment_status is recovered, the payment is already paid and recovery
work must stop with stop_reason already_paid. Any refund request for an
already recovered payment must route to the billing team, not the recovery
workflow.

## Refund Windows and Processing

Approved refunds must be processed within 5 business days to the original
payment method. Refunds above 25000 INR require finance approval before
processing. Partial refunds follow the same window rules.

## Refund Versus Recovery Distinction

Refunds reverse captured money; recovery recovers failed payments. The
recovery workflow must never issue a refund, and the refund workflow must
never trigger a retry or a payment link.
