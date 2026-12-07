#!/usr/bin/env bash
# Read-only verification of a Pjs Midnight Labs deployment.
#
#   scripts/verify_deployment.sh web  [https://pjsmidnightlabs.com]     # public website + public API probes (no AWS creds)
#   scripts/verify_deployment.sh aws  [region] [branch]                 # AWS inventory (read-only IAM policy, see
#                                                                       # docs/deployment/verification-v0.5.1.md)
#
# Nothing here signs in, signs up, enrolls a host, posts a report, sends a webhook, or reads a secret value.
# Every HTTP call is GET/HEAD/OPTIONS without credentials; every AWS call is List*/Describe*/Get* (never
# secretsmanager:GetSecretValue). Exit code: number of failed checks in `web` mode (0 = all good).
set -uo pipefail

mode="${1:-web}"
fails=0
pass() { printf '  PASS  %s\n' "$*"; }
fail() { printf '  FAIL  %s\n' "$*"; fails=$((fails + 1)); }
info() { printf '  INFO  %s\n' "$*"; }

web() {
  local base="${1:-https://pjsmidnightlabs.com}"
  base="${base%/}"
  local tmp
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN
  echo "== Website $base ($(date -u +%FT%TZ))"

  curl -sS -D "$tmp/h" -o "$tmp/index.html" "$base/" || { fail "GET $base/ failed"; return; }
  grep -qE '^HTTP/[0-9.]+ 200' "$tmp/h" && pass "home 200" || fail "home not 200: $(head -1 "$tmp/h")"

  echo "-- security headers on /"
  local h
  for h in strict-transport-security x-content-type-options x-frame-options referrer-policy permissions-policy; do
    if grep -qi "^$h:" "$tmp/h"; then pass "$(grep -i "^$h:" "$tmp/h" | tr -d '\r' | cut -c1-140)"; else fail "missing $h"; fi
  done
  # v0.5.1 ships the CSP in report-only mode first (customHttp.yml); either form passes, report-only is noted.
  if grep -qi '^content-security-policy:' "$tmp/h"; then
    pass "CSP enforced"
  elif grep -qi '^content-security-policy-report-only:' "$tmp/h"; then
    pass "CSP present in report-only mode (enforce after a clean signed-in session)"
  else
    fail "missing content-security-policy (enforced or report-only)"
  fi
  grep -iE '^content-security-policy(-report-only)?:' "$tmp/h" | grep -q "frame-ancestors 'none'" &&
    pass "CSP frame-ancestors 'none'" || info "CSP frame-ancestors not set (X-Frame-Options covers legacy browsers)"
  info "index.html $(grep -i '^cache-control:' "$tmp/h" | tr -d '\r')"

  echo "-- SPA deep links (expect 200, no trailing-slash redirect)"
  local p code final
  for p in /docs /docs/orchestrator /docs/tasks /docs/integrations/trello /agents/example /does-not-exist; do
    read -r code final < <(curl -sS -L -o /dev/null -w '%{http_code} %{url_effective}' "$base$p")
    if [ "$code" = 200 ] && [ "$final" = "$base$p" ]; then pass "$p -> 200"; else fail "$p -> $code at $final"; fi
  done

  echo "-- static asset caching"
  local js
  js="$(grep -oE '/assets/index-[A-Za-z0-9_-]+\.js' "$tmp/index.html" | head -1)"
  if [ -n "$js" ]; then
    curl -sS -D "$tmp/jh" -o "$tmp/bundle.js" "$base$js"
    grep -i '^cache-control:' "$tmp/jh" | grep -q immutable &&
      pass "$js cache-control immutable" || fail "$js $(grep -i '^cache-control:' "$tmp/jh" | tr -d '\r')"
    echo "-- deployed version markers (inference, not proof)"
    local s
    for s in 'Remote orchestration' 'Readiness' 'Trello' 'Orchestrator'; do
      grep -q "$s" "$tmp/bundle.js" && pass "bundle contains '$s'" || fail "bundle lacks '$s'"
    done
    local api
    api="$(grep -oE 'api_url:`https://[a-z0-9]+\.execute-api\.[a-z0-9-]+\.amazonaws\.com' "$tmp/bundle.js" | head -1 | sed 's/api_url:`//')"
    [ -z "$api" ] && api="$(grep -oE 'https://[a-z0-9]+\.execute-api\.[a-z0-9-]+\.amazonaws\.com' "$tmp/bundle.js" | head -1)"
    if [ -n "$api" ]; then
      info "API endpoint from bundle: $api"
      api_checks "$api" "$base"
    else
      fail "no API endpoint found in bundle"
    fi
  else
    fail "no /assets/index-*.js in index.html"
  fi

  echo "-- www and http"
  local www="${base/https:\/\//https://www.}"
  read -r code final < <(curl -sS -L -o /dev/null -w '%{http_code} %{url_effective}' "$www/")
  info "$www/ -> $code at $final (choose one canonical host; redirect the other)"
  read -r code final < <(curl -sS -o /dev/null -w '%{http_code} %{redirect_url}' "${base/https:/http:}/" 2>/dev/null || echo "n/a")
  info "http:// -> $code $final (expect 301 to https)"
  echo "== web checks finished: $fails failure(s)"
}

