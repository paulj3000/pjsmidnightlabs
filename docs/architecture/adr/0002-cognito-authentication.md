# ADR-0002: Amazon Cognito for website users

* Status: Accepted

## Decision
A Cognito user pool (email as username, email verification by code, 12+ character passwords) and a public app client
(no secret, SRP + refresh-token flows, token revocation, user-existence errors suppressed).

* The SPA uses Amplify Auth v6 for sign-up, confirm, resend code, sign-in, forgot/reset password, change password and
  silent token refresh. Sign-in of an unconfirmed user redirects to `/confirm`.
* The HTTP API's JWT authorizer validates the **access token** (signature, expiry, issuer, client). The dashboard Lambda
  re-checks `token_use == access`, `client_id` and `iss` (defence in depth).
* The dashboard API provisions the user's private account idempotently on the first authenticated request
  (the former PostConfirmation trigger was removed in ADR-0010).

## Consequences
+ Managed credential storage, verification email, password reset and token handling.
− Default Cognito email sending is limited (~50 emails/day). Configure Amazon SES before public launch.
− Hosted UI/social login are out of scope for this release.
