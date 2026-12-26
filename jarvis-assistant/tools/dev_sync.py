import datetime
import json
import os
import subprocess
from dotenv import load_dotenv
from tools.llm import generate
from tools.notify import send_summary
from tools.tasks import (
    _has_oauth,
    _read_local_tasks,
    _write_local_tasks,
    add_task,
    ensure_project_task,
    get_open_tasks_raw,
    get_service_and_list_id,
)

env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env")
load_dotenv(env_path)
load_dotenv()

def _run_git(path: str, args: list[str]) -> str:
    try:
        return subprocess.check_output(["git", "-C", path] + args, stderr=subprocess.DEVNULL, timeout=3.0, text=True, errors="ignore").strip()[:1500]
    except Exception:
        return ""

def get_repo_snapshot(repo_path: str) -> dict:
    status, commits = _run_git(repo_path, ["status", "-s"]), _run_git(repo_path, ["log", "-n", "3", "--oneline"])
    diff = _run_git(repo_path, ["diff", "--stat", "HEAD~1"])
    plan = ""
    for f in ("NEXT_PLAN.md", "PLAN.md", "TODO.md"):
        p = os.path.join(repo_path, f)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="ignore") as fp:
                plan = fp.read(1200)
            break
    return {"status": status, "commits": commits, "diff": diff, "plan": plan}

def _ask_gemini_reconcile(snap: dict, tasks: list[dict], agent_note: str) -> dict:
    prompt = (
        f"Reconcile code with Google Tasks.\nAgent Note: {agent_note or 'Inspect Git'}\n"
        f"Snapshot: {json.dumps(snap)}\nTasks: {json.dumps(tasks)}\n"
        f"JSON output keys: completed_task_ids (list[str]), progress_updates (list[{{task_id, note}}]), "
        f"new_tasks (list[{{title, notes}}]), next_plan_md (str), spoken_summary (str).\n"
        f"CRITICAL: every title and note must be a short, meaningful, human-readable description of what was "
        f"actually done or fixed in plain English (e.g. 'Fixed STT mis-transcribing English as Hindi'). "
        f"NEVER use a commit hash, numeric ID, or generic placeholder like 'commit73245' as a title — if the "
        f"git log/diff alone doesn't give enough signal to describe the change meaningfully, summarize the "
        f"Agent Note instead, or write a one-line description of the diff's actual purpose."
    )
    try:
        resp = generate(prompt, temperature=0.0, json_mode=True)
        parsed = json.loads(resp.text or "{}")
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    comp = [t["id"] for t in tasks if any(w in t["title"].lower() for w in agent_note.lower().split() if len(w) > 3)]
    return {"completed_task_ids": comp, "progress_updates": [], "new_tasks": [], "next_plan_md": "", "spoken_summary": "Reconciled tasks locally."}

def _route(repo_path: str) -> tuple[str, str]:
    """(task list, project) for a repo: anything under the work root goes to the work list, the rest to personal."""
    parts = [p for p in os.path.normpath(os.path.abspath(repo_path)).replace("\\", "/").split("/") if p]
    marker = os.getenv("WORK_ROOT_MARKER", "ants_intern").lower()
    lowered = [p.lower() for p in parts]
    if marker in lowered:
        i = lowered.index(marker)
        project = parts[i + 1] if i + 1 < len(parts) else parts[i]
        return os.getenv("WORK_TASKS_LIST", "Work"), project
    toplevel = _run_git(repo_path, ["rev-parse", "--show-toplevel"]).replace("\\", "/").rstrip("/")
    here = "/".join(parts)
    if toplevel and here.lower().startswith(toplevel.lstrip("/").lower() + "/"):
        project = here[len(toplevel.lstrip("/")) + 1:].split("/")[0]
    elif toplevel:
        project = os.path.basename(toplevel)
    else:
        project = parts[-1] if parts else "Personal"
    return os.getenv("PERSONAL_TASKS_LIST", "Personal Projects"), project