api_checks() {
  local api="$1" origin="$2" p code
  echo "-- API route presence (no credentials: 401 = route deployed, 404 = route missing)"
  for p in /v1/account /v1/qa/overview /v1/projects/x/tasks /v1/execution/settings /v1/orchestrator/config; do
    code="$(curl -sS -o /dev/null -w '%{http_code}' "$api$p")"
    [ "$code" = 401 ] && pass "GET $p -> 401" || fail "GET $p -> $code"
  done
  code="$(curl -sS -o /dev/null -w '%{http_code}' "$api/v1/route-that-does-not-exist")"
  [ "$code" = 404 ] && pass "unknown route -> 404" || fail "unknown route -> $code"

  echo "-- CORS preflight"
  local o acao
  for o in "$origin" "https://evil.example.com"; do
    acao="$(curl -sS -o /dev/null -D - -X OPTIONS -H "Origin: $o" -H 'Access-Control-Request-Method: GET' \
      -H 'Access-Control-Request-Headers: authorization,content-type' "$api/v1/account" |
      grep -i '^access-control-allow-origin:' | tr -d '\r' | awk '{print $2}')"
    if [ "$o" = "$origin" ]; then
      [ "$acao" = "$o" ] && pass "preflight allows $o" || fail "preflight for $o returned '${acao:-none}'"
    else
      [ -z "$acao" ] && pass "preflight does not allow $o" || fail "preflight allows foreign origin $o ($acao)"
    fi
  done
}

