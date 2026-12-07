# ADR-0027: No remote shell — fixed command templates mapped to argv on the host

* Status: Accepted (v0.5)

## Context
A website that can make a computer run programs is a remote code execution service. Task descriptions, agent reports,
Trello cards, GitHub issues and QA evidence are untrusted. Provider CLIs offer options that disable their permission
checks.

## Options considered
1. **Send a command line from the website.** Maximum flexibility; equivalent to a remote shell for anyone with the
   account and an injection target for every untrusted field.
2. **Send an argv list.** Removes shell parsing but still lets the website choose any program and flag.
3. **Fixed command templates with closed parameter schemas; argv built on the host from local configuration
   (chosen).**

## Decision
* Execution profiles name one of `COMMAND_TEMPLATES[provider]` (`claude_code_print`, `codex_exec`, `copilot_prompt`,
  `custom_local`, `simulated_*`). Parameters are validated against `PARAMETER_SCHEMAS`; unknown keys are rejected,
  values may not start with `-`, and permission-bypass options do not exist in the schema.
* The Orchestrator maps each template to an argv list in its provider adapter, checks parameters against the local
  configuration (allowed models, tools, sandboxes, permission mode) and refuses any argv containing a known bypass
  option, including locally configured templates. Processes start with `shell=False` in their own process group.
* `custom_local` runs a command defined only in the host's `[custom_adapters]`; the website selects the template, the
  host decides the program.
* The website never chooses a filesystem path: `working_directory_ref` names a repository entry of the local config.
* Copilot CLI flags could not be verified: the provider is opt-in on both sides with an explicit acknowledgement and a
  locally written argv.

## Consequences
+ A compromised account or injected text cannot choose programs, flags or paths.
+ Adding a provider means adding an adapter, not widening the API.
− Less flexibility: new flags need a code change and review.
− The agent itself still acts inside its worktree with whatever its provider allows; templates limit what is started,
  not what the agent does.
