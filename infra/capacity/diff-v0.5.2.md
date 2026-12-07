# Infrastructure template diff

Base `origin/main` (4a0d8053eaf6) -> head b054ce06ec25 + uncommitted changes. Synthesized from `amplify/backend.ts` with `npm run infra:diff`; no AWS calls. Stateful types, replacement-triggering properties and the failure rules are in `infra/lib/diff.ts`; allowlist: `infra/diff-allowlist.json`.

**Result: PASS**

### Template diff — scenario `production`

Guard: **PASS**

| Stack | Status | Create | Update | Replace-risk | Delete | Outputs +/~/- | Parameters +/~/- |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| root | changed | 1 | 2 | 0 | 0 | 0/1/0 | 0/0/0 |
| ai | new | 26 | 0 | 0 | 0 | 5/0/0 | 7/0/0 |
| auth | changed | 1 | 0 | 0 | 0 | 0/0/0 | 0/0/0 |
| pml | changed | 0 | 15 | 0 | 0 | 5/0/0 | 0/0/0 |

#### Stack `root` (changed)

update (2):

- `auth179371D7` AWS::CloudFormation::Stack (stateful) — Properties.TemplateURL
- `pml90F951FF` AWS::CloudFormation::Stack (stateful) — Properties.TemplateURL

create (1):

- `aiCB353FA3` AWS::CloudFormation::Stack (stateful)

outputs/parameters:

- update output `customOutputs`

#### Stack `ai` (new)

create (26):

- `AiAiApi5xxAlarm8E19B802` AWS::CloudWatch::Alarm
- `AiAiApiAccessLogsB56A79A3` AWS::Logs::LogGroup (stateful)
- `AiAiApiErrorsAlarm675B8829` AWS::CloudWatch::Alarm
- `AiAiApiFunction4176D655` AWS::Lambda::Function
- `AiAiApiFunctionLogs03E90F2D` AWS::Logs::LogGroup (stateful)
- `AiAiApiFunctionServiceRole2292FA7B` AWS::IAM::Role
- `AiAiApiFunctionServiceRoleDefaultPolicy88F8F7F9` AWS::IAM::Policy
- `AiAiDeadLetterQueueAlarm0EC2BB96` AWS::CloudWatch::Alarm
- `AiAiDefaultStageFA7E03F5` AWS::ApiGatewayV2::Stage (stateful)
- `AiAiHttpApiAiCognitoAuthorizer91841AE3` AWS::ApiGatewayV2::Authorizer
- `AiAiHttpApiCC6FD084` AWS::ApiGatewayV2::Api (stateful)
- `AiAiHttpApiGETv1aihealthAiApiIntegration4549E7A9` AWS::ApiGatewayV2::Integration
- `AiAiHttpApiGETv1aihealthApiPermissionApiScopedamplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiApiFunction3F53F2A7amplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiHttpApiBD5F834140269439` AWS::Lambda::Permission
- `AiAiHttpApiGETv1aihealthB40E0B6B` AWS::ApiGatewayV2::Route
- `AiAiHttpApiGETv1aistatus7395C331` AWS::ApiGatewayV2::Route
- `AiAiPermissionsBoundaryCA31D238` AWS::IAM::ManagedPolicy
- `AiAiRequestsDeadLetterQueue06401B94` AWS::SQS::Queue (stateful)
- `AiAiRequestsDeadLetterQueuePolicy282DD1C0` AWS::SQS::QueuePolicy
- `AiAiRequestsQueueCE49E8DA` AWS::SQS::Queue (stateful)
- `AiAiRequestsQueuePolicyFD1E4C0D` AWS::SQS::QueuePolicy
- `AiAiWorkerErrorsAlarmABC98804` AWS::CloudWatch::Alarm
- `AiAiWorkerFunction866DF77D` AWS::Lambda::Function
- `AiAiWorkerFunctionLogs0555550A` AWS::Logs::LogGroup (stateful)
- `AiAiWorkerFunctionServiceRole6BE0AA07` AWS::IAM::Role
- `AiAiWorkerFunctionServiceRoleDefaultPolicy3BB06907` AWS::IAM::Policy
- `AiAiWorkerFunctionSqsEventSourceamplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiRequestsQueue54E0F6EC5BA84005` AWS::Lambda::EventSourceMapping

outputs/parameters:

- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdauthNestedStackauthNestedStackResourceEB9CD8A9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdauthamplifyAuthUserPool17C3ECEBRef`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdauthNestedStackauthNestedStackResourceEB9CD8A9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdauthamplifyAuthUserPoolAppClient42BDAEF3Ref`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Arn`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Ref`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAlarmTopicA7F6A8E2Ref`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Arn`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Ref`
- create output `AiAiApiUrl6885656B`
- create output `AiAiRequestsDeadLetterQueueUrlDB87EA6D`
- create output `AiAiRequestsQueueUrl6E8DDDC5`
- create output `AiAiSecretPrefix0C5265D8`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiHttpApi4613A821ApiEndpoint`

#### Stack `auth` (changed)

create (1):

- `PlatformOperatorsGroup` AWS::Cognito::UserPoolGroup (stateful)

#### Stack `pml` (changed)

update (15):

- `PmlDashboardFunction630D25DA` AWS::Lambda::Function — Properties.Code
- `PmlExecutionMaintenanceFunction65239A8A` AWS::Lambda::Function — Properties.Code
- `PmlGitHubProcessorFunction6BA624F4` AWS::Lambda::Function — Properties.Code
- `PmlGitHubReconcileFunction5FFB045E` AWS::Lambda::Function — Properties.Code
- `PmlGitHubWebhookFunction72F9A523` AWS::Lambda::Function — Properties.Code
- `PmlHostHealthFunction6F68B904` AWS::Lambda::Function — Properties.Code
- `PmlIngestionFunctionDD2C7EE8` AWS::Lambda::Function — Properties.Code
- `PmlIntegrationProcessorFunction21DE8431` AWS::Lambda::Function — Properties.Code
- `PmlIntegrationReconcileFunction030F91B0` AWS::Lambda::Function — Properties.Code
- `PmlIntegrationWebhookFunction4499F2C6` AWS::Lambda::Function — Properties.Code
- `PmlOrchestratorApiFunction9D51F01B` AWS::Lambda::Function — Properties.Code
- `PmlProcessorFunction89FD472B` AWS::Lambda::Function — Properties.Code
- `PmlQaIngestionFunction867A94BE` AWS::Lambda::Function — Properties.Code
- `PmlQaProcessorFunctionC1D2AD24` AWS::Lambda::Function — Properties.Code
- `PmlRealtimeFunctionAB557E3A` AWS::Lambda::Function — Properties.Code

outputs/parameters:

- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Arn`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Ref`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAlarmTopicA7F6A8E2Ref`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Arn`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Ref`

### Template diff — scenario `worst_case`

Guard: **PASS**

| Stack | Status | Create | Update | Replace-risk | Delete | Outputs +/~/- | Parameters +/~/- |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| root | changed | 1 | 2 | 0 | 0 | 0/1/0 | 0/0/0 |
| ai | new | 26 | 0 | 0 | 0 | 5/0/0 | 7/0/0 |
| auth | changed | 1 | 0 | 0 | 0 | 0/0/0 | 0/0/0 |
| pml | changed | 0 | 16 | 0 | 0 | 5/0/0 | 0/0/0 |

#### Stack `root` (changed)

update (2):

- `auth179371D7` AWS::CloudFormation::Stack (stateful) — Properties.TemplateURL
- `pml90F951FF` AWS::CloudFormation::Stack (stateful) — Properties.TemplateURL

create (1):

- `aiCB353FA3` AWS::CloudFormation::Stack (stateful)

outputs/parameters:

- update output `customOutputs`

#### Stack `ai` (new)

create (26):

- `AiAiApi5xxAlarm8E19B802` AWS::CloudWatch::Alarm
- `AiAiApiAccessLogsB56A79A3` AWS::Logs::LogGroup (stateful)
- `AiAiApiErrorsAlarm675B8829` AWS::CloudWatch::Alarm
- `AiAiApiFunction4176D655` AWS::Lambda::Function
- `AiAiApiFunctionLogs03E90F2D` AWS::Logs::LogGroup (stateful)
- `AiAiApiFunctionServiceRole2292FA7B` AWS::IAM::Role
- `AiAiApiFunctionServiceRoleDefaultPolicy88F8F7F9` AWS::IAM::Policy
- `AiAiDeadLetterQueueAlarm0EC2BB96` AWS::CloudWatch::Alarm
- `AiAiDefaultStageFA7E03F5` AWS::ApiGatewayV2::Stage (stateful)
- `AiAiHttpApiAiCognitoAuthorizer91841AE3` AWS::ApiGatewayV2::Authorizer
- `AiAiHttpApiCC6FD084` AWS::ApiGatewayV2::Api (stateful)
- `AiAiHttpApiGETv1aihealthAiApiIntegration4549E7A9` AWS::ApiGatewayV2::Integration
- `AiAiHttpApiGETv1aihealthApiPermissionApiScopedamplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiApiFunction3F53F2A7amplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiHttpApiBD5F834140269439` AWS::Lambda::Permission
- `AiAiHttpApiGETv1aihealthB40E0B6B` AWS::ApiGatewayV2::Route
- `AiAiHttpApiGETv1aistatus7395C331` AWS::ApiGatewayV2::Route
- `AiAiPermissionsBoundaryCA31D238` AWS::IAM::ManagedPolicy
- `AiAiRequestsDeadLetterQueue06401B94` AWS::SQS::Queue (stateful)
- `AiAiRequestsDeadLetterQueuePolicy282DD1C0` AWS::SQS::QueuePolicy
- `AiAiRequestsQueueCE49E8DA` AWS::SQS::Queue (stateful)
- `AiAiRequestsQueuePolicyFD1E4C0D` AWS::SQS::QueuePolicy
- `AiAiWorkerErrorsAlarmABC98804` AWS::CloudWatch::Alarm
- `AiAiWorkerFunction866DF77D` AWS::Lambda::Function
- `AiAiWorkerFunctionLogs0555550A` AWS::Logs::LogGroup (stateful)
- `AiAiWorkerFunctionServiceRole6BE0AA07` AWS::IAM::Role
- `AiAiWorkerFunctionServiceRoleDefaultPolicy3BB06907` AWS::IAM::Policy
- `AiAiWorkerFunctionSqsEventSourceamplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiRequestsQueue54E0F6EC5BA84005` AWS::Lambda::EventSourceMapping

outputs/parameters:

- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdauthNestedStackauthNestedStackResourceEB9CD8A9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdauthamplifyAuthUserPool17C3ECEBRef`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdauthNestedStackauthNestedStackResourceEB9CD8A9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdauthamplifyAuthUserPoolAppClient42BDAEF3Ref`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Arn`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Ref`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAlarmTopicA7F6A8E2Ref`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Arn`
- create parameter `referencetoamplifyd1963zeeaondu0mainbranch408e1754cdpmlNestedStackpmlNestedStackResourceE19492B9Outputsamplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Ref`
- create output `AiAiApiUrl6885656B`
- create output `AiAiRequestsDeadLetterQueueUrlDB87EA6D`
- create output `AiAiRequestsQueueUrl6E8DDDC5`
- create output `AiAiSecretPrefix0C5265D8`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdaiAiAiHttpApi4613A821ApiEndpoint`

#### Stack `auth` (changed)

create (1):

- `PlatformOperatorsGroup` AWS::Cognito::UserPoolGroup (stateful)

#### Stack `pml` (changed)

update (16):

- `PmlDashboardFunction630D25DA` AWS::Lambda::Function — Properties.Code
- `PmlEmailWorkerFunctionF7CD6999` AWS::Lambda::Function — Properties.Code
- `PmlExecutionMaintenanceFunction65239A8A` AWS::Lambda::Function — Properties.Code
- `PmlGitHubProcessorFunction6BA624F4` AWS::Lambda::Function — Properties.Code
- `PmlGitHubReconcileFunction5FFB045E` AWS::Lambda::Function — Properties.Code
- `PmlGitHubWebhookFunction72F9A523` AWS::Lambda::Function — Properties.Code
- `PmlHostHealthFunction6F68B904` AWS::Lambda::Function — Properties.Code
- `PmlIngestionFunctionDD2C7EE8` AWS::Lambda::Function — Properties.Code
- `PmlIntegrationProcessorFunction21DE8431` AWS::Lambda::Function — Properties.Code
- `PmlIntegrationReconcileFunction030F91B0` AWS::Lambda::Function — Properties.Code
- `PmlIntegrationWebhookFunction4499F2C6` AWS::Lambda::Function — Properties.Code
- `PmlOrchestratorApiFunction9D51F01B` AWS::Lambda::Function — Properties.Code
- `PmlProcessorFunction89FD472B` AWS::Lambda::Function — Properties.Code
- `PmlQaIngestionFunction867A94BE` AWS::Lambda::Function — Properties.Code
- `PmlQaProcessorFunctionC1D2AD24` AWS::Lambda::Function — Properties.Code
- `PmlRealtimeFunctionAB557E3A` AWS::Lambda::Function — Properties.Code

outputs/parameters:

- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Arn`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAccountsTableDCCB1332Ref`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlAlarmTopicA7F6A8E2Ref`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Arn`
- create output `amplifyd1963zeeaondu0mainbranch408e1754cdpmlPmlPlatformTableC1548007Ref`

