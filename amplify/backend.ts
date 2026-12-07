import { defineBackend } from '@aws-amplify/backend';
import { Stack, Tags } from 'aws-cdk-lib';
import { CfnUserPoolGroup } from 'aws-cdk-lib/aws-cognito';
import { AiResources } from './ai/resources';
import { loadAiSettings } from './ai/settings';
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

// Operator gate (v0.5.2): members see platform infrastructure details (capacity, queues) on the readiness page.
// The JWT authorizer passes the `cognito:groups` claim to the functions; nobody is a member by default.
new CfnUserPoolGroup(Stack.of(cfnUserPool), 'PlatformOperatorsGroup', {
  userPoolId: cfnUserPool.ref,
  groupName: 'platform-operators',
  description: 'Platform operators: membership grants viewing platform infrastructure details (capacity, queues).',
});

// ---------------------------------------------------------------- Reporting platform
const pmlStack = backend.createStack('pml');
const pml = new PmlResources(pmlStack, 'Pml', {
  settings,
  userPool: backend.auth.resources.userPool,
  userPoolClient: backend.auth.resources.userPoolClient,
});
Tags.of(pmlStack).add('Application', 'pjsmidnightlabs');
Tags.of(pmlStack).add('Environment', settings.environment);

// ---------------------------------------------------------------- Shared AI Engine (v0.5.2 foundation, v0.6 engine)
// Separate nested stack: depends on auth (user pool) and pml (tables, alarm topic); pml never references it.
const aiSettings = loadAiSettings(settings);
const aiStack = backend.createStack('ai');
const ai = new AiResources(aiStack, 'Ai', {
  settings,
  ai: aiSettings,
  userPool: backend.auth.resources.userPool,
  userPoolClient: backend.auth.resources.userPoolClient,
  platformTable: pml.platformTable,
  accountsTable: pml.accountsTable,
  agentsTable: pml.agentsTable,
  alarmTopic: settings.alarmEmail ? pml.alarmTopic : undefined,
});
Tags.of(aiStack).add('Application', 'pjsmidnightlabs');
Tags.of(aiStack).add('Environment', settings.environment);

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
    // v0.5.2: one URL per service (frontend/src/config/services.ts). custom.pml above is kept unchanged.
    services: {
      core_api_url: pml.apiUrl,
      reporting_url: pml.reportUrl,
      integrations_webhook_url: pml.githubWebhookUrl,
      qa_report_url: pml.qaReportUrl,
      orchestrator_api_url: pml.apiUrl,
      realtime_url: pml.realtimeUrl,
      ai_api_url: ai.apiUrl,
    },
  },
});
