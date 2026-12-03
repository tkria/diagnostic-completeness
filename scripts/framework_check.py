#!/usr/bin/env python3
"""Stage-aware checks for the Research Software and AI-Assisted Development Framework."""
from __future__ import annotations
import re
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    print("PyYAML is required: python -m pip install 'PyYAML>=6,<7'")
    raise SystemExit(2)

ROOT = Path.cwd()
ALLOWED = {
    "stage": {"exploratory", "collaborative", "release-ready"},
    "visibility": {"not-yet-runnable", "shared-internally", "public"},
    "reuse_status": {"not-yet-runnable", "runnable", "reusable", "mcp-ready"},
    "mcp": {"not-applicable", "planned", "available"},
    "status": {"experimental", "active", "maintenance-only", "archived"},
    "data_sensitivity": {"public", "internal", "restricted"},
}
ENV_FILES = ["pyproject.toml", "environment.yml", "environment.yaml", "renv.lock", "package.json", "Project.toml", "requirements.txt", "ENVIRONMENT.md"]
README_SECTIONS = ["objective", "project status", "setup", "data", "expected output", "validation", "current limitations", "feedback requested"]
AGENT_SECTIONS = ["project purpose", "scientific constraints", "development workflow", "privacy and security", "commands", "definition of done"]
AGENT_FILES = ["AGENTS.md", "CLAUDE.md"]
REGISTRY_FIELDS = ["project_registry_url", "project_index_url"]
REQUIRED_FILES = ["README.md", "project.yaml", ".gitignore"]
RECOMMENDED_FILES = [".env.example", "results/README.md"]
DATA_DOC_FILES = ["data/README.md", "DATA.md", "docs/data.md", "PROVENANCE.md", "docs/provenance.md"]
PLACEHOLDERS = {"todo", "tbd", "[complete", "[describe", "[add ", "<complete", "replace me", "not yet defined"}
SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{30,}\b")),
    ("API key", re.compile(r"(?i)\b(?:ANTHROPIC_API_KEY|OPENAI_API_KEY|GITHUB_TOKEN|API_KEY|ACCESS_TOKEN)\s*[:=]\s*['\"]?(?!\$\{|<|REPLACE|CHANGEME|YOUR_)[A-Za-z0-9_./+=-]{12,}")),
]
IGNORED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".docx", ".xlsx", ".pptx", ".zip", ".gz", ".bz2", ".xz", ".parquet", ".feather", ".h5", ".hdf5", ".bam", ".cram", ".so", ".dylib", ".dll", ".exe"}

class Report:
    def __init__(self): self.errors=[]; self.warnings=[]
    def error(self, msg, file=None):
        self.errors.append(msg); print(f"::error{f' file={file}' if file else ''}::{msg}")
    def warn(self, msg, file=None):
        self.warnings.append(msg); print(f"::warning{f' file={file}' if file else ''}::{msg}")

def load_project(report: Report) -> dict[str, Any]:
    path = ROOT / "project.yaml"
    if not path.exists(): report.error("Missing project.yaml.", "project.yaml"); return {}
    try: data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc: report.error(f"Invalid project.yaml: {exc}", "project.yaml"); return {}
    if not isinstance(data, dict): report.error("project.yaml must contain a mapping.", "project.yaml"); return {}
    return data

def section_body(markdown: str, heading: str):
    m = re.search(rf"(?ims)^#+\s+{re.escape(heading)}\s*$\n(.*?)(?=^#+\s+|\Z)", markdown)
    return m.group(1).strip() if m else None

def meaningful(markdown: str, heading: str) -> bool:
    body = section_body(markdown, heading)
    return bool(body and not any(x in body.lower() for x in PLACEHOLDERS))

def require_file(r: Report, p: str):
    if not (ROOT/p).is_file(): r.error(f"Missing required file: {p}", p)

def require_dir(r: Report, p: str):
    if not (ROOT/p).is_dir(): r.error(f"Missing required directory: {p}", p)

def text(p: str) -> str:
    path=ROOT/p
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

def validation_exists(project):
    if str(project.get("validation_command", "")).strip(): return True
    t=ROOT/"tests"
    if t.is_dir() and any(p.is_file() and p.name != ".gitkeep" for p in t.rglob("*")): return True
    s=ROOT/"scripts"
    return s.is_dir() and any(p.is_file() and re.search(r"(validate|check|smoke|test)", p.name, re.I) and p.name != "framework_check.py" for p in s.rglob("*"))

def additional_ci_exists():
    d=ROOT/".github/workflows"
    if not d.is_dir(): return False
    return any(p.name not in {"framework-check.yml", "framework-check.yaml"} for p in list(d.glob("*.yml"))+list(d.glob("*.yaml")))

