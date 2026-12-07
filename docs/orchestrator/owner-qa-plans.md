# Owner QA test plans (v0.5)

The v0.5 owner test plans test remote orchestration with the platform's own QA Manager, like the
[v0.4 plans](../work/owner-qa-plans.md). `docs/orchestrator/owner-qa-plans.json` contains **31 importable manual test
cases** grouped into seven plans:

| Plan | Cases | Verifies |
| --- | --- | --- |
| **QA-V05-01** Host Registration | 5 | Enrollment tokens (create, list, revoke, single use, expiry), registration with the token on stdin, heartbeats and computed status, resources without personal data, credential rotation, revocation and deregistration |
| **QA-V05-02** Agent Configuration | 4 | Execution profiles with fixed templates and validated parameters, agent profiles, provider configuration on the host (no bypass options, Copilot CLI opt-in), account/project/host/local execution restrictions |
| **QA-V05-03** Remote Job Execution | 5 | Job creation, prompt review and approval bound to the prompt, dispatch and claim, monitoring and logs, completion that never verifies the task, cancellation, an optional explicitly authorized real-provider run, automatic dispatch opt-in |
| **QA-V05-04** Job Recovery | 4 | Host restart → Recovery Required and reconciliation, network loss and lease fencing, process failure and timeout with retry, offline hosts and flagged jobs |
| **QA-V05-05** Worktree Management | 4 | One worktree and branch per job, branch conflict refusal, dirty worktree protection, owner worktrees untouched, dry-run cleanup that keeps branches |
| **QA-V05-06** Security | 5 | Account isolation, rejection of foreign credentials, replays and stale timestamps, credential file permissions and redaction, emergency stop and kill switches, prompt injection treated as data |
| **QA-V05-07** Integrated Development Lifecycle | 4 | Requirement → task → assignment → approved remote job → GitHub → QA → corrective task → verification by a person, recommendations and notifications |

Every case has the tags `owner-qa`, `qa-v05`, its plan tag (`qa-v05-01` … `qa-v05-07`) and an area tag (`hosts`,
`agents`, `jobs`, `recovery`, `worktrees`, `security`, `lifecycle`; plus `smoke`, `isolation` or `real-provider` where
relevant). Its `feature` is the plan name and `source_paths` list the code it exercises, so
[regression rules](../qa-manager/regression.md) can recommend the cases when those files change.

**Nothing is seeded automatically.** The plans exist in your account only after you import them. Most cases use the
**simulated provider** and need a real enrolled host (your own Linux or WSL machine). The real-provider case
(QA-V05-03, tag `real-provider`) is optional and incurs provider charges; none of these cases were executed against a
deployed environment by the automated tests.

## 1. Import the cases

The file uses the QA Manager JSON import format (an array of test cases; see [test cases](../qa-manager/test-cases.md)).

1. Choose the project that represents the platform itself, for example *Pjs Midnight Labs*.
2. Open **QA → Test Cases**, make sure that project is selected, and choose **Import**.
3. Keep the format **JSON**, choose `docs/orchestrator/owner-qa-plans.json` (or paste its contents), and press
   **Import**.
4. The result should read *31 created, 0 updated, 0 skipped* with no errors.

The rows have no `case_id`, so importing twice creates the cases twice. To update imported cases, export them, edit the
export and import that file instead.

With the API (signed in; the dashboard sends your access token):

```bash
jq -Rs '{format: "json", content: .}' docs/orchestrator/owner-qa-plans.json \
  | curl -s -X POST "$PML_API/v1/qa/projects/$PROJECT_ID/cases/import" \
      -H "Authorization: Bearer $ACCESS_TOKEN" -H 'Content-Type: application/json' --data-binary @- \
  | tee import-result.json | jq '.data | {created, updated, skipped, errors}'
```

## 2. Create the seven plans

In the UI: **QA → Test Plans → New plan**, name it *QA-V05-01 Host Registration*, target release `v0.5.0`, then on the
plan page search for `qa-v05-01` (the search matches tags), add every result in file order, and set the plan to
*ready*. Repeat for `qa-v05-02` … `qa-v05-07`.

With the API, selecting cases by tag from the import result (case ids are returned in file order):

```bash
for n in 01 02 03 04 05 06 07; do
  name=$(jq -r --arg t "qa-v05-$n" '[.[] | select(.tags | index($t))][0].feature' docs/orchestrator/owner-qa-plans.json)
  ids=$(jq -c --arg t "qa-v05-$n" --slurpfile r import-result.json \
    '[to_entries[] | select(.value.tags | index($t)) | $r[0].data.case_ids[.key]]' docs/orchestrator/owner-qa-plans.json)
  curl -s -X POST "$PML_API/v1/qa/projects/$PROJECT_ID/plans" \
    -H "Authorization: Bearer $ACCESS_TOKEN" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg name "$name" --argjson ids "$ids" '{name: $name, target_release: "v0.5.0", case_ids: $ids}')" \
    | jq -r '.data.plan_id'
done
```

## 3. Run the plans

Prepare one test host with the [simulated demo configuration](samples.md), a disposable repository clone and a test
project. Start a run per plan, record the deployed commit and environment, and execute the cases. Suggested order:
01 → 02 → 03 → 05 → 04 → 06 → 07. Record results in the [owner QA checklist](owner-qa-checklist.md).

## Notes

* Importing the cases is plain data: it never changes execution settings, enrolls hosts or creates jobs.
* Recovery and security cases deliberately stop services, disconnect networks and trigger the emergency stop: use a
  test host and project, and clear the emergency stop afterwards.
* The isolation case needs a second account.
* Never paste credentials or enrollment tokens into test results, defects or evidence.
