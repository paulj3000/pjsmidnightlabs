import { defineBackend } from '@aws-amplify/backend';
import { Tags } from 'aws-cdk-lib';
import { auth } from './auth/resource';
import { PmlResources } from './pml/resources';
import { loadSettings } from './pml/settings';

/**
 * Pjs Midnight Labs backend (Amplify Gen 2).
 *
 * Amplify deploys this during the app build (`ampx pipeline-deploy` in amplify.yml) and writes
 * frontend/amplify_outputs.json, which the website reads at build time. No manual deployment,
 * no environment variables to copy.
 */
const settings = loadSettings();
const backend = defineBackend({ auth });

// ---------------------------------------------------------------- Cognito hardening (ADR-0002)
const { cfnUserPool, cfnUserPoolClient } = backend.auth.resources.cfnResources;
cfnUserPool.policies = {
  passwordPolicy: {
    minimumLength: 12,
    requireLowercase: true,
    requireUppercase: true,
    requireNumbers: true,
    requireSymbols: false,
    temporaryPasswordValidityDays: 3,
  },
};
cfnUserPool.usernameConfiguration = { caseSensitive: false };
cfnUserPool.deletionProtection = settings.isProduction ? 'ACTIVE' : 'INACTIVE';
cfnUserPoolClient.explicitAuthFlows = ['ALLOW_USER_SRP_AUTH', 'ALLOW_REFRESH_TOKEN_AUTH'];
cfnUserPoolClient.preventUserExistenceErrors = 'ENABLED';
cfnUserPoolClient.enableTokenRevocation = true;
cfnUserPoolClient.accessTokenValidity = 60;
cfnUserPoolClient.idTokenValidity = 60;
cfnUserPoolClient.refreshTokenValidity = 30;
cfnUserPoolClient.tokenValidityUnits = { accessToken: 'minutes', idToken: 'minutes', refreshToken: 'days' };

// ---------------------------------------------------------------- Reporting platform
const pmlStack = backend.createStack('pml');
const pml = new PmlResources(pmlStack, 'Pml', {
  settings,
  userPool: backend.auth.resources.userPool,
  userPoolClient: backend.auth.resources.userPoolClient,
});
Tags.of(pmlStack).add('Application', 'pjsmidnightlabs');
Tags.of(pmlStack).add('Environment', settings.environment);

// Public configuration for the website (bundled into the site): only public API URLs, never secrets.
backend.addOutput({
  custom: {
    pml: {
      api_url: pml.apiUrl,
      report_url: pml.reportUrl,
      github_webhook_url: pml.githubWebhookUrl,
      qa_report_url: pml.qaReportUrl,
      realtime_url: pml.realtimeUrl,
    },
  },
});