def validate_base(project, r):
    for p in REQUIRED_FILES: require_file(r,p)
    for p in RECOMMENDED_FILES:
        if not (ROOT/p).is_file(): r.warn(f"Recommended file is missing: {p}", p)
    if not any((ROOT/p).is_file() for p in DATA_DOC_FILES):
        r.error(f"Missing data provenance documentation. Add one of: {', '.join(DATA_DOC_FILES)}.")
    if not ((ROOT/"CLAUDE.md").is_file() or (ROOT/"AGENTS.md").is_file()): r.error("Missing CLAUDE.md or AGENTS.md.")
    if not any((ROOT/p).is_file() for p in ENV_FILES): r.error("Missing dependency/environment definition.")
    for field in ["framework_version","stage","project_types","owner","status","visibility","reuse_status","data_sensitivity","mcp"]:
        if project.get(field) in (None,"",[]): r.error(f"project.yaml field '{field}' is required.", "project.yaml")
    for field, values in ALLOWED.items():
        if project.get(field) and project[field] not in values: r.error(f"Invalid {field}: {project[field]}. Allowed: {sorted(values)}", "project.yaml")
    pts=project.get("project_types")
    if pts is not None and not (isinstance(pts,list) and pts and all(isinstance(x,str) and x.strip() for x in pts)): r.error("project_types must be a non-empty list of strings.", "project.yaml")
    licence=str(project.get("license","") or "").strip()
    licence_file=any((ROOT/p).is_file() for p in ["LICENSE","LICENSE.md","LICENSE.txt","LICENCE","COPYING"])
    if not licence and not licence_file: r.warn("Licence is undecided: set project.yaml 'license' and add a LICENSE file before sharing.", "project.yaml")
    elif licence and not licence_file: r.error(f"project.yaml declares license '{licence}' but no LICENSE file exists.", "project.yaml")
    elif licence_file and not licence: r.warn("A LICENSE file exists but project.yaml 'license' is empty; record the identifier.", "project.yaml")
    readme=text("README.md")
    for h in README_SECTIONS:
        if section_body(readme,h) is None: r.error(f"README.md is missing section: {h.title()}.", "README.md")
    present=[f for f in AGENT_FILES if (ROOT/f).is_file()]
    combined="\n".join(text(f) for f in present)
    for h in AGENT_SECTIONS:
        if section_body(combined,h) is None:
            r.error(f"Agent instructions are missing section: {h.title()}. Checked: {', '.join(present) or 'none'}.", present[0] if present else None)

def validate_runnable(project,r):
    claimed=project.get("visibility") in {"shared-internally","public"} or project.get("reuse_status") in {"runnable","reusable","mcp-ready"}
    if not claimed: return
    if not str(project.get("main_entry_point","")).strip(): r.error("A shared/runnable project must define main_entry_point.", "project.yaml")
    if not any(str(project.get(f,"")).strip() for f in REGISTRY_FIELDS):
        r.error("A shared/runnable project must define project_registry_url (the tkria/translational-intelligence entry).", "project.yaml")
    if str(project.get("project_index_url","")).strip() and not str(project.get("project_registry_url","")).strip():
        r.warn("project_index_url is deprecated; rename it to project_registry_url.", "project.yaml")
    if not str(project.get("repository_url","")).strip(): r.warn("repository_url is empty; record the GitHub repository URL.", "project.yaml")
    if not validation_exists(project): r.error("A shared/runnable project needs validation_command, a real test, or a validation/smoke script.")
    rd=text("README.md")
    for h in ["expected output","validation","current limitations","feedback requested"]:
        if not meaningful(rd,h): r.error(f"Complete README section '{h.title()}' before claiming runnable/shared status.", "README.md")

def validate_collab(project,r):
    if project.get("stage") not in {"collaborative","release-ready"}: return
    require_file(r,".github/pull_request_template.md")
    if not additional_ci_exists(): r.error("Collaborative projects require a project-specific CI workflow in addition to framework-check.")
    if not validation_exists(project): r.error("Collaborative projects require real tests or validation_command.")
    gov=project.get("governance") or {}
    if not gov.get("branch_protection_enabled"): r.error("Set governance.branch_protection_enabled: true after protecting main.", "project.yaml")
    if not gov.get("one_human_review_required"): r.error("Set governance.one_human_review_required: true after requiring one approval.", "project.yaml")

def validate_release(project,r):
    if project.get("stage") != "release-ready": return
    require_file(r,"LICENSE"); require_file(r,"CITATION.cff")
    if section_body(text("README.md"),"reproduction") is None and not (ROOT/"docs/reproducibility.md").is_file(): r.error("Release-ready projects need a README Reproduction section or docs/reproducibility.md.")
    rel=project.get("release") or {}; ind=rel.get("independent_reproduction") or {}
    if not str(rel.get("tag","")).strip(): r.error("release.tag is required.", "project.yaml")
    if ind.get("completed") is not True: r.error("independent_reproduction.completed must be true.", "project.yaml")
    for f in ["reviewer","date"]:
        if not str(ind.get(f,"")).strip(): r.error(f"independent_reproduction.{f} is required.", "project.yaml")
    if rel.get("archive_status") not in {"archived","planned","not-applicable"}: r.error("release.archive_status must be archived, planned, or not-applicable.", "project.yaml")

def validate_mcp(project,r):
    if project.get("mcp") != "available": return
    require_dir(r,"mcp"); require_file(r,"capability.yaml")
    if not str(project.get("mcp_test_command","")).strip(): r.error("mcp_test_command is required when mcp: available.", "project.yaml")

def validate_secrets(r):
    if (ROOT/".env").exists(): r.error(".env must not be committed; use .env.example.", ".env")
    for p in ROOT.rglob("*"):
        if not p.is_file() or any(part in IGNORED_DIRS for part in p.parts) or p.suffix.lower() in BINARY_SUFFIXES or p.stat().st_size>1_000_000: continue
        try: value=p.read_text(encoding="utf-8",errors="ignore")
        except OSError: continue
        for label,pat in SECRET_PATTERNS:
            if pat.search(value): r.error(f"Possible secret detected ({label}).", str(p.relative_to(ROOT)))

def main():
    r=Report(); project=load_project(r)
    validate_base(project,r); validate_runnable(project,r); validate_collab(project,r); validate_release(project,r); validate_mcp(project,r); validate_secrets(r)
    print(f"\nFramework check: {len(r.errors)} error(s), {len(r.warnings)} warning(s)")
    print("Result:", "FAILED" if r.errors else "PASSED")
    return 1 if r.errors else 0

if __name__ == "__main__": raise SystemExit(main())
