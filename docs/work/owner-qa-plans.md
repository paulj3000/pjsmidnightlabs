# Owner QA test plans (v0.4)

The v0.4 owner test plans test Pjs Midnight Labs with its own QA Manager, the same way as the v0.3
[self-test plan](../qa-manager/self-test-plan.md). `docs/work/owner-qa-plans.json` contains **27 importable manual
test cases** grouped into five plans:

| Plan | Cases | Verifies |
| --- | --- | --- |
| **QA-V04-01** Task Management | 8 | Task creation and edits, assignments, status transitions and policy, verification and completion, comments, duplicate/archive/bulk, board (drag and drop and keyboard), dependencies, account isolation |
| **QA-V04-02** Requirements Management | 5 | Requirement creation and versioning, workflow, task associations and the verification rule, traceability, milestone progress |
| **QA-V04-03** Trello Integration | 6 | Read-only connection, board binding and import, synchronization, field ownership and conflicts, gated write operations, revocation and disconnect |
| **QA-V04-04** GitHub Issues Integration | 3 | Issue listing and import, issue/pull request/commit correlation, read-only permissions and the issue draft fallback |
| **QA-V04-05** Defect Workflow | 5 | Failed QA → defect → corrective task → development → retest → verification, and optional external links |

Every case has the tags `owner-qa`, `qa-v04`, its plan tag (`qa-v04-01` … `qa-v04-05`) and an area tag (`tasks`,
`requirements`, `trello`, `github-issues`, `defects`, `isolation`), and its `feature` is the plan name. Cases list the
repository `source_paths` they exercise, so [regression rules](../qa-manager/regression.md) can recommend them when
those files change.

**Nothing is seeded automatically.** The plans exist in your account only after you import them, using the steps
below. Trello cases need a real Trello account; they are the only part of v0.4 that the automated tests could not
verify against the real service.

## 1. Import the cases

The file uses the same JSON import format as `docs/qa-manager/self-test-cases.json` (an array of test cases; see
[test cases](../qa-manager/test-cases.md)).

1. Choose the project that represents the platform itself, for example *Pjs Midnight Labs*.
2. Open **QA → Test Cases**, make sure that project is selected, and choose **Import**.
3. Keep the format **JSON**, choose `docs/work/owner-qa-plans.json` from a checkout of the repository (or paste its
   contents), and press **Import**.
4. The result should read *27 created, 0 updated, 0 skipped* with no errors.

The rows have no `case_id`, so importing the file twice creates the cases twice. To update cases you already
imported, export them, edit the export and import that file instead (rows with a `case_id` update existing cases).

With the API (signed in; the dashboard sends your access token):

```bash
jq -Rs '{format: "json", content: .}' docs/work/owner-qa-plans.json \
  | curl -s -X POST "$PML_API/v1/qa/projects/$PROJECT_ID/cases/import" \
      -H "Authorization: Bearer $ACCESS_TOKEN" -H 'Content-Type: application/json' --data-binary @- \
  | tee import-result.json | jq '.data | {created, updated, skipped, errors}'
```

## 2. Create the five plans

In the UI:

1. Open **QA → Test Plans → New plan**, name it *QA-V04-01 Task Management*, set the target release `v0.4.0`, the
   environment and yourself as tester, and create it.
2. On the plan page, search for `qa-v04-01` (the search matches tags) and add every result. Order them as in the
   file.
3. Repeat for `qa-v04-02` … `qa-v04-05` with the plan names from the table above.
4. Set each plan's status to *ready*.

With the API, the cases can be selected by tag from the file itself, because the import returns `case_ids` in file
order:

```bash
for n in 01 02 03 04 05; do
  name=$(jq -r --arg t "qa-v04-$n" '[.[] | select(.tags | index($t))][0].feature' docs/work/owner-qa-plans.json)
  ids=$(jq -c --arg t "qa-v04-$n" --slurpfile r import-result.json \
    '[to_entries[] | select(.value.tags | index($t)) | $r[0].data.case_ids[.key]]' docs/work/owner-qa-plans.json)
  curl -s -X POST "$PML_API/v1/qa/projects/$PROJECT_ID/plans" \
    -H "Authorization: Bearer $ACCESS_TOKEN" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg name "$name" --argjson ids "$ids" '{name: $name, target_release: "v0.4.0", case_ids: $ids}')" \
    | jq -r '.data.plan_id'
done
```

## 3. Run the plans

Start a run per plan (**Start run**), record the commit you deployed and the environment, and execute the cases.
Failed cases can raise defects, and those defects can create corrective tasks: QA-V04-05 itself exercises that loop.
Record the overall result and date in the [owner QA checklist](owner-qa-checklist.md).

## Notes

* The cases are plain data: importing them never changes settings or creates tasks, connections or webhooks.
* Cases referring to Trello assume a disposable test board. Write cases enable writes only for the duration of the
  test; turn writes off again afterwards.
* The account isolation case needs a second account.
