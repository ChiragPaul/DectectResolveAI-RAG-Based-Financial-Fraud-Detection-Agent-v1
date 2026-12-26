# Customer Notification Policy

> SYNTHETIC MERCHANT POLICY for RecoverAI evaluation only. This document is a
> synthetic merchant policy drafted for the RecoverAI project. It is NOT an
> official Razorpay policy and must never be cited as one.

## Customer Opt-Out Enforcement

When customer_opted_out is true, all recovery notifications to that customer
are blocked. Record stop_reason customer_opted_out and send nothing by any
channel. Opt-out is a hard stop that no downstream rule may override.

## Payment Reminder Rules

Payment reminders are permitted only for insufficient_funds failures, after
the 24-hour waiting window, with at most one reminder per 24 hours and at most
three reminders per payment. Reminders must state the pending amount and due
date only.

## Notification Channels and Cadence

Allowed channels are email and SMS. Push notifications are prohibited for
payment recovery. No notification may be sent between 21:00 and 08:00 local
customer time. Each notification must reference the original failure reason.

## Notification Content Requirements

Every reminder must identify the merchant, the failed payment amount in INR,
and a working payment link or method-update entry point. Reminder copy must
never state or imply a legal obligation beyond the original payment.
