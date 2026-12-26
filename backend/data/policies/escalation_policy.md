# Escalation Policy

> SYNTHETIC MERCHANT POLICY for RecoverAI evaluation only. This document is a
> synthetic merchant policy drafted for the RecoverAI project. It is NOT an
> official Razorpay policy and must never be cited as one.

## Suspected Fraud Escalation

Any payment whose failure_category is suspected_fraud must be escalated to
human review immediately. No automated retry, notification, or payment link may
be issued for a suspected fraud case. Escalation approval_status is
requires_human.

## High-Value Escalation Threshold

A repeated_failure payment with amount of 50000 INR or more must be escalated
to human review before any recovery action. High-value cases are never
auto-approved.

## Human Review Workflow and SLA

Escalated cases enter the human review queue with the transaction history, the
failure classification, and the amount attached. The review SLA is four
business hours for suspected fraud and one business day for high-value
repeated failures.

## Escalation Logging Requirements

Every escalation must be recorded in the audit log with action
escalate_to_human_review, the triggering condition, and the reviewer decision
once available. Automated actions on escalated cases are prohibited until the
reviewer approves them.
