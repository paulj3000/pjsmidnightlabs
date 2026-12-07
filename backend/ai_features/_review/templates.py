"""AI workflow templates and the integrated development lifecycle (spec sections 44-45).

Templates are **declarative, read-only data**: an ordered list of steps, each of a fixed step type from
``STEP_TYPES`` (no scripts, no expressions, nothing executable), with the platform component that performs it and
whether it is deterministic, AI-assisted (advisory: produces a run or pending recommendations) or a human decision.
The platform never runs a template automatically; it is guidance plus links to the existing pages and endpoints.
``validate`` enforces the safety rules: known step types only, every AI step bounded (at most ``MAX_AI_STEPS`` per
template), no step that starts another template (so no circular or recursive AI workflows), and a human decision
before anything that changes work or releases.

Per-project customization is an extension point (docs/ai/workflow-templates.md): a future version would store a
validated copy per project using the same ``validate``.
"""

from __future__ import annotations

from typing import Any

MAX_STEPS = 20
MAX_AI_STEPS = 6
# step type -> (kind, platform component). Kinds: deterministic | ai_assisted | human
STEP_TYPES: dict[str, tuple[str, str]] = {
    "describe_feature": ("human", "Owner"),
    "ai_requirements": ("ai_assisted", "pm.requirements"),
    "approve_requirements": ("human", "Requirements (Task Manager)"),
    "ai_development_plan": ("ai_assisted", "pm.development_plan"),
    "ai_dependencies": ("ai_assisted", "pm.risks"),
    "ai_agent_assignment": ("ai_assisted", "coord.agent_coordinator"),
    "ai_prompts": ("ai_assisted", "coord.prompt_generator"),
    "approve_plan": ("human", "Recommendation Center"),
    "orchestrator_jobs": ("human", "Orchestrator (submit + approval)"),
    "agent_development": ("deterministic", "Orchestrator jobs on connected hosts"),
    "github_changes": ("deterministic", "GitHub Manager (sync)"),
    "automated_tests": ("deterministic", "QA Manager automated reports / GitHub checks"),
    "ai_code_review": ("ai_assisted", "review.code"),
    "ai_security_review": ("ai_assisted", "review.security"),
    "ai_architecture_review": ("ai_assisted", "review.architecture"),
    "ai_regression": ("ai_assisted", "QA regression recommendations"),
    "corrective_recommendations": ("ai_assisted", "Recommendation Center (pending task proposals)"),
    "approve_corrections": ("human", "Recommendation Center"),
    "independent_verification": ("deterministic", "Verification ledger (review verification)"),
    "manual_qa": ("human", "QA Manager manual runs"),
    "release_gates": ("deterministic", "QA Manager release readiness assessment"),
    "ai_release_readiness": ("ai_assisted", "review.release_readiness (advisory)"),
    "release_decision": ("human", "QA Manager owner approval"),
    "ai_report": ("ai_assisted", "Review / PM reports"),
    "triage_findings": ("human", "Code review dashboard"),
}
CHANGE_STEPS = {"orchestrator_jobs", "agent_development", "release_decision"}


def _t(template_id: str, name: str, purpose: str, steps: tuple[str, ...]) -> dict[str, Any]:
    return {"template_id": template_id, "name": name, "purpose": purpose, "steps": list(steps)}


TEMPLATES: tuple[dict[str, Any], ...] = (
    _t(
        "new_feature",
        "New feature development",
        "From an owner's description to a release decision.",
        (
            "describe_feature",
            "ai_requirements",
            "approve_requirements",
            "ai_development_plan",
            "approve_plan",
            "orchestrator_jobs",
            "agent_development",
            "github_changes",
            "automated_tests",
            "ai_code_review",
            "triage_findings",
            "manual_qa",
            "release_gates",
            "release_decision",
        ),
    ),
    _t(
        "bug_correction",
        "Bug correction",
        "Fix a defect with an independent review.",
        (
            "describe_feature",
            "approve_plan",
            "orchestrator_jobs",
            "agent_development",
            "automated_tests",
            "ai_code_review",
            "independent_verification",
            "manual_qa",
        ),
    ),
    _t(
        "major_release",
        "Major release development",
        "Plan, build, verify and assess a major release.",
        (
            "ai_requirements",
            "approve_requirements",
            "ai_development_plan",
            "ai_dependencies",
            "approve_plan",
            "orchestrator_jobs",
            "agent_development",
            "automated_tests",
            "ai_code_review",
            "ai_security_review",
            "manual_qa",
            "release_gates",
            "ai_release_readiness",
            "release_decision",
        ),
    ),
    _t(
        "multi_agent",
        "Multi-agent development",
        "Parallel workstreams with assigned agents.",
        (
            "ai_development_plan",
            "ai_agent_assignment",
            "ai_prompts",
            "approve_plan",
            "orchestrator_jobs",
            "agent_development",
            "ai_code_review",
            "independent_verification",
        ),
    ),
    _t(
        "qa_failure_correction",
        "QA failure correction",
        "Turn failed QA into approved corrective work.",
        (
            "automated_tests",
            "corrective_recommendations",
            "approve_corrections",
            "orchestrator_jobs",
            "agent_development",
            "manual_qa",
        ),
    ),
    _t(
        "regression_testing",
        "Regression testing",
        "Select and run regression tests for a change.",
        ("github_changes", "ai_regression", "approve_plan", "manual_qa", "automated_tests"),
    ),
    _t(
        "code_review",
        "Code review",
        "AI review of one commit with human triage.",
        ("github_changes", "ai_code_review", "triage_findings", "corrective_recommendations", "approve_corrections"),
    ),
    _t(
        "security_audit",
        "Security audit",
        "Defensive AI security review plus deterministic tools.",
        (
            "automated_tests",
            "ai_security_review",
            "triage_findings",
            "corrective_recommendations",
            "approve_corrections",
        ),
    ),
    _t(
        "architecture_review",
        "Architecture review",
        "Assessment, technical debt and proposed ADRs.",
        ("ai_architecture_review", "triage_findings", "ai_report", "approve_plan"),
    ),
    _t(
        "technical_debt",
        "Technical debt reduction",
        "Inventory debt and plan incremental reductions.",
        ("ai_architecture_review", "corrective_recommendations", "approve_corrections", "agent_development"),
    ),
    _t(
        "infrastructure_improvement",
        "Infrastructure improvement",
        "Review infrastructure changes before they ship.",
        ("github_changes", "ai_code_review", "ai_security_review", "triage_findings", "release_gates"),
    ),
    _t(
        "production_readiness",
        "Production readiness assessment",
        "Deterministic gates first, AI advisory second, owner decides.",
        ("release_gates", "independent_verification", "ai_release_readiness", "release_decision"),
    ),
)

