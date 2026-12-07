# ADR-0024: Outbound-only host Orchestrator with its own API and host credentials

* Status: Accepted (v0.5)

## Context
v0.5 runs AI development agents on computers the owner controls (Linux, WSL, EC2). The platform must tell those
computers what to run and learn what happened, without public inbound ports, SSH from Midnight Labs, internet-facing
shell services, public host IPs or AWS credentials on every host. Hosts are often behind NAT, on laptops or WSL, and
go to sleep.

## Options considered
1. **Push to hosts** (SSH, an agent listening on a port, a tunnel service). Requires inbound reachability or a third
   party relay, and gives the cloud side a shell-like capability.
2. **Hosts read SQS directly with IAM credentials.** Simple dispatch, but every host would hold AWS credentials, queue
   semantics do not express leases or per-host eligibility, and revocation means IAM changes.
3. **Hosts poll a dedicated HTTPS API with host-scoped credentials (chosen).**

## Decision
* A Python package, `pml-orchestrator` (standard library only), runs on the host and initiates every connection:
  register, config, heartbeat, claim, lease renewal, events, complete, worktree reports, rotation, unregister.
* The host API (`/v1/orchestrator/*`) is served by its own Lambda (`orchestrator_api.handler`) on the existing HTTP
  API, without the Cognito authorizer. It accepts only host credentials (`pmlh_<key_id>_<secret>`, hash stored in a
  global `HOSTKEY#` lookup) — and enrollment tokens on `register` only. Reporting API keys and Cognito tokens are
  rejected; host credentials are rejected by the reporting API.
* Enrollment uses short-lived single-use tokens consumed in the same transaction that creates the host.
* Mutating requests carry `X-PML-Request-Id` (replay guard) and `X-PML-Timestamp` (±300 s).
* Job state lives in DynamoDB; hosts never see SQS, DynamoDB or AWS credentials.
* Host credentials authorize only that host, its queue and the jobs leased to it.

## Consequences
+ No inbound connectivity, works behind NAT/WSL/laptops; nothing to expose on hosts.
+ Revocation, rotation and replay protection are application-level and immediate.
+ The host API is a documented contract other runners can implement.
− Polling adds latency (poll interval, default 15 s) and a small per-host request cost ([costs](../../orchestrator/costs.md)).
− The platform cannot reach a host that stopped polling; leases and maintenance evaluators handle that (ADR-0025).
