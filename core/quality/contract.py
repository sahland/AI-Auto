"""Developer-approved acceptance requirements and review binding."""

import hashlib
import json

from dataclasses import dataclass

from core.execution.protocol import required_phases
from core.quality.gate import Review, nonempty
from core.quality.receipt import read_object, valid_argv
from core.routing.router import Route, TaskAssessment, route


@dataclass(frozen=True)
class AcceptanceContract:
    project: str
    task_id: str
    digest: str
    selected_route: Route
    checks: dict[str, tuple[str, ...]]
    scope: str


def load_contract(path, workspace):
    data = read_object(path, workspace.root_identity)
    fields = {
        "schema_version", "project", "task_id", "scope", "authorization",
        "risk", "complexity", "checks", "phases", "independent_review",
    }
    if (
        not fields <= data.keys() <= fields | {"deterministic"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or data["project"] != str(workspace.root)
        or not nonempty(data["task_id"])
        or not nonempty(data["scope"])
        or not isinstance(data["checks"], dict)
        or not data["checks"]
        or not all(nonempty(key) and isinstance(argv, list) and valid_argv(argv)
                   for key, argv in data["checks"].items())
        or not isinstance(data["phases"], list)
        or type(data["independent_review"]) is not bool
    ):
        raise ValueError("Invalid acceptance contract")

    normalized = {"deterministic": False, **data}
    selected = route(TaskAssessment(
        data["authorization"], data["risk"], data["complexity"],
        normalized["deterministic"],
    ))
    if (tuple(data["phases"]) != required_phases(selected)
            or data["independent_review"] != selected.independent_review):
        raise ValueError("Contract requirements conflict with routing policy")

    canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return AcceptanceContract(
        data["project"], data["task_id"],
        hashlib.sha256(canonical.encode("ascii")).hexdigest(),
        selected, {key: tuple(data["checks"][key]) for key in sorted(data["checks"])},
        data["scope"],
    )


def load_review(path, workspace, contract):
    data = read_object(path, workspace.root_identity)
    version = data.pop("schema_version", None)
    if (
        type(version) is not int or version != 1
        or data.get("project") != contract.project
        or data.get("task_id") != contract.task_id
        or data.get("contract_digest") != contract.digest
    ):
        raise ValueError("Review is not bound to this acceptance contract")
    for key in ("project", "task_id", "contract_digest"):
        del data[key]
    if "unresolved_findings" in data:
        findings = data["unresolved_findings"]
        if not isinstance(findings, list):
            raise ValueError("Invalid review findings")
        data["unresolved_findings"] = tuple(findings)
    return Review(**data)
