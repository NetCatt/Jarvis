import hashlib
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from memory.store import (
    beat,
    claim_job,
    enqueue_job,
    finish_job,
    get_control,
    has_job,
    log_event,
    push_inbox,
    requeue_job,
    reset_running_jobs,
    set_control,
)

WORKER = "runner"
HANDLERS = {}
_STATE = {"job": None}


def handler(kind: str):
    def wrap(fn):
        HANDLERS[kind] = fn
        return fn
    return wrap


def _rss_mb() -> float:
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1048576
    except Exception:
        return 0.0


def _failed(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in ("dispatch failed", "timed out", "hit an error", "not configured", "not found"))


@handler("dispatch")
def run_dispatch(p: dict) -> str:
    os.environ["AGENT_DISPATCH_TIMEOUT_SEC"] = os.getenv("WORKER_DISPATCH_TIMEOUT_SEC", "1800")
    from tools.dispatch import dispatch_coding_agent
    result = dispatch_coding_agent(p["task"], repo_path=p.get("repo", ""))
    goal = (p.get("goal") or "the build")[:80]
    if _failed(result):
        push_inbox("build", f"Heads up, the {goal} build got stuck: {result[:220]}", priority=3, source=p.get("spec_path", ""))
    else:
        push_inbox("build", f"Claude Code finished {goal}. {result[:220]}", priority=3, source=p.get("spec_path", ""))
    return result


@handler("repo_monitor")
def run_repo_monitor(p: dict) -> str:
    repo = os.getenv("DEFAULT_REPO_PATH", "")
    out = ""
    if repo and os.path.isdir(repo):
        try:
            proc = subprocess.run(["git", "status", "-s"], cwd=repo, capture_output=True, text=True, timeout=10,
                                  creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            out = (proc.stdout or "").strip()
        except Exception as exc:
            out = f"error: {exc}"
        sig = hashlib.sha1(out.encode("utf-8")).hexdigest()
        if sig != get_control("repo_sig", ""):
            set_control("repo_sig", sig)
            n = len([ln for ln in out.splitlines() if ln.strip()])
            log_event("repo_change", {"repo": repo, "files": n})
            if n:
                push_inbox("repo", f"{n} files changed in {os.path.basename(repo)}.", priority=1, source=repo)
    if not has_job("repo_monitor", ("queued",)):
        enqueue_job("repo_monitor", {}, run_after=time.time() + float(os.getenv("REPO_MONITOR_SEC", "300")))
    return out[:500]


@handler("pinterest_sync")
def run_pinterest_sync(p: dict) -> str:
    from tools.pinterest import sync_taste
    result = sync_taste(full=bool(p.get("full")))
    if p.get("notify"):
        push_inbox("pinterest", result[:300], priority=2)
    if p.get("repeat") and not has_job("pinterest_sync", ("queued",)):
        enqueue_job("pinterest_sync", {"repeat": True}, run_after=time.time() + 7 * 86400)
    return result


@handler("knowledge_build")
def run_knowledge_build(p: dict) -> str:
    from tools.knowledge import build_knowledge
    result = build_knowledge()
    if p.get("notify"):
        push_inbox("knowledge", result[:300], priority=2)
    return result


@handler("movie_refresh")
def run_movie_refresh(p: dict) -> str:
    from tools.movies import refresh
    return refresh()


def _lower_priority() -> None:
    try:
        import psutil
        me = psutil.Process()
        if os.name == "nt":
            me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            try:
                me.ionice(psutil.IOPRIO_LOW)
            except Exception:
                pass
        else:
            me.nice(10)
        cpus = psutil.cpu_count() or 1
        if cpus >= 4:
            me.cpu_affinity(list(range(cpus // 2, cpus)))
    except Exception:
        pass


def _heartbeat_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        job = _STATE["job"]
        try:
            beat(WORKER, "running" if job else "idle", _rss_mb(), job)
        except Exception:
            pass
        stop.wait(float(os.getenv("WORKER_BEAT_SEC", "15")))


def run_one(job: dict) -> None:
    fn = HANDLERS.get(job["kind"])
    _STATE["job"] = job["id"]
    try:
        if fn is None:
            finish_job(job["id"], "failed", f"no handler for {job['kind']}")
            return
        result = fn(job.get("payload") or {})
        finish_job(job["id"], "done", str(result or ""))
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        if job.get("tries", 1) < int(os.getenv("WORKER_MAX_TRIES", "3")):
            requeue_job(job["id"], 30 * (2 ** job.get("tries", 1)))
        else:
            finish_job(job["id"], "failed", msg)
            push_inbox("worker", f"A background {job['kind']} job failed: {msg[:160]}", priority=2)
        log_event("job_error", {"job": job["id"], "kind": job["kind"], "error": msg[:300]})
    finally:
        _STATE["job"] = None


def main(max_jobs: int = 0) -> None:
    _lower_priority()
    reset_running_jobs()
    if not has_job("repo_monitor"):
        enqueue_job("repo_monitor", {})
    try:
        from tools.knowledge import knowledge_count
        if knowledge_count() == 0 and not has_job("knowledge_build") and os.getenv("KNOWLEDGE_AUTO_BUILD", "1") == "1":
            enqueue_job("knowledge_build", {}, run_after=time.time() + 120)
    except Exception:
        pass
    stop = threading.Event()
    beating = threading.Thread(target=_heartbeat_loop, args=(stop,), daemon=True)
    beating.start()
    done = 0
    try:
        import psutil
        try:
            owner = psutil.Process(os.getppid())
        except psutil.Error:
            owner = None
        while True:
            if owner and not owner.is_running():
                break
            if get_control("pause", "0") == "1":
                time.sleep(0.5)
                continue
            job = claim_job(list(HANDLERS))
            if not job:
                time.sleep(float(os.getenv("WORKER_IDLE_SEC", "3")))
                continue
            run_one(job)
            done += 1
            if max_jobs and done >= max_jobs:
                break
    finally:
        stop.set()
        beating.join(timeout=5)


if __name__ == "__main__":
    main()
