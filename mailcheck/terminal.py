"""Concise operator output. Original diagnostics remain in the worker files."""
import json
import logging
import re
import textwrap
import time

from .console_colors import paint

LABELS = {"success": "OK", "warning": "WARN", "error": "ERROR", "critical": "CRITICAL",
          "info": "INFO", "debug": "DEBUG"}
HEADER = re.compile(r"^(?:\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d)[,.]\d+ )?"
                    r"(DEBUG|INFO|WARNING|ERROR|CRITICAL):?\s+(?:(?:mailcheck|offerpath|uvicorn|pika|asyncio|root|py\.warnings)[\w.]*:\s+)?(.*)")
WORKER = re.compile(r"shared-(?:job-)?(api|collection|model)-(\d+)$")
TASKS = {"mail":"Mail", "calendar":"Calendar", "classify":"Classification",
         "manual-check":"Manual checks", "manual-reclassify":"Reclassification",
         "scheduled-check":"Scheduled checks", "calendar-analysis":"Calendar analysis",
         "live-inbox":"Live inbox", "arrival":"Arrivals", "events":"Events"}


def stamp(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def render(at, kind, service, message):
    message = " ".join(message.split())
    return (f"{at}  {paint(LABELS[kind].ljust(8), kind)}  "
            f"{paint(service.ljust(14), 'label')}  {message}")


class ServerFormatter(logging.Formatter):
    def format(self, record):
        message = record.getMessage()
        kind = record.levelname.lower()
        if message == "Origin local HTTP health check is ready.":
            message, kind = "Local web server is responding.", "success"
        elif message.startswith("Started origin PID "):
            message = message.replace("Started origin PID ", "Starting web server, PID ")
        return render(stamp(record.created), kind, "Server", message)


def worker_line(name, line, kind):
    match = HEADER.match(line)
    at = stamp(time.time())
    if match:
        when, level, line = match.groups()
        at = when or at
        if level == "INFO":
            kind = "info"
    elif line.startswith("Traceback (most recent call last)"):
        line = f"Exception logged. Full traceback in {name}.log"
    elif line.startswith(("Current thread", "Thread 0x", "  File ", "During handling of", "The above exception")):
        return None
    elif line[:1].isspace() and kind in ("critical", "error"):
        return None
    worker = WORKER.fullmatch(name)
    service = {"origin-server":"Gateway"}.get(name, name)
    if worker:
        lane, slot = worker.groups()
        service = f"{dict(api='API', collection='Collection', model='Model')[lane]} #{slot}"
    fields = dict(re.findall(r"\b(workspace|account|kind|attempt|error)=([\w.-]+)", line))
    scope = " / ".join(f"{key} {fields[key]}" for key in ("workspace","account") if key in fields)
    task = TASKS.get(fields.get("kind"), "Background job")
    if line.startswith("Shared operation failed:") and "error" in fields:
        attempt = fields.get("attempt", "?")
        kind = "error"
        line = f"{task} failed on attempt {attempt} ({fields['error']})."
        if attempt == "5":
            line += " Retry limit reached."
        if scope:
            line += " " + scope
        line += f" | {name}.log"
    elif line.startswith("Account needs reconnecting"):
        line = f"Sign-in expired. Reconnect in Accounts. {scope}"
    elif line.startswith("Shared job transport unavailable"):
        line = f"RabbitMQ connection unavailable ({fields.get('error','connection error')}). Reconnecting."
    elif line.startswith("Network unreachable"):
        line = "Network unreachable. Work stays queued. Check internet and DNS."
    elif line.startswith("Shared job worker is hung"):
        kind = "error"
        line = f"{task} stopped progressing. Worker replacement requested. {scope}"
    else:
        line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
        line = textwrap.shorten(line, width=180, placeholder=f" ... [{name}.log]")
    return render(at, kind, service, line)


def activity(path, minute):
    """Summarize recorded outcomes, never infer health from missing activity."""
    try:
        data = json.loads(path.read_bytes())["minutes"][str(minute)]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    completed, failed, deferred = [], 0, 0
    for key, title in TASKS.items():
        row = data.get(key)
        if not isinstance(row, dict):
            continue
        def count(action):
            value = row.get(action)
            return value if type(value) is int and value > 0 else 0
        if count("completed"):
            completed.append(f"{title} {count('completed')}")
        failed += count("retry_or_failed")
        deferred += sum(count(action) for action in ("deferred_busy","deferred_offline","deferred_state"))
    parts = ["Completed: " + ", ".join(completed)] if completed else []
    if failed:
        parts.append(f"{failed} failed attempts")
    if deferred:
        parts.append(f"{deferred} deferrals")
    if parts:
        return render(stamp(time.time()), "warning" if failed or deferred else "info",
                      "Job summary", stamp(minute * 60)[:5] + " | " + " | ".join(parts))
