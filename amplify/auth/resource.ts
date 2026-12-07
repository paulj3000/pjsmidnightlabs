import { defineAuth } from '@aws-amplify/backend';

/**
 * Website users (ADR-0002): e-mail sign-in, verification by code.
 * Password policy, client flows and deletion protection are tightened in backend.ts
 * (Gen 2 does not expose them on defineAuth).
 *
 * There is deliberately no PostConfirmation trigger: the dashboard API provisions an
 * account idempotently on a user's first authenticated request. A trigger would need
 * the accounts table (pml stack) while the pml stack needs the user pool (auth stack),
 * which is a circular dependency CloudFormation rejects.
 */
export const auth = defineAuth({
  loginWith: {
    email: {
      verificationEmailStyle: 'CODE',
      verificationEmailSubject: 'Your Pjs Midnight Labs verification code',
      verificationEmailBody: (createCode) => `Your Pjs Midnight Labs verification code is ${createCode()}`,
    },
  },
  userAttributes: {
    fullname: { required: false, mutable: true },
  },
  accountRecovery: 'EMAIL_ONLY',
});