aws_inventory() {
  local r="${1:-us-west-1}" branch="${2:-main}" env="prod"
  echo "== AWS inventory region=$r branch=$branch ($(date -u +%FT%TZ))"
  aws sts get-caller-identity --output table || return 1

  echo "-- Amplify app, branch, last jobs, domain, hosting headers/rewrites"
  local app
  app="$(aws amplify list-apps --region "$r" --query "apps[?contains(name,'pjsmidnightlabs') || contains(name,'midnight')].appId | [0]" --output text)"
  if [ -z "$app" ] || [ "$app" = None ]; then
    aws amplify list-apps --region "$r" --query 'apps[].[appId,name,defaultDomain]' --output table
    echo "Set AMPLIFY_APP_ID and rerun"; app="${AMPLIFY_APP_ID:-}"
  fi
  if [ -n "$app" ]; then
    aws amplify get-app --region "$r" --app-id "$app" \
      --query 'app.{name:name,defaultDomain:defaultDomain,platform:platform,customHeaders:customHeaders,customRules:customRules}'
    aws amplify get-branch --region "$r" --app-id "$app" --branch-name "$branch" \
      --query 'branch.{stage:stage,activeJobId:activeJobId,backend:backend,updateTime:updateTime}'
    aws amplify list-jobs --region "$r" --app-id "$app" --branch-name "$branch" --max-items 5 \
      --query 'jobSummaries[].[jobId,status,commitId,commitTime,endTime]' --output table
    aws amplify list-domain-associations --region "$r" --app-id "$app" \
      --query 'domainAssociations[].{domain:domainName,status:domainStatus,subDomains:subDomains[].[subDomainSetting.prefix,verified]}'
  fi

  echo "-- CloudFormation stacks and pml outputs"
  aws cloudformation describe-stacks --region "$r" \
    --query "Stacks[?starts_with(StackName,'amplify-')].[StackName,StackStatus,LastUpdatedTime]" --output table
  local pml
  pml="$(aws cloudformation describe-stacks --region "$r" \
    --query "Stacks[?starts_with(StackName,'amplify-') && contains(StackName,'-pml')] | [0].StackName" --output text)"
  [ -n "$pml" ] && [ "$pml" != None ] && aws cloudformation describe-stacks --region "$r" --stack-name "$pml" \
    --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output table

  echo "-- Cognito"
  aws cognito-idp list-user-pools --region "$r" --max-results 60 --query 'UserPools[].[Id,Name,Status]' --output table

  echo "-- API Gateway (HTTP API routes; v0.5 expects 243)"
  local api
  for api in $(aws apigatewayv2 get-apis --region "$r" --query "Items[?ProtocolType=='HTTP'].ApiId" --output text); do
    printf '  %s %s routes=%s\n' "$api" \
      "$(aws apigatewayv2 get-api --region "$r" --api-id "$api" --query Name --output text)" \
      "$(aws apigatewayv2 get-routes --region "$r" --api-id "$api" --query 'length(Items)' --output text)"
    aws apigatewayv2 get-api --region "$r" --api-id "$api" --query CorsConfiguration
  done

  echo "-- Lambda (pjsmidnightlabs-$env-*)"
  aws lambda list-functions --region "$r" \
    --query "Functions[?starts_with(FunctionName,'pjsmidnightlabs-$env-')].[FunctionName,Runtime,LastModified]" --output table

  echo "-- DynamoDB"
  aws dynamodb list-tables --region "$r" --query "TableNames[?starts_with(@,'pml-')]" --output text
  aws dynamodb describe-table --region "$r" --table-name pml-platform \
    --query 'Table.{status:TableStatus,deletionProtection:DeletionProtectionEnabled,items:ItemCount,gsis:GlobalSecondaryIndexes[].IndexName}'
  aws dynamodb describe-continuous-backups --region "$r" --table-name pml-platform \
    --query 'ContinuousBackupsDescription.PointInTimeRecoveryDescription.PointInTimeRecoveryStatus' --output text

  echo "-- SQS depth (DLQs must be 0)"
  local q
  for q in $(aws sqs list-queues --region "$r" --queue-name-prefix pjsmidnightlabs --query 'QueueUrls[]' --output text); do
    printf '  %-90s %s\n' "$q" "$(aws sqs get-queue-attributes --region "$r" --queue-url "$q" \
      --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible \
      --query 'Attributes.[ApproximateNumberOfMessages,ApproximateNumberOfMessagesNotVisible]' --output text)"
  done

  echo "-- CloudWatch alarms"
  aws cloudwatch describe-alarms --region "$r" --alarm-name-prefix "pjsmidnightlabs-$env-" \
    --query 'MetricAlarms[].[AlarmName,StateValue]' --output table

  echo "-- Secrets Manager (names only, never values)"
  aws secretsmanager list-secrets --region "$r" --filters "Key=name,Values=pjsmidnightlabs/$env/" \
    --query 'SecretList[].[Name,LastChangedDate]' --output table
}

case "$mode" in
  web) web "${2:-}" ;;
  aws) aws_inventory "${2:-}" "${3:-}" ;;
  *) echo "usage: $0 web [baseUrl] | aws [region] [branch]" >&2; exit 2 ;;
esac
exit "$fails"