LIFECYCLE = (
    ("Owner describes a desired feature", "describe_feature", "Owner input only."),
    ("AI Project Manager generates proposed requirements", "ai_requirements", "Pending recommendations only."),
    ("Owner reviews and approves requirements", "approve_requirements", "Requirement workflow permissions."),
    ("AI generates development tasks", "ai_development_plan", "Draft task recommendations."),
    ("AI identifies dependencies", "ai_dependencies", "Analysis only."),
    ("AI recommends agent assignments", "ai_agent_assignment", "Pending agent_assignment recommendations."),
    ("AI generates development prompts", "ai_prompts", "Prompt text only."),
    ("Owner approves the development plan", "approve_plan", "Recommendation approval bound to the exact action."),
    ("Existing Orchestrator receives authorized jobs", "orchestrator_jobs", "Draft jobs; submit + approval gates."),
    ("Agents perform development", "agent_development", "WIP, budgets, emergency stop, host permissions."),
    ("GitHub Manager detects code changes", "github_changes", "Read-only GitHub App."),
    ("Automated testing executes", "automated_tests", "Deterministic results only."),
    ("AI Code Reviewer analyzes the changes", "ai_code_review", "Advisory findings on an exact SHA."),
    ("AI QA Manager identifies regression requirements", "ai_regression", "Recommendations only."),
    ("Defects generate corrective task recommendations", "corrective_recommendations", "Pending task proposals."),
    ("Owner approves corrective work", "approve_corrections", "Recommendation approval."),
    ("Development agents implement corrections", "agent_development", "Same Orchestrator gates."),
    ("Independent verification occurs", "independent_verification", "Non-AI evidence required."),
    ("Owner performs manual QA where required", "manual_qa", "Human results only; AI never sets passed."),
    ("Release readiness is evaluated", "release_gates", "Deterministic gates authoritative; AI advisory."),
    ("Owner makes the release decision", "release_decision", "Owner approval; no automated deployment."),
)


def validate(template: dict[str, Any]) -> list[str]:
    """Safety problems of a template (empty when valid)."""
    problems = []
    steps = template.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        return [f"a template has 1-{MAX_STEPS} steps"]
    for step in steps:
        if not isinstance(step, str) or step not in STEP_TYPES:
            problems.append(f"unknown step type {step!r} (only built-in step types; no scripts)")
    if sum(1 for s in steps if STEP_TYPES.get(s, ("", ""))[0] == "ai_assisted") > MAX_AI_STEPS:
        problems.append(f"at most {MAX_AI_STEPS} AI-assisted steps")
    for idx, step in enumerate(steps):
        if step in CHANGE_STEPS and not any(STEP_TYPES.get(s, ("", ""))[0] == "human" for s in steps[: idx + 1]):
            problems.append(f"{step} needs a human decision before it")
    return problems


def public_step(step: str) -> dict[str, Any]:
    kind, component = STEP_TYPES[step]
    return {"step": step, "kind": kind, "component": component, "advisory": kind == "ai_assisted"}


def catalog() -> dict[str, Any]:
    return {
        "templates": [
            {**t, "steps": [public_step(s) for s in t["steps"]], "valid": not validate(t)} for t in TEMPLATES
        ],
        "lifecycle": [
            {"position": idx + 1, "stage": stage, **public_step(step), "control": control}
            for idx, (stage, step, control) in enumerate(LIFECYCLE)
        ],
        "limits": {
            "max_steps": MAX_STEPS,
            "max_ai_steps": MAX_AI_STEPS,
            "recursion": "Templates cannot start templates or AI runs that start other runs.",
            "spending": "Every AI step is an ordinary AI run under the account's budgets and concurrency limit.",
            "execution": "Templates are guidance: the platform never executes a template automatically.",
        },
        "customization": "not_available",
    }
