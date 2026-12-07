#!/usr/bin/env bash
# Send a JUnit XML report to the Pjs Midnight Labs QA Manager with curl + jq.
#
#   PML_API_KEY=... PML_QA_API_URL=https://<api>/v1/qa/reports ./send-junit.sh reports/junit.xml unit pytest
#
# Optional: PML_PROJECT_ID (required for API keys that are not scoped to a project), PML_ENVIRONMENT
# (dev|staging|prod), WORKFLOW_CONCLUSION. GitHub Actions variables provide commit, branch and run URL.
# The API key is only ever sent in the X-API-Key header; it is never echoed (set +x is enforced).
set -euo pipefail
set +x

FILE="${1:?usage: send-junit.sh <junit.xml> <suite> [framework]}"
SUITE="${2:?suite name required}"
FRAMEWORK="${3:-}"
URL="${PML_QA_API_URL:?PML_QA_API_URL is required}"
: "${PML_API_KEY:?PML_API_KEY is required}"
INLINE_MAX=$((190 * 1024))   # leave room for JSON escaping under the 200 KiB inline limit
RUN_URL=""
if [[ -n "${GITHUB_RUN_ID:-}" && -n "${GITHUB_REPOSITORY:-}" ]]; then
  RUN_URL="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
fi

meta() {
  jq -n \
    --arg suite "$SUITE" --arg framework "$FRAMEWORK" --arg project "${PML_PROJECT_ID:-}" \
    --arg env "${PML_ENVIRONMENT:-}" --arg sha "${GITHUB_SHA:-}" \
    --arg branch "${GITHUB_HEAD_REF:-${GITHUB_REF_NAME:-}}" --arg repo "${GITHUB_REPOSITORY:-}" \
    --arg run_id "${GITHUB_RUN_ID:-}" --arg run_url "$RUN_URL" --arg conclusion "${WORKFLOW_CONCLUSION:-}" '
    {schema_version: "1", suite: $suite, format: "junit"}
    + (if $framework != "" then {framework: $framework} else {} end)
    + (if $project != "" then {project_id: $project} else {} end)
    + (if $env != "" then {environment: $env} else {} end)
    + (if $sha != "" then {commit_sha: $sha} else {} end)
    + (if $branch != "" then {branch: $branch} else {} end)
    + (if $repo != "" then {repository: $repo} else {} end)
    + (if $run_id != "" then {build_id: $run_id, build_url: $run_url,
         workflow: ({run_id: $run_id, run_url: $run_url}
                    + (if $conclusion != "" then {conclusion: $conclusion} else {} end))} else {} end)'
}

post_json() {  # $1 = url, stdin = JSON body; the key is passed via a header file, not the command line
  curl --fail-with-body --silent --show-error --retry 4 --retry-all-errors --retry-delay 2 \
    -H "Content-Type: application/json" -H @<(printf 'X-API-Key: %s\n' "$PML_API_KEY") \
    -H "Idempotency-Key: ${IDEMPOTENCY_KEY}" --data-binary @- "$1"
}

IDEMPOTENCY_KEY="${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}-${SUITE}"
SIZE=$(wc -c < "$FILE")
if (( SIZE <= INLINE_MAX )); then
  meta | jq --rawfile xml "$FILE" '. + {junit_xml: $xml}' | post_json "$URL"
else
  GRANT=$(meta | jq '{format: "junit"} + (if .project_id then {project_id} else {} end)' | post_json "$URL/uploads")
  UPLOAD_ID=$(jq -r .upload_id <<<"$GRANT")
  UPLOAD_URL=$(jq -r .upload.url <<<"$GRANT")
  FORM=()
  while IFS= read -r field; do FORM+=(--form-string "$field"); done < <(jq -r '.upload.fields | to_entries[] | "\(.key)=\(.value)"' <<<"$GRANT")
  curl --fail --silent --show-error --retry 4 "${FORM[@]}" -F "file=@${FILE};type=application/xml" "$UPLOAD_URL"
  meta | jq --arg id "$UPLOAD_ID" '. + {upload_id: $id}' | post_json "$URL"
fi
echo
