"""Applications the panel installs, runs and keeps alive.

An app belongs to a panel user, not to a website. It lives in its own directory
under the owner's home, listens on its own loopback port, and runs as a systemd
unit — either a Node process or a container. A website set to "application" mode
then points at one and nginx proxies the domain to that port.

Port allocation is the part that has to be right. A port handed out twice means
two domains silently answering for each other, so the DB holds the unique
constraint and the kernel gets the final say through `ss` before a port is used.
"""

import hashlib
import hmac
import json
import os
import re
import shlex
import time
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.entities import NodejsInstance, SiteApp, User, Website
from app.services import site_users
from app.services.shell import shell

# Deliberately above the common framework defaults (3000, 8080) so a customer
# experimenting by hand does not collide with an allocated slot.
PORT_RANGE_START = 21000
PORT_RANGE_END = 21999

APP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}[a-z0-9]$|^[a-z0-9]$")
APP_KINDS = {"node", "python", "docker", "compose"}
# Every app is run by the panel now; the old routing-only kind is gone.
MANAGED_KINDS = APP_KINDS
# Apps live side by side here, one directory each, reachable over the customer's
# own SFTP because that is chrooted to their home.
APPS_DIR_NAME = "apps"
NODE_START_KINDS = {"node", "npm", "npx", "yarn"}
PYTHON_START_KINDS = {"uvicorn", "gunicorn", "python"}
START_KINDS = NODE_START_KINDS | PYTHON_START_KINDS
NODE_MAJOR_RE = re.compile(r"^(1[0-9]|[2-9][0-9])$")
IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,159}(:[A-Za-z0-9._-]{1,127})?(@sha256:[a-f0-9]{64})?$")
CPU_LIMIT_RE = re.compile(r"^[0-9]{1,2}(\.[0-9])?$")
ENV_KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
# Registries a customer may pull from. Anything else has to go through an admin,
# because "pull whatever you like" on a shared host is a supply-chain decision,
# not a convenience setting.
DEFAULT_ALLOWED_REGISTRIES = ("docker.io", "ghcr.io", "quay.io", "registry.k8s.io", "public.ecr.aws")
MAX_ENV_LINES = 64
MAX_ENV_VALUE = 4096
CONTROL_ACTIONS = {"start", "stop", "restart", "status", "is-active", "is-enabled", "enable", "disable"}
DEFAULT_MEMORY_MB = 512
MIN_MEMORY_MB = 64
MAX_MEMORY_MB = 16384


def validate_name(name: str) -> str:
    value = (name or "").strip().lower()
    if not APP_NAME_RE.fullmatch(value):
        raise ValueError("App name may only use lowercase letters, digits, hyphen and underscore")
    return value


def validate_kind(kind: str) -> str:
    value = (kind or "").strip().lower()
    if value not in APP_KINDS:
        raise ValueError(f"Unsupported app kind. Allowed: {', '.join(sorted(APP_KINDS))}")
    return value


def validate_port(port: int | str) -> int:
    try:
        value = int(port)
    except (TypeError, ValueError) as exc:
        raise ValueError("Port must be a number") from exc
    if not PORT_RANGE_START <= value <= PORT_RANGE_END:
        raise ValueError(f"Port must be between {PORT_RANGE_START} and {PORT_RANGE_END}")
    return value


def app_directory(owner_linux_user: str, name: str) -> Path:
    """Where an app's files live. Derived, never supplied by the caller."""
    safe_user = site_users.validate_linux_user(owner_linux_user)
    return site_users.HOME_ROOT / safe_user / APPS_DIR_NAME / validate_name(name)


def validate_memory_mb(memory_mb: int | str | None, ceiling: int | None = None) -> int:
    if memory_mb in (None, ""):
        # Fall back to the package ceiling when it is below our own default,
        # otherwise a package allowing less than 512 MB refuses every app the
        # customer creates — including ones that asked for no limit at all.
        value = min(DEFAULT_MEMORY_MB, ceiling) if ceiling else DEFAULT_MEMORY_MB
    else:
        try:
            value = int(memory_mb)
        except (TypeError, ValueError) as exc:
            raise ValueError("Memory limit must be a number of MB") from exc
    if not MIN_MEMORY_MB <= value <= MAX_MEMORY_MB:
        raise ValueError(f"Memory limit must be between {MIN_MEMORY_MB} and {MAX_MEMORY_MB} MB")
    if ceiling and value > ceiling:
        raise ValueError(f"This package allows at most {ceiling} MB per app")
    return value


def validate_node_major(node_major: str | None) -> str | None:
    if node_major in (None, ""):
        return None
    value = str(node_major).strip()
    if not NODE_MAJOR_RE.fullmatch(value):
        raise ValueError("Node version must be a major version number, for example 20 or 22")
    return value


def validate_start(start_kind: str | None, start_arg: str | None) -> tuple[str, str]:
    """Structured start command: a known launcher plus one argument.

    Never a free-form shell string — this ends up inside a systemd unit written
    by root, so the launcher is picked from a fixed set and the argument is
    checked for shell metacharacters and path escapes.
    """
    kind = (start_kind or "").strip().lower()
    if kind not in START_KINDS:
        raise ValueError(f"Start command must be one of: {', '.join(sorted(START_KINDS))}")
    arg = (start_arg or "").strip()
    if not arg:
        raise ValueError("Start command needs an argument, for example a script name or entry file")
    if any(char in arg for char in " \t\r\n\x00'\"\\;&|<>$`()*?[]{}!#~"):
        raise ValueError("Start argument may not contain spaces or shell characters")

    if kind == "node":
        if not arg.endswith(".js") and not arg.endswith(".mjs") and not arg.endswith(".cjs"):
            raise ValueError("node must be given a .js, .mjs or .cjs entry file")
        # The entry file is resolved inside the app directory by the helper, so
        # anything that climbs out has to be refused here.
        base = Path("/app").resolve(strict=False)
        target = (base / arg).resolve(strict=False)
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise ValueError("Entry file must be inside the app directory") from exc
    elif kind == "python":
        if not arg.endswith(".py"):
            raise ValueError("python must be given a .py entry file")
        base = Path("/app").resolve(strict=False)
        target = (base / arg).resolve(strict=False)
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise ValueError("Entry file must be inside the app directory") from exc
    elif kind in {"uvicorn", "gunicorn"}:
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", arg) or ".." in arg:
            raise ValueError("WSGI/ASGI module target must be like main:app or wsgi:application")
    elif not re.fullmatch(r"[A-Za-z0-9._@/-]{1,120}", arg):
        raise ValueError("Script or package name contains characters that are not allowed")
    return kind, arg


