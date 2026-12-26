# Payment Failure Policy

> SYNTHETIC MERCHANT POLICY for RecoverAI evaluation only. This document is a
> synthetic merchant policy drafted for the RecoverAI project. It is NOT an
> official Razorpay policy and must never be cited as one.

## Failure Category Diagnosis

Every failed payment event must be classified into exactly one failure
category before any recovery action is chosen: temporary_failure,
insufficient_funds, invalid_payment_method, suspected_fraud, or
repeated_failure. Classification drives which recovery action is permitted.

## Temporary Failure Handling

A temporary_failure is a transient gateway or network error such as a gateway
timeout, bank downtime, or a dropped connection. Temporary failures are
eligible for an immediate retry of the same payment method without customer
contact.

## Insufficient Funds Handling

An insufficient_funds failure means the customer's account lacked balance.
Never retry immediately; instead send the customer a payment reminder with the
pay-later amount after a 24-hour waiting window.

## Invalid Payment Method Handling

An invalid_payment_method failure means the stored instrument is expired,
blocked, or unusable. The required action is to request a payment method
update from the customer; never retry the same broken instrument.

## Already Recovered Payments Hard Stop

If payment_status is recovered, the payment has already been paid. Stop all
recovery work immediately with stop_reason already_paid. Retrying or notifying
on an already recovered payment is prohibited.

## Recovery Action Selection

Select the recovery action from the failure category: retry_payment for
temporary_failure, send_payment_reminder for insufficient_funds,
request_payment_method_update for invalid_payment_method. Any suspected fraud
or repeated failure case must defer to the escalation policy before an action
executes.
