# Automatic deployments (GitHub Actions → AWS → Amplify)

Every push to `main` runs `.github/workflows/deploy.yml`:

1. backend tests and template lint (the deploy stops if they fail);
2. `sam build` + `sam deploy` of `template.yaml` to stack **`pjsmidnightlabs-prod`** in **`us-west-1`**;
3. copies the stack outputs into the Amplify branch's environment variables (`VITE_API_URL`, `VITE_REPORT_API_URL`,
   `VITE_AWS_REGION`, `VITE_COGNITO_USER_POOL_ID`, `VITE_COGNITO_USER_POOL_CLIENT_ID`), keeping any other variables;
4. applies the SPA rewrite rule (`deploy/amplify-rewrites.json`) and security headers
   (`deploy/amplify-custom-headers.yml`) to the Amplify app if they differ;
5. if the variables changed, starts an Amplify release so the website is rebuilt with them.

Amplify still builds the website itself on every push. The workflow only supplies the backend and its configuration.
The API's CORS origin is set automatically to `https://<branch>.<amplify default domain>`.

GitHub signs in to AWS with OIDC: there are **no AWS keys in GitHub**. The deploy role can only be assumed by jobs in
this repository's `production` environment, and it can only create or update the `pjsmidnightlabs-prod` stack through a
separate CloudFormation execution role.

## One-time setup (≈10 minutes, AWS console)

1. **Create the bootstrap stack.** In the AWS console, switch to **US West (N. California) us-west-1**, then
   CloudFormation → *Create stack* → *With new resources* → *Upload a template file* →
   `deploy/github-deploy-bootstrap.yaml`. Stack name: `pjsmidnightlabs-github-bootstrap`.
   * `CreateOidcProvider`: leave `true` unless IAM → Identity providers already lists
     `token.actions.githubusercontent.com` (then choose `false`).
   * `AmplifyAppId`: `d1963zeeaondu0` (from your Amplify build log; change it if that is wrong).
   * Tick *I acknowledge that AWS CloudFormation might create IAM resources with custom names*, then create.
   * When it finishes, copy the **`DeployRoleArn`** output.
2. **Create the GitHub environment.** GitHub → repository → *Settings* → *Environments* → *New environment* →
   `production`. Optional but recommended: *Deployment branches* → *Selected branches* → `main`; optionally add
   yourself as a *Required reviewer* to approve each deployment.
3. **Add repository variables.** *Settings* → *Secrets and variables* → *Actions* → *Variables* tab:

   | Variable | Value | Required |
   | --- | --- | --- |
   | `AWS_DEPLOY_ROLE_ARN` | the `DeployRoleArn` output | yes |
   | `ALARM_EMAIL` | address for CloudWatch alarm e-mails | recommended |
   | `AMPLIFY_REGION` | region of your Amplify app, if not `us-west-1` | if different |
   | `AMPLIFY_APP_ID` / `AMPLIFY_BRANCH` | defaults `d1963zeeaondu0` / `main` | only to override |
   | `EXTRA_ALLOWED_ORIGINS` | extra comma-separated site origins, e.g. a custom domain | optional |

   These are not secrets (they are identifiers), so *Variables* is correct.
4. **Run it.** *Actions* → *Deploy backend (prod)* → *Run workflow* (or push to `main`). The first run creates the stack
   (~3–5 minutes), sets the Amplify variables and starts an Amplify release. The site is live when that Amplify build
   succeeds.
5. If you set `ALARM_EMAIL`, confirm the SNS subscription e-mail.

## Notes

* Production resources (user pool, tables) have deletion protection and are retained if the stack is deleted.
* To see what changed in a deployment, open the workflow run's *SAM deploy* step (it prints the change set).
* The workflow never touches the legacy `pjsmidnightlabs` S3 bucket or the old V1 stack.
* Manual deployment remains possible ([aws.md](aws.md)); use the same stack name so both paths manage one stack.