def listening_ports() -> set[int]:
    """Ports the kernel currently has a TCP listener on.

    Best effort: if `ss` is missing the DB constraint still prevents handing the
    same port to two apps, we just lose the check against unmanaged processes.
    """
    result = shell.run(["ss", "-ltnH"], check=False)
    if result.returncode != 0:
        return set()
    ports: set[int] = set()
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        local = fields[3]
        _, _, port = local.rpartition(":")
        if port.isdigit():
            ports.add(int(port))
    return ports


def reserved_ports(
    db: Session,
    exclude_app_id: int | None = None,
    exclude_nodejs_website_id: int | None = None,
) -> set[int]:
    query = select(SiteApp.port)
    if exclude_app_id is not None:
        query = query.where(SiteApp.id != exclude_app_id)
    ports = {row for row in db.scalars(query) if row}
    try:
        nj_query = select(NodejsInstance.port).where(
            NodejsInstance.detached.is_(False),
            NodejsInstance.port.is_not(None),
        )
        if exclude_nodejs_website_id is not None:
            nj_query = nj_query.where(NodejsInstance.website_id != exclude_nodejs_website_id)
        ports |= {int(row) for row in db.scalars(nj_query) if row}
    except Exception:
        pass
    return ports


def allocate_port(db: Session, preferred: int | None = None, exclude_app_id: int | None = None) -> int:
    taken = reserved_ports(db, exclude_app_id) | listening_ports()
    if preferred is not None:
        candidate = validate_port(preferred)
        if candidate in taken:
            raise ValueError(f"Port {candidate} is already in use")
        return candidate
    for candidate in range(PORT_RANGE_START, PORT_RANGE_END + 1):
        if candidate not in taken:
            return candidate
    raise ValueError("No free application port left on this server")


def app_limit_for(user: User) -> int:
    try:
        package = getattr(user, "package", None)
    except Exception:
        package = None
    if not package:
        return 0
    raw = getattr(package, "node_apps_limit", None)
    return int(0 if raw is None else raw)


def memory_ceiling_for(user: User) -> int:
    try:
        package = getattr(user, "package", None)
    except Exception:
        package = None
    ceiling = int(getattr(package, "node_app_memory_mb", 0) or 0) if package else 0
    return ceiling or DEFAULT_MEMORY_MB


def count_apps_for_owner(db: Session, owner_id: int) -> int:
    total = db.query(SiteApp).filter(SiteApp.owner_id == owner_id).count()
    try:
        total += (
            db.query(NodejsInstance)
            .filter(
                NodejsInstance.owner_id == owner_id,
                NodejsInstance.detached.is_(False),
            )
            .count()
        )
    except Exception:
        pass
    return total


def ensure_app_quota(db: Session, user: User, is_admin: bool = False) -> None:
    if is_admin:
        return
    limit = app_limit_for(user)
    if limit == 0:
        raise ValueError("Application hosting is not enabled for this package")
    if limit > 0 and count_apps_for_owner(db, user.id) >= limit:
        raise ValueError(f"This package allows at most {limit} application(s)")


def app_port_for_website(website: Website, db: Optional[Session] = None) -> Optional[int]:
    app = getattr(website, "app", None)
    if app and getattr(app, "port", None):
        return app.port
    website_id = getattr(website, "id", None)
    if not website_id:
        return None
    try:
        sess = db or object_session(website)
        if sess is not None:
            row = (
                sess.query(NodejsInstance.port)
                .filter(
                    NodejsInstance.website_id == int(website_id),
                    NodejsInstance.detached.is_(False),
                    NodejsInstance.port.is_not(None),
                )
                .first()
            )
            if row and row[0] and PORT_RANGE_START <= int(row[0]) <= PORT_RANGE_END:
                return int(row[0])
        with SessionLocal() as session:
            row = (
                session.query(NodejsInstance.port)
                .filter(
                    NodejsInstance.website_id == int(website_id),
                    NodejsInstance.detached.is_(False),
                    NodejsInstance.port.is_not(None),
                )
                .first()
            )
            if row and row[0] and PORT_RANGE_START <= int(row[0]) <= PORT_RANGE_END:
                return int(row[0])
    except Exception:
        pass
    return None


# --- container and environment validation -----------------------------------

def allowed_registries() -> tuple[str, ...]:
    raw = os.environ.get("spanel_ALLOWED_REGISTRIES", "")
    if not raw.strip():
        return DEFAULT_ALLOWED_REGISTRIES
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def validate_image(image: str, enforce_registry: bool = True) -> str:
    """Validate a container image reference and where it comes from."""
    value = (image or "").strip()
    if not value:
        raise ValueError("Container image is required")
    if not IMAGE_RE.fullmatch(value) or value.startswith("-") or ".." in value:
        raise ValueError("Container image reference contains characters that are not allowed")
    if not enforce_registry:
        return value
    # The first path component is a registry host only when something follows it
    # and it looks like a host. Without that check "nginx:1.27" reads as the
    # registry "nginx" with port "1.27", and a plain Docker Hub image is refused.
    head = value.split("/", 1)[0]
    is_registry = "/" in value and ("." in head or ":" in head or head == "localhost")
    registry = head if is_registry else "docker.io"
    if registry not in allowed_registries():
        raise ValueError(f"Images from {registry} are not allowed. Allowed: {', '.join(allowed_registries())}")
    return value


def validate_container_port(port: int | str | None) -> int:
    if port in (None, ""):
        return 3000
    try:
        value = int(port)
    except (TypeError, ValueError) as exc:
        raise ValueError("Container port must be a number") from exc
    if not 1 <= value <= 65535:
        raise ValueError("Container port is out of range")
    return value


def validate_cpu_limit(cpu_limit: str | float | None) -> str:
    if cpu_limit in (None, ""):
        return "1"
    value = str(cpu_limit).strip()
    if not CPU_LIMIT_RE.fullmatch(value) or float(value) <= 0:
        raise ValueError("CPU limit must be a number such as 0.5, 1 or 2")
    return value


