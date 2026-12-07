# Optional AWS EC2 development host

You can run the Orchestrator on an EC2 instance in **your own** AWS account, for example to keep agents off your
laptop. Midnight Labs does not create, deploy or manage this instance: the platform's Amplify stack contains no EC2
resources, and nothing here was deployed or tested on EC2 for this release. Treat this page as a recommended setup.

## Design

* **No inbound ports.** The Orchestrator only makes outbound HTTPS requests; the security group needs **no inbound
  rules at all**.
* **No SSH.** Use AWS Systems Manager Session Manager for shell access (no key pairs, no port 22, sessions logged).
* **Outbound only:** HTTPS (443) to the Midnight Labs API, your Git host, your AI provider and package mirrors.
  Restrict further with a NAT gateway or proxy allowlist if you need to.
* **No AWS credentials for the Orchestrator.** It authenticates with its host credential. The instance profile should
  allow Session Manager and nothing that the agents could misuse.

## Steps

1. **Instance role** — create a role for EC2 with only the managed policy `AmazonSSMManagedInstanceCore` (add
   CloudWatch agent permissions only if you want them). Do **not** attach broad policies: any agent on the instance can
   use the instance role through the metadata service.
2. **Security group** — no inbound rules; outbound TCP 443 (and 22 to your Git host only if you use SSH remotes; HTTPS
   remotes avoid it).
3. **Launch** — Amazon Linux 2023 or Ubuntu LTS, `t3.large`/`t4g.large` or larger depending on your builds, 50 GB+
   gp3, IMDSv2 required (`HttpTokens=required`) and hop limit 1, encrypted EBS, no public IP if you have a NAT gateway
   or VPC endpoints (otherwise a public IP with no inbound rules is acceptable).
4. **Connect** — `aws ssm start-session --target <instance-id>`.
5. **Install** — create an unprivileged user (for example `pml-agent`), install Python 3.11+, Git and the AI CLIs as
   that user, then follow [installation](installation.md) and [Linux and systemd](linux-systemd.md) with
   `loginctl enable-linger pml-agent`.
6. **Register** — paste the enrollment token into the Session Manager shell with `pml-orchestrator register
   --token-stdin`. Never put it in user data, tags, Parameter Store or the AMI.
7. **Git access** — a deploy key or fine-grained token limited to the repositories this host works on.

### Hardening the metadata service

Agents run as a local user and can query the instance metadata service. With IMDSv2 and hop limit 1, a container on
the host cannot reach it; a process on the host still can. Keep the instance role minimal, or block metadata access for
the agent user:

```bash
sudo iptables -A OUTPUT -m owner --uid-owner pml-agent -d 169.254.169.254 -j REJECT
```

(Session Manager uses the SSM agent running as root, so it is not affected.)

## Costs (us-east-1 list prices, on-demand, December 2026 — check the AWS Pricing Calculator)

| Item | Estimate |
| --- | --- |
| `t3.large` (2 vCPU, 8 GiB) running 24×7 | ≈ $60/month; ≈ $20/month at 8 h × 22 days |
| `t4g.large` (arm64) running 24×7 | ≈ $49/month (check your AI CLIs support arm64) |
| 50 GB gp3 | ≈ $4/month |
| Public IPv4 address | ≈ $3.60/month while assigned |
| NAT gateway (if used instead of a public IP) | ≈ $33/month + data processing — often more than the instance |
| Session Manager | No additional charge for standard sessions |
| Data transfer out | Usually small (Git pushes, API calls); first 100 GB/month free across the account |

Stop the instance when it is not needed: the host then shows *offline*; queued jobs wait (and expire after 7 days).
Stopping it while a job runs makes that job *Recovery Required*.

## Removing the host

1. Disable execution for the host on the website, wait for running jobs to finish (or cancel them).
2. `pml-orchestrator unregister --yes` on the instance, or **Deregister** on the host detail page.
3. Terminate the instance; delete the role and security group if unused.
