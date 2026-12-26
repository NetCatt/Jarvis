import datetime
import os
import re

_TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lead", "templates")
_CV_WORDS = ("vision", "detect", "detector", "yolo", "segment", "tracking", "tracker", "ocr", "camera", "pose", "image", "video", "opencv", "classif")
_SHOP_WORDS = ("store", "shop", "ecommerce", "e-commerce", "checkout", "stripe", "cart", "storefront", "marketplace")
_GO_PHRASES = ("go build it", "build it", "go ahead and build", "start building", "ship it", "approved", "go for it", "send it to claude", "go")
_NO_PHRASES = ("cancel the build", "don't build", "do not build", "scrap the spec", "cancel the spec")


def pick_template(goal: str) -> str:
    low = (goal or "").lower()
    if any(w in low for w in _SHOP_WORDS):
        return "ecommerce"
    if any(w in low for w in _CV_WORDS):
        return "cv"
    return "generic"


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:48].strip("-") or "spec") + "-" + datetime.datetime.now().strftime("%Y%m%d-%H%M")


def _resolve_repo(repo_path: str) -> str:
    repo = (repo_path or "").strip() or os.getenv("DEFAULT_REPO_PATH", "")
    return repo if repo and os.path.isdir(repo) else ""


def _summary(spec: str) -> str:
    m = re.search(r"##\s*Summary\s*\n(.*?)(?:\n##\s|\Z)", spec, re.DOTALL | re.IGNORECASE)
    block = (m.group(1) if m else spec[:400]).strip()
    lines = [ln.strip(" -*") for ln in block.splitlines() if ln.strip() and not ln.strip().startswith("(")]
    return " ".join(lines[:4])[:500]


def plan_and_dispatch(goal: str, repo_path: str = "") -> str:
    g = (goal or "").strip()
    if not g:
        return "Tell me what you want built."
    repo = _resolve_repo(repo_path)
    if not repo:
        return "Which project folder should this go in? Tell me the path, or set DEFAULT_REPO_PATH."
    kind = pick_template(g)
    with open(os.path.join(_TEMPLATES, f"{kind}.md"), encoding="utf-8") as f:
        template = f.read()
    prompt = (
        "You are planning a build that a coding agent (Claude Code) will implement. Write the full spec in Markdown, "
        "filling every section of this template with concrete, specific decisions. Keep the Summary to 4 short spoken lines. "
        "If you need current facts (library versions, APIs), use your search tools first.\n\n"
        f"Goal from Fas: {g}\nTarget repository: {repo}\n\nTemplate:\n{template}"
    )
    from brain import think
    spec = think(prompt, deep=True, use_tools=True, max_steps=5)
    if not spec or "## " not in spec:
        return "I couldn't draft a solid spec right now. Try again in a minute, or say 'think hard' with more detail."
    spec_dir = os.path.join(repo, "docs", "specs")
    os.makedirs(spec_dir, exist_ok=True)
    path = os.path.join(spec_dir, _slug(g) + ".md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# {g}\n\n{spec.strip()}\n")
    from memory.store import create_approval
    create_approval("dispatch", {"goal": g, "repo": repo, "spec_path": path, "template": kind})
    return f"Spec written to {path}. {_summary(spec)} Say 'go build it' to send it to Claude Code, or tell me what to change."


def _matches(text: str, phrases) -> bool:
    low = re.sub(r"\s+", " ", re.sub(r"[^a-z' ]+", " ", (text or "").lower())).strip()
    for p in phrases:
        if len(p.split()) == 1:
            if low == p:
                return True
        elif f" {p} " in f" {low} ":
            return True
    return False


def handle_build_approval(user_text: str) -> str | None:
    from memory.store import decide_approval, latest_pending_approval
    pending = latest_pending_approval("dispatch", max_age_sec=float(os.getenv("SPEC_APPROVAL_WINDOW_SEC", "3600")))
    if not pending:
        return None
    if _matches(user_text, _NO_PHRASES):
        decide_approval(pending["id"], "rejected")
        return "Okay, I scrapped that build. The spec file is still there if you want it later."
    if not _matches(user_text, _GO_PHRASES):
        return None
    decide_approval(pending["id"], "approved")
    p = pending["payload"]
    task = (
        f"Implement the approved spec at {p['spec_path']} in this repository. Follow it section by section, write the tests it lists, "
        "and run them. When done, run /review on your changes and fix what it finds. Do not push, merge, deploy or spend money."
    )
    from memory.store import enqueue_job, log_event
    job_id = enqueue_job("dispatch", {"task": task, "repo": p["repo"], "goal": p["goal"], "spec_path": p["spec_path"]})
    log_event("dispatch_approved", {"approval": pending["id"], "job": job_id})
    return "Sent to Claude Code. I'll tell you when it's done or if it gets stuck."
