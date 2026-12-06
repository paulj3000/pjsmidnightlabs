# Pjs Midnight Labs — Agent Monitor

A dependency-free static dashboard hosted on AWS Amplify, backed by a read-only Lambda and HTTP API. No login, database, Cognito, or browser AWS credentials. The existing S3 bucket is not created or modified.

**Security:** the API and website are public. Anyone who discovers the API URL can read all matching agent logs, including commands and summaries. Keep secrets and sensitive material out of these reports. CORS is not access control. If that exposure is unacceptable, do not deploy this unauthenticated API; use a private access mechanism instead.

## Deploy

Prerequisites: AWS CLI credentials, AWS SAM CLI, Python 3.12, a Git repository, and permission to create CloudFormation, Lambda, IAM and API Gateway resources. Determine the existing bucket region with `aws s3api get-bucket-location --bucket pjsmidnightlabs` (null means us-east-1). Use that region below.

```sh
sam build
sam deploy --guided
```

Choose stack name `pjsmidnightlabs-agent-monitor`, the bucket's region, and default LogBucket `pjsmidnightlabs`. Confirm IAM role creation and the intentionally unauthenticated API. Copy the `ApiUrl` stack output. Verify `curl "$API_URL/reports"` (set API_URL to the output first).

Push this directory to a Git repository. In AWS Amplify Hosting, create an app, connect that repository and select the branch to deploy. Set the Amplify build environment variable `REPORTS_API_URL` to the stack output (no trailing slash required). Amplify uses the included `amplify.yml`; deploy. No SPA rewrite is needed because routes use URL hashes. Alternatively set the URL in `site/config.js`, zip the contents of `site/` (not the directory itself), and manually deploy the ZIP to Amplify Hosting.

If the bucket uses a customer-managed KMS key, grant the Lambda role `kms:Decrypt` for that key. Cross-account buckets need an appropriate bucket policy. Do not disable S3 Block Public Access.

## Behavior

The list endpoint paginates S3 objects under `agents/` and accepts exactly `agents/{project}/{agent}/{filename}.json`. The detail endpoint reads one such file, up to 2 MB. Project cards list counts; agent cards display the state of their latest S3-modified report; agent pages list all reports and their states. Detail pages show all supplied fields, ordered activity, summary as safe plain text, and expandable raw JSON. Timestamps display in the browser's timezone. Refresh runs every 60 seconds and a manual button is provided; failed refreshes retain the previous successful view on the same route. No writes to S3 or Trello/GitHub.

The browser reads report contents only for the selected view. Large collections may need pagination or a cached index; API Gateway response size and Lambda duration impose limits. Public requests incur AWS charges; the API has basic throttling but no per-user quota. Set a billing budget.

## Validation

`node --check site/app.js` and `python -m py_compile backend/app.py` check syntax. Live AWS deployment and browser integration must be verified in your account. Test multiple projects, multiple reports per agent, invalid JSON, empty prefixes, and an overwritten report appearing after 60 seconds.