def validate_env(env: str | None) -> str:
    """Normalise KEY=value lines for the app's EnvironmentFile.

    The helper re-validates every line before root writes it; this is the copy
    that produces a readable error for the person typing it.
    """
    lines: list[str] = []
    for raw in (env or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Environment line is missing '=': {line[:40]}")
        key, value = line.split("=", 1)
        key = key.strip()
        if not ENV_KEY_RE.fullmatch(key):
            raise ValueError(f"Environment name must be UPPER_SNAKE_CASE: {key[:40]}")
        if any(char in value for char in "\r\n\x00"):
            raise ValueError(f"Environment value for {key} contains a line break")
        if len(value) > MAX_ENV_VALUE:
            raise ValueError(f"Environment value for {key} is too long")
        lines.append(f"{key}={value}")
    if len(lines) > MAX_ENV_LINES:
        raise ValueError(f"At most {MAX_ENV_LINES} environment variables are supported")
    return "\n".join(lines)


# --- runtime lifecycle ------------------------------------------------------

def owner_linux_user(app: SiteApp) -> str:
    """The Linux account an app runs as: its owner's panel account."""
    owner = getattr(app, "owner", None)
    username = getattr(owner, "username", "") if owner else ""
    if not username:
        raise ValueError("This application has no owner, so it cannot be run")
    return site_users.validate_linux_user(site_users.linux_user_for_panel_username(username))


def unit_name(app: SiteApp, name: str | None = None) -> str:
    """Mirror of the helper's own derivation, for display only.

    Control commands pass the owner and the app name and let the helper build the
    unit name, so a caller can never aim systemctl at a unit it does not own.
    Pass *name* to ask about a name the app used to have, which is how a rename
    finds the unit it has to tear down.
    """
    return f"spanel-app-{owner_linux_user(app)}-{validate_name(name or app.name)}"


def directory_for(app: SiteApp) -> Path:
    return app_directory(owner_linux_user(app), app.name)


class AppFileTarget:
    """Adapter letting the file manager browse an app like it browses a site.

    file_manager only ever reads root_path and linux_user off its target, so an
    app can be handed to it directly instead of duplicating the whole module.
    """

    def __init__(self, app: SiteApp):
        # No `id`: a file job keys off target_key so an app can never be mistaken
        # for the website that happens to share its row id.
        self.id = None
        self.app_id = app.id
        self.name = app.name
        self.linux_user = owner_linux_user(app)
        self.root_path = str(directory_for(app))
        # file_manager logs against a label; an app has no domain of its own.
        self.domain = f"app:{app.name}"
        # The storage quota is charged to whoever owns the app.
        self.owner = app.owner
        self.owner_id = app.owner_id


def file_target(app: SiteApp) -> AppFileTarget:
    return AppFileTarget(app)


def ensure_directory(app: SiteApp) -> str:
    """Create the app's directory now, not at first deploy.

    The customer has to upload code before there is anything to deploy, so the
    directory has to exist as soon as the app does. Also repairs ownership on
    directories made by an earlier release, which the panel user could not read.
    """
    result = shell.privileged(
        "site-app-dir-ensure",
        helper_args=[owner_linux_user(app), validate_name(app.name)],
        check=False,
        fallback=["bash", "-lc", "true"],
    )
    return (result.stdout or "").strip()


def rename_directory(app: SiteApp, previous_name: str) -> str:
    """Carry an app's files across a rename.

    The directory is derived from the name, so without this the customer's code
    stays behind in the old path and the renamed app starts against nothing.
    """
    if not previous_name or previous_name == app.name:
        return ""
    result = shell.privileged(
        "site-app-rename",
        helper_args=[owner_linux_user(app), validate_name(previous_name), validate_name(app.name)],
        check=False,
        fallback=["bash", "-lc", "true"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Could not move the application directory").strip())
    return (result.stdout or "").strip()


def owner_ids(app: SiteApp) -> tuple[int, int]:
    """uid and gid of the account an app runs as."""
    import pwd

    try:
        record = pwd.getpwnam(owner_linux_user(app))
        return record.pw_uid, record.pw_gid
    except (KeyError, ImportError, AttributeError):
        # Development machines have no such account; the helper resolves the
        # real ids again before anything runs.
        return 0, 0


def compose_variables(app: SiteApp) -> dict[str, str]:
    """What a compose file's ${...} references resolve to for this app."""
    from app.services import compose  # local import keeps the module cycle open

    public_url, domain = public_address(app)
    values = compose.read_variables(app.env or "")
    # The panel's own two names win: they describe where the app is reachable,
    # which is the panel's business, not the customer's to redefine.
    if public_url:
        values["spanel_URL"] = public_url
        values["spanel_DOMAIN"] = domain
    return values


def _should_enforce_registry(app: SiteApp, enforce_registry: Optional[bool] = None) -> bool:
    if enforce_registry is not None:
        return bool(enforce_registry)
    owner = getattr(app, "owner", None)
    if owner is not None:
        from app.core.permissions import is_admin_role

        if is_admin_role(getattr(owner, "role", None)):
            return False
    return True


def compose_plan(app: SiteApp, *, enforce_registry: Optional[bool] = None):
    """Re-read the customer's compose file into the panel's own model."""
    from app.services import compose  # local import keeps the module cycle open

    return compose.analyse(app.compose_source or "", app.web_service or "",
                           enforce_registry=_should_enforce_registry(app, enforce_registry),
                           variables=compose_variables(app),
                           web_port=app.container_port or None)


def public_address(app: SiteApp) -> tuple[str, str]:
    """The URL visitors reach an app on, and the bare domain.

    An app only ever sees a loopback port, so anything it has to print or hand
    back to a browser — an OAuth callback, a webhook — has to be told the address
    the website answers on. Empty when no website points here yet.
    """
    site = next(iter(app.websites or []), None)
    if not site:
        return "", ""
    scheme = "https" if getattr(site, "ssl_enabled", False) else "http"
    return f"{scheme}://{site.domain}", site.domain


def compose_project(app: SiteApp) -> str:
    return f"spanel-{owner_linux_user(app)}-{validate_name(app.name)}"


def render_compose(app: SiteApp, *, enforce_registry: Optional[bool] = None) -> str:
    """Build the compose file the server runs, from the imported one.

    Regenerated on every deploy rather than stored, so a port move or a new
    memory cap lands without the customer importing their file again.
    """
    from app.services import compose  # local import keeps the module cycle open

    plan = compose_plan(app, enforce_registry=enforce_registry)
    if not plan.ok:
        raise ValueError("; ".join(issue.message for issue in plan.issues) or "Compose file is not usable")
    uid, gid = owner_ids(app)
    return compose.render(
        plan,
        project=compose_project(app),
        published_port=validate_port(app.port),
        uid=uid,
        gid=gid,
        memory_mb=validate_memory_mb(app.memory_limit_mb),
        cpus=validate_cpu_limit(app.cpu_limit),
    )


def compose_pull(app: SiteApp) -> str:
    """Fetch every image the compose file names, before the unit starts."""
    result = shell.privileged(
        "site-app-compose-pull",
        helper_args=[owner_linux_user(app), validate_name(app.name)],
        check=False,
        timeout=1800,
        fallback=["bash", "-lc", "echo dry-run-compose-pull"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "docker compose pull failed").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]


def fetch_images(app: SiteApp) -> str:
    """Download whatever the app needs before it is asked to run.

    Both unit kinds pull implicitly when they start, but that happens with the
    old containers already gone: the site is down for as long as the download
    takes, and nothing reports why. Pulling first keeps what is running now
    serving, and a tag that does not exist is reported without stopping it.
    """
    if app.kind == "compose":
        return compose_pull(app)
    if app.kind == "docker":
        return pull_image(app)
    return ""


def write_runtime(app: SiteApp, *, enforce_registry: Optional[bool] = None) -> str:
    """Generate and reload the systemd unit for an app."""
    linux_user = owner_linux_user(app)
    enforce = _should_enforce_registry(app, enforce_registry)
    helper_args = [
        linux_user,
        validate_name(app.name),
        validate_kind(app.kind),
        f"--port={validate_port(app.port)}",
        f"--memory={validate_memory_mb(app.memory_limit_mb)}",
        f"--cpus={validate_cpu_limit(app.cpu_limit)}",
    ]
    if app.kind == "node":
        start_kind, start_arg = validate_start(app.start_kind, app.start_arg)
        helper_args += [
            f"--node-major={validate_node_major(app.node_major) or '22'}",
            f"--exec={start_kind}",
            f"--arg={start_arg}",
        ]
    elif app.kind == "python":
        start_kind, start_arg = validate_start(app.start_kind or "uvicorn", app.start_arg or "main:app")
        helper_args += [
            f"--exec={start_kind}",
            f"--arg={start_arg}",
        ]
    elif app.kind == "docker":
        helper_args += [
            f"--image={validate_image(app.image, enforce_registry=enforce)}",
            f"--container-port={validate_container_port(app.container_port)}",
        ]
    # A compose app carries its environment inside the generated file, so that
    # is what goes on stdin instead of an environment file.
    payload = render_compose(app, enforce_registry=enforce) if app.kind == "compose" else validate_env(app.env) + "\n"
    result = shell.privileged(
        "site-app-write",
        helper_args=helper_args,
        input=payload,
        fallback=["bash", "-lc", "cat >/dev/null && echo dry-run-unit"],
    )
    return (result.stdout or "").strip()


def control(app: SiteApp, action: str) -> str:
    if action not in CONTROL_ACTIONS:
        raise ValueError(f"Unsupported action. Allowed: {', '.join(sorted(CONTROL_ACTIONS))}")
    result = shell.privileged(
        "site-app-control",
        helper_args=[owner_linux_user(app), validate_name(app.name), action],
        check=False,
        fallback=["bash", "-lc", "echo dry-run"],
    )
    return ((result.stdout or "") + (result.stderr or "")).strip()


def active_state(app: SiteApp) -> str:
    try:
        return control(app, "is-active").splitlines()[0].strip()
    except (RuntimeError, ValueError, IndexError):
        return "unknown"


def is_running(app: SiteApp) -> bool:
    return active_state(app) == "active"


def compose_service_states(app: SiteApp) -> Optional[list[dict]]:
    """What each container in a compose app is actually doing.

    The unit only says whether `docker compose up` is still attached, and it is:
    a container that crash-loops leaves the unit active, so without asking Docker
    itself the panel would report a dead application as running.
    """
    result = shell.privileged(
        "site-app-compose-ps",
        helper_args=[owner_linux_user(app), validate_name(app.name)],
        check=False,
        timeout=90,
        fallback=["bash", "-lc", "echo ''"],
    )
    if result.returncode != 0:
        # Docker could not be asked. Saying nothing is wrong is better than
        # reporting an outage the panel has no evidence for.
        return None
    states: list[dict] = []
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries = json.loads(line)
        except json.JSONDecodeError:
            continue
        for entry in entries if isinstance(entries, list) else [entries]:
            if isinstance(entry, dict) and entry.get("service"):
                states.append(entry)
    return states


# A container Docker has restarted this many times, and which has been up for
# less than a moment, is going round in a loop rather than having had a bad day.
CRASH_LOOP_RESTARTS = 3
CRASH_LOOP_UPTIME_SECONDS = 180


def _container_uptime(started: str) -> float:
    """Seconds since a container last started, or a large number if unreadable."""
    from datetime import datetime, timezone

    text = (started or "").replace("Z", "+00:00")
    if "." in text:  # Docker prints nanoseconds; datetime stops at microseconds
        head, _, tail = text.partition(".")
        fraction, sign, offset = tail.partition("+")
        text = f"{head}.{fraction[:6]}{sign}{offset}" if sign else f"{head}.{fraction[:6]}"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return float("inf")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).total_seconds()


def compose_trouble(app: SiteApp) -> str:
    """A sentence naming the container that is not up, or an empty string."""
    states = compose_service_states(app)
    if states is None:
        return ""
    if not states:
        # `docker compose up` reaches this state while it downloads an image it
        # was never given beforehand: unit active, not one container to show.
        return "no container is running yet (an image may still be downloading)"

    problems: list[str] = []
    for entry in sorted(states, key=lambda item: str(item.get("service"))):
        name = str(entry.get("service"))
        state = str(entry.get("state") or "unknown")
        restarts = int(entry.get("restarts") or 0)
        if state != "running":
            problems.append(f"container '{name}' is {state}")
        elif restarts >= CRASH_LOOP_RESTARTS and _container_uptime(entry.get("started", "")) < CRASH_LOOP_UPTIME_SECONDS:
            # Up right now, but only because Docker just restarted it again.
            reason = " (out of memory)" if entry.get("oom") else f" (last exit code {entry.get('exit')})"
            problems.append(f"container '{name}' keeps restarting — {restarts} times so far{reason}")
    return "; ".join(problems)


def settled_state(
    app: SiteApp,
    checks: int = 4,
    delay: float = 1.5,
    activate_checks: Optional[int] = None,
) -> str:
    """The unit's state once it has had a moment to activate and settle.

    Compose stacks run ``ExecStartPre=docker compose down`` before starting
    containers, so systemd legitimately sits in ``activating`` for several
    seconds after ``restart``. Wait out transient activation states before
    sampling stability so healthy multi-container stacks are not falsely
    marked as failed.
    """
    transient = {"activating", "reloading", "deactivating"}
    wait_budget = (
        activate_checks
        if activate_checks is not None
        else (12 if getattr(app, "kind", "") == "compose" else 6)
    )
    state = active_state(app)
    waited = 0
    while state in transient and waited < max(0, wait_budget):
        time.sleep(delay)
        waited += 1
        state = active_state(app)

    for _ in range(max(0, checks - 1)):
        if state != "active":
            return state
        time.sleep(delay)
        state = active_state(app)
    return state


def logs(app: SiteApp, lines: int = 200) -> str:
    safe_lines = max(1, min(2000, int(lines or 200)))
    result = shell.privileged(
        "site-app-logs",
        helper_args=[owner_linux_user(app), validate_name(app.name), str(safe_lines)],
        check=False,
        fallback=["bash", "-lc", "echo 'no journal in development'"],
    )
    return (result.stdout or "") or (result.stderr or "")


def delete_runtime(app: SiteApp, name: str | None = None) -> None:
    """Remove an app's unit, container and environment file.

    *name* lets a rename tear down the unit the app used to run under; its files
    are never touched either way.
    """
    try:
        linux_user = owner_linux_user(app)
    except ValueError:
        return
    shell.privileged(
        "site-app-delete",
        helper_args=[linux_user, validate_name(name or app.name)],
        check=False,
        fallback=["bash", "-lc", "true"],
    )


def install_dependencies(app: SiteApp) -> str:
    if app.kind == "python":
        result = shell.privileged(
            "site-app-python-deps",
            helper_args=[
                owner_linux_user(app),
                validate_name(app.name),
            ],
            check=False,
            timeout=960,
            fallback=["bash", "-lc", "echo dry-run-python-install"],
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "pip install failed").strip()[-4000:])
        return (result.stdout or "").strip()[-4000:]
    if app.kind != "node":
        raise ValueError("Only Node.js and Python applications install dependencies")
    result = shell.privileged(
        "site-app-install-deps",
        helper_args=[
            owner_linux_user(app),
            validate_name(app.name),
            validate_node_major(app.node_major) or "22",
        ],
        check=False,
        timeout=960,
        fallback=["bash", "-lc", "echo dry-run-install"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "npm install failed").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]


_EXEC_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
_EXEC_STDIN_REL_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_DEPS_SUBDIR_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")

MAX_APP_ZIP_BYTES = 200 * 1024 * 1024
MAX_APP_ZIP_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_APP_ZIP_FILES = 25000
MAX_APP_ZIP_RATIO = 100.0


def validate_deps_subdir(subdir: Optional[str]) -> str:
    clean = (subdir or "").strip().replace("\\", "/")
    if not clean or clean == ".":
        return "."
    if clean.startswith("/") or ".." in clean.split("/"):
        raise ValueError("Subdirectory must be a safe relative path inside the application directory (e.g. 'backend' or '.').")
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.strip("/")
    if not clean or clean == ".":
        return "."
    if clean.startswith("/") or ".." in clean.split("/") or not _DEPS_SUBDIR_RE.fullmatch(clean):
        raise ValueError("Subdirectory must be a safe relative path inside the application directory (e.g. 'backend' or '.').")
    return clean


def inspect_zip_archive(
    zip_path: Path,
    *,
    strip_top_dir: bool = True,
    max_files: int = MAX_APP_ZIP_FILES,
    max_uncompressed_bytes: int = MAX_APP_ZIP_UNCOMPRESSED_BYTES,
    max_ratio: float = MAX_APP_ZIP_RATIO,
) -> dict:
    """Validate a zip archive against Zip-Slip, Zip-Bomb, and symlinks/special files."""
    import stat as stat_mod
    import zipfile

    compressed_total = zip_path.stat().st_size
    if compressed_total <= 0:
        raise ValueError("Uploaded zip archive is empty.")
    if compressed_total > MAX_APP_ZIP_BYTES:
        raise ValueError("Zip archive exceeds 200 MB compressed size limit.")

    try:
        zf = zipfile.ZipFile(zip_path, "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Uploaded file is not a valid .zip archive.") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ValueError(f"Zip archive contains too many entries (limit {max_files}).")

        entries: list[tuple[zipfile.ZipInfo, list[str]]] = []
        total_uncompressed = 0
        for info in infos:
            raw = info.filename
            if "\x00" in raw or "\\" in raw:
                raise ValueError(f"Unsafe archive member path: {raw!r}")
            if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
                raise ValueError(f"Absolute path not allowed in zip archive: {raw!r}")
            parts = [p for p in raw.split("/") if p]
            if any(p in (".", "..") for p in parts):
                raise ValueError(f"Path traversal ('..') not allowed in zip archive: {raw!r}")
            if not parts:
                continue
            if parts[0] == "__MACOSX" or parts[-1] == ".DS_Store":
                continue

            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and (
                stat_mod.S_ISLNK(mode)
                or stat_mod.S_ISFIFO(mode)
                or stat_mod.S_ISCHR(mode)
                or stat_mod.S_ISBLK(mode)
                or stat_mod.S_ISSOCK(mode)
            ):
                raise ValueError(f"Symlink or special file not allowed in zip archive: {raw!r}")

            if info.file_size < 0:
                raise ValueError(f"Invalid entry size in zip archive: {raw!r}")
            total_uncompressed += info.file_size
            if total_uncompressed > max_uncompressed_bytes:
                raise ValueError("Uncompressed archive size exceeds 1 GB limit.")
            if info.file_size > 1024 * 1024:
                if info.compress_size <= 0 or (info.file_size / info.compress_size) > max_ratio:
                    raise ValueError(f"Suspicious compression ratio (possible zip bomb) for {raw!r}.")
            entries.append((info, parts))

        if total_uncompressed > 10 * 1024 * 1024 and (total_uncompressed / compressed_total) > max_ratio:
            raise ValueError("Suspicious overall compression ratio (possible zip bomb).")

        stripped_prefix = ""
        if strip_top_dir and entries:
            top_names = {parts[0] for _i, parts in entries}
            has_root_file = any(len(parts) == 1 and not info.is_dir() for info, parts in entries)
            if len(top_names) == 1 and not has_root_file:
                stripped_prefix = next(iter(top_names))

        file_paths = []
        for info, parts in entries:
            rel_parts = parts[1:] if stripped_prefix else parts
            if not rel_parts or info.is_dir():
                continue
            file_paths.append("/".join(rel_parts))

        return {
            "entries_count": len(file_paths),
            "total_uncompressed": total_uncompressed,
            "stripped_prefix": stripped_prefix,
            "file_paths": file_paths,
        }


def _compute_app_dir_hints(app_dir: Path) -> dict:
    deps_subdirs: list[str] = []
    needs_deps_subdir = ""
    for cand in ("backend", "server", "api", "."):
        pkg = app_dir / "package.json" if cand == "." else app_dir / cand / "package.json"
        nm = app_dir / "node_modules" if cand == "." else app_dir / cand / "node_modules"
        if pkg.is_file() and not pkg.is_symlink():
            deps_subdirs.append(cand)
            if not needs_deps_subdir and not (nm.is_dir() and not nm.is_symlink()):
                needs_deps_subdir = cand

    init_sql_path = ""
    for sql_cand in ("infra/postgres/init.sql", "postgres/init.sql", "init.sql", "db/init.sql"):
        p = app_dir / sql_cand
        if p.is_file() and not p.is_symlink():
            init_sql_path = sql_cand
            break

    env_file_path = ""
    env_placeholders = False
    for env_cand in (".env", "backend/.env"):
        p = app_dir / env_cand
        if p.is_file() and not p.is_symlink():
            env_file_path = env_cand
            try:
                raw_env = p.read_text(encoding="utf-8", errors="ignore")[:32768]
                env_placeholders = any(m in raw_env for m in ("CHANGE_ME", "ChangeMe", "your_api_key", "REPLACE_ME"))
            except OSError:
                pass
            break

    has_compose = (app_dir / "docker-compose.yml").is_file() or (app_dir / "compose.yml").is_file()
    return {
        "deps_subdirs": deps_subdirs,
        "needs_deps_subdir": needs_deps_subdir,
        "has_init_sql": bool(init_sql_path),
        "init_sql_path": init_sql_path,
        "has_env_file": bool(env_file_path),
        "env_file_path": env_file_path,
        "env_has_placeholders": env_placeholders,
        "has_compose_file": has_compose,
    }


def extract_validated_zip_local(zip_path: Path, dest_dir: Path, *, strip_top_dir: bool = True) -> dict:
    """Safely extract a validated zip into dest_dir (used in dev/dry-run/unit tests)."""
    import zipfile

    plan = inspect_zip_archive(zip_path, strip_top_dir=strip_top_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stripped_prefix = plan["stripped_prefix"]
    files_extracted = 0
    bytes_extracted = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            parts = [p for p in info.filename.split("/") if p]
            if not parts or parts[0] == "__MACOSX" or parts[-1] == ".DS_Store":
                continue
            rel_parts = parts[1:] if stripped_prefix else parts
            if not rel_parts:
                continue
            target = dest_dir.joinpath(*rel_parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                raise ValueError(f"Refusing to overwrite symlink: {'/'.join(rel_parts)}")
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    bytes_extracted += len(chunk)
                    if bytes_extracted > MAX_APP_ZIP_UNCOMPRESSED_BYTES:
                        raise ValueError("Uncompressed archive size exceeds 1 GB limit.")
                    dst.write(chunk)
            if os.name != "nt":
                leaf = rel_parts[-1]
                mode = (info.external_attr >> 16) & 0xFFFF
                if leaf == ".env" or leaf.startswith(".env."):
                    os.chmod(target, 0o600)
                elif leaf.endswith(".sh") and bool(mode & 0o111):
                    os.chmod(target, 0o755)
                else:
                    os.chmod(target, 0o644)
            files_extracted += 1

    return {
        "ok": True,
        "files_extracted": files_extracted,
        "bytes_extracted": bytes_extracted,
        "stripped_prefix": stripped_prefix,
        "hints": _compute_app_dir_hints(dest_dir),
    }


def upload_app_zip(app: SiteApp, file_obj, *, strip_top_dir: bool = True, quota_check=None) -> dict:
    """Stream an uploaded .zip into a private temp file, validate, and extract via spanel-helper."""
    import tempfile

    tmp_fd, tmp_name = tempfile.mkstemp(prefix="spanel-app-zip-", suffix=".zip")
    tmp_path = Path(tmp_name)
    try:
        if os.name != "nt":
            os.chmod(tmp_path, 0o600)
        total = 0
        with os.fdopen(tmp_fd, "wb") as out:
            while True:
                chunk = file_obj.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_APP_ZIP_BYTES:
                    raise ValueError("Zip archive exceeds 200 MB compressed size limit.")
                out.write(chunk)

        plan = inspect_zip_archive(tmp_path, strip_top_dir=strip_top_dir)
        if quota_check is not None:
            quota_check(plan["total_uncompressed"])

        if settings.command_dry_run:
            return {
                "ok": True,
                "files_extracted": plan["entries_count"],
                "bytes_extracted": plan["total_uncompressed"],
                "stripped_prefix": plan["stripped_prefix"],
                "hints": {
                    "deps_subdirs": ["backend"] if any(p == "backend/package.json" for p in plan["file_paths"]) else [],
                    "needs_deps_subdir": "backend"
                    if any(p == "backend/package.json" for p in plan["file_paths"])
                    and not any(p.startswith("backend/node_modules/") for p in plan["file_paths"])
                    else "",
                    "has_init_sql": any(p.endswith("init.sql") for p in plan["file_paths"]),
                    "init_sql_path": next((p for p in plan["file_paths"] if p.endswith("init.sql")), ""),
                    "has_env_file": any(p in {".env", "backend/.env"} for p in plan["file_paths"]),
                    "env_file_path": next((p for p in plan["file_paths"] if p in {".env", "backend/.env"}), ""),
                    "env_has_placeholders": False,
                    "has_compose_file": any(p in {"docker-compose.yml", "compose.yml"} for p in plan["file_paths"]),
                },
            }

        with open(tmp_path, "rb") as stream:
            result = shell.privileged(
                "site-app-upload-zip",
                helper_args=[owner_linux_user(app), validate_name(app.name), "1" if strip_top_dir else "0"],
                stdin_file=stream,
                check=False,
                timeout=300,
                fallback=["bash", "-lc", "cat >/dev/null && echo '{\"ok\":true,\"files_extracted\":0,\"bytes_extracted\":0,\"stripped_prefix\":\"\",\"hints\":{}}'"],
            )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "Failed to extract zip archive").strip()[-2000:])
        try:
            parsed = json.loads((result.stdout or "").strip().splitlines()[-1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return {
            "ok": True,
            "files_extracted": plan["entries_count"],
            "bytes_extracted": plan["total_uncompressed"],
            "stripped_prefix": plan["stripped_prefix"],
            "hints": {},
        }
    finally:
        tmp_path.unlink(missing_ok=True)


def install_compose_dependencies(
    app: SiteApp,
    *,
    subdir: Optional[str] = "backend",
    node_major: Optional[str] = None,
) -> dict:
    """Run npm ci/install --omit=dev inside a validated subdirectory of a Docker/Compose app."""
    if app.kind not in {"compose", "docker"}:
        raise ValueError("Compose dependency install is only available for Docker and Docker Compose applications.")
    safe_subdir = validate_deps_subdir(subdir)
    helper_args = [owner_linux_user(app), validate_name(app.name), safe_subdir]
    if node_major:
        helper_args.append(validate_node_major(node_major))
    result = shell.privileged(
        "site-app-compose-deps",
        helper_args=helper_args,
        check=False,
        timeout=960,
        fallback=["bash", "-lc", f"echo dry-run-compose-deps:{safe_subdir}"],
    )
    output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if result.returncode != 0:
        raise RuntimeError((output or "npm ci failed")[-4000:])
    return {
        "ok": True,
        "subdir": safe_subdir,
        "output": output[-8000:],
    }


def validate_exec_stdin_rel_path(rel_path: Optional[str]) -> str:
    clean = (rel_path or "").strip().replace("\\", "/")
    if not clean:
        return "-"
    if clean.startswith("/") or ".." in clean.split("/"):
        raise ValueError("Stdin file path must be a safe relative path inside the application directory (e.g. infra/postgres/init.sql).")
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or ".." in clean.split("/") or not _EXEC_STDIN_REL_RE.fullmatch(clean):
        raise ValueError("Stdin file path must be a safe relative path inside the application directory (e.g. infra/postgres/init.sql).")
    return clean


_EXEC_LOCKS_GUARD = None
_ACTIVE_EXEC_APPS: set[int] = set()
EXEC_MAX_OUTPUT_BYTES = 1024 * 1024  # 1 MB hard streaming cap (Round 28 A1)


def _exec_lock_guard():
    global _EXEC_LOCKS_GUARD
    if _EXEC_LOCKS_GUARD is None:
        import threading

        _EXEC_LOCKS_GUARD = threading.Lock()
    return _EXEC_LOCKS_GUARD


def exec_in_app(
    app: SiteApp,
    *,
    command: str,
    service: Optional[str] = None,
    stdin_rel_path: Optional[str] = None,
) -> dict:
    """Run a bounded one-shot command inside a running Docker or Docker Compose container."""
    if app.kind not in {"docker", "compose"}:
        raise ValueError("Container command execution is only available for Docker and Docker Compose applications.")
    cmd = (command or "").strip()
    if not cmd or len(cmd) > 1000 or "\x00" in cmd or "\n" in cmd or "\r" in cmd:
        raise ValueError("Command must be a single line (1-1000 characters, no control characters).")

    if app.kind == "docker":
        target_service = "__single__"
    else:
        target_service = (service or app.web_service or "").strip().lower()
        if not _EXEC_SERVICE_RE.fullmatch(target_service):
            raise ValueError("Pick a valid Compose service name (lowercase letters, digits, hyphens, underscores).")
        plan = compose_plan(app)
        known_services = {s.name for s in plan.services}
        if known_services and target_service not in known_services:
            raise ValueError(f"Service '{target_service}' is not declared in this Compose stack.")

    safe_stdin_rel = validate_exec_stdin_rel_path(stdin_rel_path)
    app_key = int(getattr(app, "id", 0) or 0)
    guard = _exec_lock_guard()
    with guard:
        if app_key and app_key in _ACTIVE_EXEC_APPS:
            raise ValueError("Another command is already running in this application. Please wait for it to finish.")
        if app_key:
            _ACTIVE_EXEC_APPS.add(app_key)
    try:
        result = shell.privileged(
            "site-app-exec",
            helper_args=[owner_linux_user(app), validate_name(app.name), target_service, safe_stdin_rel, cmd],
            check=False,
            timeout=135,
            max_output_bytes=EXEC_MAX_OUTPUT_BYTES,
            fallback=["bash", "-lc", f"echo dry-run-exec:{target_service}"],
        )
    finally:
        if app_key:
            with guard:
                _ACTIVE_EXEC_APPS.discard(app_key)
    output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    return {
        "returncode": int(result.returncode),
        "ok": result.returncode == 0,
        "service": app.name if target_service == "__single__" else target_service,
        "output": output[-65536:],
    }


def _require_app_secret_key() -> bytes:
    # WEBHOOK_SECRET_KEY, when set, rotates every webhook URL and secret
    # without touching SECRET_KEY (sessions, encrypted settings).
    secret = (settings.webhook_secret_key or settings.secret_key or "").strip()
    if not secret:
        raise RuntimeError("SECRET_KEY is required for application webhook signing")
    return secret.encode("utf-8")


def webhook_token_for(app: SiteApp) -> str:
    """Deterministic HMAC-SHA256 URL endpoint token for 1-Click Git Auto-Deploy."""
    secret = _require_app_secret_key()
    msg = f"site-app-webhook-url:{app.id}:{app.owner_id}:{app.name}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]


def legacy_webhook_token_for(app: SiteApp) -> str:
    """Pre-v1.0.7 non-domain-separated token (used only to detect and report legacy webhook URLs).

    Those were always keyed with SECRET_KEY, never WEBHOOK_SECRET_KEY.
    """
    secret = (settings.secret_key or "").strip().encode("utf-8")
    if not secret:
        return ""
    msg = f"site-app-webhook:{app.id}:{app.owner_id}:{app.name}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]


def is_legacy_webhook_token(app: SiteApp, token: str) -> bool:
    expected_legacy = legacy_webhook_token_for(app)
    provided = (token or "").strip()
    return bool(expected_legacy and provided) and hmac.compare_digest(expected_legacy, provided)


def webhook_secret_for(app: SiteApp) -> str:
    """Dedicated HMAC signing secret for GitHub (X-Hub-Signature-256) / GitLab (X-Gitlab-Token),
    cryptographically separated from the URL path token.
    """
    secret = _require_app_secret_key()
    msg = f"site-app-webhook-secret:{app.id}:{app.owner_id}:{app.name}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def verify_webhook_token(app: SiteApp, token: str) -> bool:
    expected = webhook_token_for(app)
    provided = (token or "").strip()
    return bool(provided) and hmac.compare_digest(expected, provided)


def verify_github_webhook_signature(app: SiteApp, raw_body: bytes, signature_header: str | None) -> bool:
    """Verify GitHub X-Hub-Signature-256 HMAC-SHA256 against the raw webhook request body using the dedicated webhook secret."""
    sig = (signature_header or "").strip().lower()
    if not sig.startswith("sha256="):
        return False
    secret = webhook_secret_for(app).encode("utf-8")
    expected = "sha256=" + hmac.new(secret, raw_body or b"", hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def verify_gitlab_webhook_token(app: SiteApp, token_header: str | None) -> bool:
    """Verify GitLab X-Gitlab-Token header against the dedicated webhook secret."""
    provided = (token_header or "").strip()
    if not provided:
        return False
    expected = webhook_secret_for(app)
    return hmac.compare_digest(expected, provided)


def git_auto_deploy(app: SiteApp) -> dict:
    """Pull latest git commit in the application directory, install dependencies, and restart unit."""
    linux_user = owner_linux_user(app)
    safe_name = validate_name(app.name)
    pull_res = shell.privileged(
        "site-app-git-pull",
        helper_args=[linux_user, safe_name],
        check=False,
        timeout=300,
        fallback=["bash", "-lc", "echo 'Already up to date.'"],
    )
    git_output = ((pull_res.stdout or "") + "\n" + (pull_res.stderr or "")).strip()[-2000:]
    deps_output = ""
    try:
        if app.kind in {"node", "python"}:
            deps_output = install_dependencies(app)
        elif app.kind in {"docker", "compose"}:
            deps_output = fetch_images(app)
    except Exception as exc:
        deps_output = str(exc)

    write_runtime(app)
    if app.autostart:
        control(app, "enable")
    control(app, "restart")
    state = settled_state(app, checks=2, delay=0.5)
    return {
        "ok": state == "active" or settings.command_dry_run,
        "status": "running" if (state == "active" or settings.command_dry_run) else "error",
        "git_output": git_output,
        "deps_output": deps_output[:1000],
    }


def pull_image(app: SiteApp) -> str:
    if app.kind != "docker":
        raise ValueError("Only container applications pull an image")
    result = shell.privileged(
        "site-app-pull",
        helper_args=[validate_image(app.image, enforce_registry=_should_enforce_registry(app))],
        check=False,
        timeout=960,
        fallback=["bash", "-lc", "echo dry-run-pull"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "docker pull failed").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]


# --- server side runtime availability ---------------------------------------

def docker_status() -> dict:
    result = shell.privileged("docker-status", check=False, fallback=["bash", "-lc", "echo installed=no"])
    parsed = {}
    disk = []
    for line in (result.stdout or "").splitlines():
        if line.startswith("df="):
            # Type|Size|Reclaimable, straight from `docker system df`.
            parts = line[3:].split("|")
            if len(parts) == 3:
                disk.append({"type": parts[0], "size": parts[1], "reclaimable": parts[2]})
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            parsed[key.strip()] = value.strip()
    return {
        "installed": parsed.get("installed") == "yes",
        "version": parsed.get("version", ""),
        "active": parsed.get("active", ""),
        # Server-wide, not per customer: one image serves every tenant using it.
        "disk": disk,
    }


def export_payload(app: SiteApp, destination: str) -> int:
    """Write everything an application owns to *destination*, and say how big.

    Its directory and its volumes are both out of the panel's reach — parts of
    the directory belong to container users, the volumes live under /var/lib/
    docker — so this is the only way a backup can contain them.
    """
    result = shell.privileged(
        "site-app-export",
        helper_args=[owner_linux_user(app), validate_name(app.name), str(destination)],
        check=False,
        timeout=3600,
        fallback=["bash", "-lc", f"printf '' > {shlex.quote(str(destination))}; echo 0"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Could not export the application").strip()[-4000:])
    text = (result.stdout or "0").strip().splitlines()
    return int(text[-1]) if text and text[-1].isdigit() else 0


def import_payload(app: SiteApp, source: str) -> str:
    """Put a backed-up application's directory and volumes back."""
    result = shell.privileged(
        "site-app-import",
        helper_args=[owner_linux_user(app), validate_name(app.name), str(source)],
        check=False,
        timeout=3600,
        fallback=["bash", "-lc", "echo dry-run-app-import"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Could not restore the application").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]


def prune_docker() -> str:
    """Reclaim dead layers and build cache. Nothing in use is removed."""
    result = shell.privileged(
        "docker-prune",
        check=False,
        timeout=900,
        fallback=["bash", "-lc", "echo dry-run-docker-prune"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Docker prune failed").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]


def install_docker() -> str:
    result = shell.privileged(
        "docker-install",
        check=False,
        timeout=1800,
        fallback=["bash", "-lc", "echo dry-run-docker-install"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Docker install failed").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]


def installed_node_majors() -> list[str]:
    result = shell.privileged("node-list", check=False, fallback=["bash", "-lc", "true"])
    majors = [line.strip() for line in (result.stdout or "").splitlines() if NODE_MAJOR_RE.fullmatch(line.strip())]
    return sorted(majors, key=int)


def install_node(major: str) -> str:
    safe_major = validate_node_major(major)
    if not safe_major:
        raise ValueError("Node version is required")
    result = shell.privileged(
        "node-install",
        helper_args=[safe_major],
        check=False,
        timeout=900,
        fallback=["bash", "-lc", "echo dry-run-node-install"],
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Node install failed").strip()[-4000:])
    return (result.stdout or "").strip()[-4000:]