def _apply_reconciliation(dec: dict, tasks: list[dict], target: str, list_name: str, parent_id: str) -> tuple[list[str], list[str], list[str], list[str], str]:
    t_map = {t["id"]: t for t in tasks}
    done, upd, added = [], [], []
    has_oa = _has_oauth()
    svc, lid = (get_service_and_list_id(list_name) if has_oa else (None, None))
    all_t = ([] if has_oa else _read_local_tasks(list_name))

    for tid in dec.get("completed_task_ids", []):
        if tid in t_map:
            if has_oa:
                svc.tasks().patch(tasklist=lid, task=tid, body={"status": "completed"}).execute()
            else:
                for t in all_t:
                    if t["id"] == tid:
                        t["status"] = "completed"
            done.append(t_map[tid]["title"])

    stamp = datetime.datetime.now().strftime("%H:%M")
    for u in dec.get("progress_updates", []):
        tid = u.get("task_id")
        if tid in t_map and tid not in dec.get("completed_task_ids", []):
            merged = f"{t_map[tid]['notes']}\n[{stamp}] {u.get('note', '')}".strip()
            if has_oa:
                svc.tasks().patch(tasklist=lid, task=tid, body={"notes": merged}).execute()
            else:
                for t in all_t:
                    if t["id"] == tid:
                        t["notes"] = merged
            upd.append(t_map[tid]["title"])

    if not has_oa:
        _write_local_tasks(list_name, all_t)

    for n in dec.get("new_tasks", [])[:3]:
        if n.get("title"):
            add_task(n["title"], n.get("notes", ""), list_name=list_name, parent=parent_id)
            added.append(n["title"])
    next_md = dec.get("next_plan_md", "").strip()
    if next_md and os.path.isdir(target):
        with open(os.path.join(target, "NEXT_PLAN.md"), "w", encoding="utf-8") as fp:
            fp.write(next_md + "\n")
    rem = [t["title"] for t in tasks if t["id"] not in dec.get("completed_task_ids", [])] + added
    return done, upd, added, rem, next_md

_NOTE_TEMPLATE = "# {project}\n\n## Context\n\n## Decisions\n\n## Progress\n\n## Gotchas\n"

def _append_vault_progress(list_name: str, project: str, note: str) -> None:
    """Add a dated line under '## Progress' in the project's Obsidian note, creating the note if needed."""
    vault = os.getenv("OBSIDIAN_VAULT", r"D:\Faisal\Obsidian")
    if not note.strip() or not os.path.isdir(vault):
        return
    safe = "".join(c for c in project if c not in '<>:"/\\|?*').strip() or "Untitled"
    path = os.path.join(vault, list_name, f"{safe}.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else _NOTE_TEMPLATE.format(project=project)
    line = f"- {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} {' '.join(note.split())}"
    if "## Progress" not in text:
        text = text.rstrip("\n") + "\n\n## Progress\n"
    head, tail = text.split("## Progress", 1)
    body, sep, rest = tail.partition("\n## ")
    body = body.rstrip("\n") + "\n" + line + "\n"
    with open(path, "w", encoding="utf-8") as fp:
        fp.write(head + "## Progress" + body + ("\n" + sep.lstrip("\n") + rest if sep else ""))

def sync_coding_progress(agent_note: str = "", repo_path: str = "") -> str:
    target = repo_path.strip() or os.getenv("DEFAULT_REPO_PATH", os.getcwd())
    list_name, project = _route(target)
    parent_id = ensure_project_task(list_name, project)
    tasks = [t for t in get_open_tasks_raw(list_name) if parent_id and t.get("parent") == parent_id]
    snap = get_repo_snapshot(target)
    dec = _ask_gemini_reconcile(snap, tasks, agent_note)
    done, upd, added, rem, next_md = _apply_reconciliation(dec, tasks, target, list_name, parent_id)
    try:
        _append_vault_progress(list_name, project, agent_note)
    except OSError:
        pass
    send_summary(done, upd, added, rem, next_md[:200])
    return dec.get("spoken_summary", "Workspace synced with agenda.")
