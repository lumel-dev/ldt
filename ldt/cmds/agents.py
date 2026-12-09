"""`ldt agents` — los agentes de codigo que corren en Herdr, por repo.

Herdr (https://herdr.dev) es el multiplexor donde corren los agentes (Claude Code, Codex...):
cada uno en un pane, con su estado (working / blocked / idle / done). `ldt` no lo reemplaza
ni lo maneja por dentro: le habla por su CLI (`herdr api snapshot`, `herdr workspace ...`),
que devuelve JSON. En Windows su socket es un named pipe, y hablar el protocolo crudo no
agrega nada que la CLI no de.

- `status`: si el servidor esta vivo, los workspaces y cada agente con su repo y su estado.
- `open <repo>`: enfoca el workspace de ese repo, o lo crea y arranca el agente. Nunca
  duplica: si ya hay un pane parado en el repo, se usa ese.

Herdr no dice desde cuando un agente esta en su estado, solo un contador de cambios
(`state_change_seq`). `ldt` anota cuando vio cada cambio por primera vez en
`~/.ldt/agents.json`. Si ya lo habia visto en el estado anterior, `since` es el
momento en que vio el cambio (`since_known: true`), con la precision de cada cuanto se consulte
(la UI lo hace cada pocos segundos). Si es la primera vez que lo ve, es solo una cota: "al menos
desde" (`since_known: false`, y en texto sale con `+`).

No arranca el servidor de Herdr ni cierra nada: sin servidor, los dos comandos fallan con un
error claro (`error.code` en `--json`), y lo que se abre queda en Herdr como cualquier otro
workspace.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from ldt import core, ui

STATE = core.HOME / "agents.json"
STATUSES = ("working", "blocked", "idle", "done", "unknown")
AGENT_KINDS = (
    "claude", "codex", "gemini", "cursor", "copilot", "opencode", "amp", "pi", "devin", "droid",
    "kimi", "kiro", "cline", "qwen", "grok", "hermes", "kilo", "letta", "agy",
)


class HerdrError(Exception):
    """Un error esperable de Herdr: no esta, no hay servidor, o rechazo el pedido."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def find_herdr() -> str | None:
    """`herdr` a partir de `HERDR_BIN` / `HERDR_BIN_PATH`, del PATH o de donde lo deja su instalador."""
    for var in ("HERDR_BIN", "HERDR_BIN_PATH"):
        if os.environ.get(var):
            return os.environ[var]
    found = shutil.which("herdr")
    if found:
        return found
    exe = "herdr.exe" if core.IS_WIN else "herdr"
    candidates = [Path.home() / ".local" / "bin" / exe]
    if os.environ.get("LOCALAPPDATA"):
        candidates.insert(0, Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Herdr" / "bin" / exe)
    return next((str(c) for c in candidates if c.is_file()), None)


def herdr(args: list[str], session: str | None = None, timeout: float = 20) -> dict:
    """Corre la CLI de Herdr y devuelve su `result`. Los errores vienen como JSON, en stdout o stderr."""
    exe = find_herdr()
    if not exe:
        raise HerdrError("herdr_missing", "no encontre herdr: instalalo desde https://herdr.dev o defini HERDR_BIN")
    argv = [exe, *(["--session", session] if session else []), *args]
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if core.IS_WIN else {}
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, stdin=subprocess.DEVNULL, **kwargs,
        )
    except subprocess.TimeoutExpired:
        raise HerdrError("timeout", f"herdr {' '.join(args[:2])} no respondio en {timeout:.0f}s") from None
    except OSError as exc:
        raise HerdrError("herdr_missing", f"no pude ejecutar {exe}: {exc}") from None
    for stream in (proc.stdout, proc.stderr):
        try:
            data = json.loads(stream)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise HerdrError(err.get("code") or "herdr_error", err.get("message") or "herdr fallo")
        if isinstance(data, dict) and "result" in data:
            return data["result"]
    # Algunos comandos (`pane run`) no imprimen nada cuando salen bien.
    if proc.returncode == 0 and not proc.stdout.strip():
        return {}
    detail = (proc.stderr or proc.stdout).strip().splitlines()
    raise HerdrError("herdr_error", detail[-1] if detail else f"herdr salio con {proc.returncode}")


# --- estado: desde cuando ------------------------------------------------------------------


def _load_seen() -> dict:
    data = core.read_json(STATE)
    return data if isinstance(data, dict) else {}


def _save_seen(seen: dict) -> None:
    # Escritura atomica: varios agentes pueden estar corriendo `ldt agents status` a la vez.
    tmp = STATE.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(seen), encoding="utf-8")
    os.replace(tmp, STATE)


def track_since(agents: list[dict], session: str, now: float | None = None) -> None:
    """Completa `since` / `since_known` en cada agente y actualiza lo que se vio.

    La clave es sesion + terminal: el `pane_id` cambia si el pane se mueve, el terminal no.
    """
    now = time.time() if now is None else now
    seen = _load_seen()
    prefix = f"{session}:"
    fresh = {k: v for k, v in seen.items() if not k.startswith(prefix)}
    for a in agents:
        key = f"{session}:{a.get('terminal_id') or a['pane_id']}"
        mark = [a["status"], a.get("state_change_seq")]
        prev = seen.get(key)
        if prev and prev.get("mark") == mark:
            since, known = prev["since"], prev.get("known", False)
        else:
            # Ya lo veniamos mirando y cambio: el cambio fue entre la vista anterior y esta.
            since, known = now, bool(prev)
        a["since"] = since
        a["since_known"] = known
        fresh[key] = {"mark": mark, "since": since, "known": known}
    if fresh != seen:
        _save_seen(fresh)


# --- lectura ---------------------------------------------------------------------------------


def _repo_of(cwd: str | None) -> dict:
    """El proyecto al que pertenece el cwd de un pane: raiz y nombre, como los ve `ldt scan`."""
    if not cwd:
        return {"repo": None, "repo_name": None}
    path = Path(cwd)
    if not path.is_dir():
        return {"repo": None, "repo_name": None}
    root = core.find_root(path)
    # Sin marcador de proyecto `find_root` devuelve la misma carpeta: un pane en el home no
    # esta "en un repo".
    if not any((root / m).exists() for m in core.MARKERS):
        return {"repo": None, "repo_name": None}
    return {"repo": str(root), "repo_name": root.name}


def collect(session: str | None) -> dict:
    """La foto de Herdr, ya con agentes y workspaces asociados a repos."""
    snap = herdr(["api", "snapshot"], session)["snapshot"]
    panes = {p["pane_id"]: p for p in snap.get("panes", [])}
    # `agent list` trae nombre, sesion del agente y contador de cambios; el snapshot no.
    listed = herdr(["agent", "list"], session).get("agents", [])

    agents = []
    for a in listed:
        pane = panes.get(a.get("pane_id"), {})
        cwd = a.get("foreground_cwd") or a.get("cwd") or pane.get("cwd")
        agents.append(
            {
                "name": a.get("name"),
                "agent": a.get("display_agent") or a.get("agent"),
                "status": a.get("agent_status") or "unknown",
                "cwd": cwd,
                **_repo_of(cwd),
                "workspace_id": a.get("workspace_id"),
                "tab_id": a.get("tab_id"),
                "pane_id": a.get("pane_id"),
                "terminal_id": a.get("terminal_id"),
                "focused": bool(a.get("focused")),
                "title": a.get("terminal_title_stripped") or a.get("title"),
                "state_change_seq": a.get("state_change_seq"),
            }
        )
    track_since(agents, session or "default")

    workspaces = []
    for w in snap.get("workspaces", []):
        own = [p for p in snap.get("panes", []) if p.get("workspace_id") == w["workspace_id"]]
        # El cwd de un workspace es el de su primer pane: es donde se creo.
        cwd = own[0].get("cwd") if own else None
        workspaces.append(
            {
                "id": w["workspace_id"],
                "label": w.get("label"),
                "focused": bool(w.get("focused")),
                "status": w.get("agent_status") or "unknown",
                "panes": w.get("pane_count"),
                "cwd": cwd,
                **_repo_of(cwd),
            }
        )
    return {"version": snap.get("version"), "workspaces": workspaces, "agents": agents, "panes": list(panes.values())}


def _ago(since: float, known: bool) -> str:
    secs = max(0, int(time.time() - since))
    text = f"{secs}s" if secs < 90 else f"{secs // 60}m" if secs < 5400 else f"{secs // 3600}h{(secs % 3600) // 60:02d}"
    return text if known else f"+{text}"


def _fail(exc: HerdrError, as_json: bool, payload: dict) -> None:
    """Un error esperable: en `--json` sale igual el objeto, con `error`, y el codigo de salida es 1."""
    payload["error"] = {"code": exc.code, "message": str(exc)}
    if as_json:
        core.out(payload, True)
        raise SystemExit(1)
    core.die(str(exc))


# --- comandos --------------------------------------------------------------------------------


def cmd_status(a) -> None:
    session = a.session or "default"
    exe = find_herdr()
    installed = bool(exe) and Path(exe).is_file()
    payload: dict = {"herdr": {"installed": installed, "bin": exe, "session": session}, "server": {"running": False}}
    try:
        data = collect(a.session)
    except HerdrError as exc:
        _fail(exc, a.json, payload)
        return
    payload["herdr"]["version"] = data["version"]
    payload["server"]["running"] = True
    payload["workspaces"] = data["workspaces"]
    payload["agents"] = data["agents"]

    lines = [ui.kv("herdr", f"{ui.sym('ok')} sesion {session}  {ui.dim('v' + str(data['version']))}")]
    if not data["agents"]:
        lines.append(ui.kv("agentes", ui.dim("ninguno corriendo")))
    for ag in data["agents"]:
        mark = {"working": ui.sym("arrow"), "blocked": ui.sym("warn"), "idle": ui.sym("ok"), "done": ui.sym("ok")}
        state = ag["status"] if ag["status"] != "blocked" else ui.warn("blocked")
        lines.append(
            ui.kv(
                "agente",
                f"{mark.get(ag['status'], '?')} {ag['name'] or ag['pane_id']}  {ag['agent']}  {state} "
                f"{ui.dim(_ago(ag['since'], ag['since_known']))}  {ag['repo_name'] or ag['cwd'] or '?'}",
            )
        )
    lines.append(
        ui.kv("spaces", ", ".join(f"{w['label']}{'*' if w['focused'] else ''}" for w in data["workspaces"]) or ui.dim("ninguno"))
    )
    core.out(payload, a.json, "\n".join(lines))


def _agent_name(base: str, taken: set[str]) -> str:
    """Un nombre valido para Herdr (`[a-z][a-z0-9_-]{0,31}`) y unico entre los agentes vivos."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", base.lower()).strip("-_") or "agente"
    if not slug[0].isalpha():
        slug = f"a-{slug}"
    slug = slug[:28].rstrip("-_")
    name, n = slug, 2
    while name in taken:
        name = f"{slug}-{n}"
        n += 1
    return name


# Si un repo tiene varios agentes, `open` va al que necesita a la persona.
ATTENTION = {"blocked": 0, "done": 1}


def find_existing(root: Path, data: dict) -> dict | None:
    """Donde ya se esta trabajando en ese repo: el agente si hay uno (primero el que espera
    una respuesta, despues el que termino), si no el primer pane."""
    mine = [ag for ag in data["agents"] if core.belongs(ag.get("cwd"), root)]
    mine.sort(key=lambda ag: ATTENTION.get(ag.get("status"), 2))
    for ag in mine:
        return {"workspace_id": ag["workspace_id"], "pane_id": ag["pane_id"], "agent": ag}
    for pane in data["panes"]:
        if core.belongs(pane.get("cwd"), root):
            return {"workspace_id": pane["workspace_id"], "pane_id": pane["pane_id"], "agent": None}
    return None


def cmd_open(a) -> None:
    target = Path(a.repo) if a.repo else Path(a.cwd)
    if not target.is_absolute():
        target = Path(a.cwd) / target
    if not target.is_dir():
        core.die(f"no existe la carpeta {target}")
    root = core.find_root(target.resolve())
    payload: dict = {"repo": str(root), "session": a.session or "default"}
    try:
        data = collect(a.session)
        found = find_existing(root, data)
        if found:
            if found["agent"]:
                herdr(["agent", "focus", found["pane_id"]], a.session)
            else:
                herdr(["workspace", "focus", found["workspace_id"]], a.session)
            payload.update(action="focused", **found)
        else:
            created = herdr(["workspace", "create", "--cwd", str(root), "--label", root.name, "--focus"], a.session)
            pane_id = created["root_pane"]["pane_id"]
            name = _agent_name(root.name, {ag["name"] for ag in data["agents"] if ag.get("name")})
            payload.update(action="created", workspace_id=created["workspace"]["workspace_id"], pane_id=pane_id)
            try:
                started = herdr(
                    ["agent", "start", name, "--kind", a.agent, "--pane", pane_id, "--timeout", str(a.timeout * 1000)],
                    a.session, timeout=a.timeout + 10,
                )
                agent = started["agent"]
            except HerdrError as exc:
                # Un agente que arranca preguntando algo (confiar en la carpeta, login) esta
                # vivo y es de la persona contestarle: no es un error de `open`.
                if exc.code != "agent_not_ready":
                    raise
                agent = herdr(["agent", "get", name], a.session)["agent"]
            payload["agent"] = {"name": agent.get("name"), "agent": agent.get("agent"), "status": agent.get("agent_status")}
    except HerdrError as exc:
        _fail(exc, a.json, payload)
        return

    ag = payload.get("agent") or {}
    if payload["action"] == "focused":
        what = f"agente {ag['name']} ({ag['status']})" if ag else "workspace sin agente"
        text = f"{ui.sym('ok')} {root.name}: ya estaba abierto, enfocado ({what})"
    else:
        extra = ui.warn("  esta esperando una respuesta en Herdr") if ag.get("status") == "blocked" else ""
        text = f"{ui.sym('ok')} {root.name}: workspace nuevo con {ag.get('agent')} ({ag.get('name')}){extra}"
    core.out(payload, a.json, text)


def cmd_focus(a) -> None:
    """Enfoca un agente por su nombre o el pane que lo tiene (lo que da `status`)."""
    payload: dict = {"target": a.target, "session": a.session or "default"}
    try:
        agent = herdr(["agent", "get", a.target], a.session)["agent"]
        herdr(["agent", "focus", a.target], a.session)
    except HerdrError as exc:
        _fail(exc, a.json, payload)
        return
    payload.update(
        action="focused",
        workspace_id=agent.get("workspace_id"),
        pane_id=agent.get("pane_id"),
        agent={"name": agent.get("name"), "agent": agent.get("agent"), "status": agent.get("agent_status")},
    )
    core.out(payload, a.json, f"{ui.sym('ok')} enfocado {agent.get('name') or agent.get('pane_id')} ({agent.get('agent_status')})")


# --- plugin de Herdr ----------------------------------------------------------------------
#
# `herdr-plugin/herdr-plugin.toml` declara las acciones y cada una llama a
# `ldt agents plugin <accion>`: el plugin no tiene logica propia, traduce una accion de Herdr a
# un comando de `ldt`. Herdr corre las acciones con la carpeta del plugin como cwd y la del
# workspace en `HERDR_PLUGIN_CONTEXT_JSON`.

PLUGIN_ACTIONS = ("dev-start", "dev-stop", "open-browser", "open-editor", "logs")
LDT_PY = Path(__file__).resolve().parents[2] / "ldt.py"


def plugin_root(fallback: str) -> Path:
    """El proyecto sobre el que se invoco la accion: el cwd del workspace, si no el del pane."""
    try:
        ctx = json.loads(os.environ.get("HERDR_PLUGIN_CONTEXT_JSON") or "{}")
    except json.JSONDecodeError:
        ctx = {}
    for key in ("workspace_cwd", "focused_pane_cwd"):
        if ctx.get(key) and Path(ctx[key]).is_dir():
            return core.find_root(Path(ctx[key]))
    return core.find_root(Path(fallback))


def notify(title: str, body: str = "") -> None:
    """Un aviso en Herdr. Fuera de Herdr (o si falla) no pasa nada: el resultado sale igual por stdout."""
    if os.environ.get("HERDR_ENV") != "1":
        return
    args = ["notification", "show", title, *(["--body", body] if body else [])]
    try:
        herdr(args, timeout=5)
    except HerdrError:
        pass


def _ldt(args: list[str], cwd: Path) -> tuple[int, dict, str]:
    """Corre `ldt` (este mismo, el del repo del plugin) y devuelve codigo, JSON y error."""
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if core.IS_WIN else {}
    proc = subprocess.run(
        [sys.executable, str(LDT_PY), "--cwd", str(cwd), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, **kwargs,
    )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {}
    err = proc.stderr.strip().splitlines()
    return proc.returncode, data if isinstance(data, dict) else {}, (err[-1].removeprefix("error:").strip() if err else "")


def _running(root: Path) -> dict | None:
    from ldt.cmds import dev

    mine = [p for p in dev.all_live() if core.belongs(p.get("cwd"), root) and p.get("alive")]
    return next((p for p in mine if p.get("ready")), mine[0] if mine else None)


def _open_editor(root: Path) -> None:
    # `code` en Windows es un .cmd: va por cmd, con la carpeta como cwd (nada que citar).
    if core.IS_WIN:
        subprocess.Popen(["cmd", "/c", "code", "."], cwd=root, creationflags=subprocess.CREATE_NO_WINDOW)
    elif sys.platform == "darwin" and not shutil.which("code"):
        subprocess.Popen(["open", "-a", "Visual Studio Code", str(root)])
    else:
        subprocess.Popen(["code", "."], cwd=root, start_new_session=True)


def cmd_plugin(a) -> None:
    root = plugin_root(a.cwd)
    name = root.name
    payload: dict = {"action": a.action, "repo": str(root)}

    if a.action == "dev-start":
        code, data, err = _ldt(["dev", "start"], root)
        if code == 0:
            payload.update(ok=True, url=data.get("url"), port=data.get("port"))
            where = data.get("url") or (f":{data['port']}" if data.get("port") else "")
            notify(f"{name} levantado", where)
        else:
            payload.update(ok=False, error=err)
            notify(f"No pude levantar {name}", err)
    elif a.action == "dev-stop":
        code, data, err = _ldt(["dev", "stop"], root)
        stopped = data.get("stopped") or []
        payload.update(ok=code == 0, stopped=stopped, error=err or None)
        notify(f"{name} detenido" if stopped else f"{name} no estaba levantado por ldt")
    elif a.action == "open-browser":
        proc = _running(root)
        if proc and proc.get("url"):
            webbrowser.open(proc["url"])
            payload.update(ok=True, url=proc["url"])
        else:
            msg = "todavia esta arrancando" if proc else "no esta levantado: usa Levantar dev server"
            payload.update(ok=False, error=msg)
            notify(f"{name}: {msg}")
    elif a.action == "open-editor":
        _open_editor(root)
        payload.update(ok=True)
    elif a.action == "logs":
        # Un pane de shell comun debajo del actual: al cortar el follow queda la consola.
        try:
            pane = os.environ.get("HERDR_PANE_ID")
            split = herdr(["pane", "split", *([pane] if pane else []), "--direction", "down", "--cwd", str(root), "--focus"])
            new = split["pane"]["pane_id"]
            herdr(["pane", "run", new, "ldt dev logs -f"])
            payload.update(ok=True, pane_id=new)
        except HerdrError as exc:
            payload.update(ok=False, error=str(exc))
            notify(f"No pude abrir los logs de {name}", str(exc))

    text = f"{ui.sym('ok') if payload.get('ok') else ui.sym('err')} {a.action} {name}"
    if payload.get("error"):
        text += f": {payload['error']}"
    core.out(payload, a.json, text)
    if not payload.get("ok"):
        raise SystemExit(1)


def register(sub) -> None:
    p = sub.add_parser("agents", help="agentes de codigo en Herdr: estado por repo, abrir uno")
    g = p.add_subparsers(dest="cmd", required=True)

    s = g.add_parser("status", help="servidor de Herdr, workspaces y estado de cada agente")
    s.add_argument("--session", help="sesion de Herdr (default: la de siempre)")
    s.set_defaults(func=cmd_status)

    o = g.add_parser("open", help="enfocar el workspace de un repo, o crearlo con un agente")
    o.add_argument("repo", nargs="?", help="carpeta del repo (default: --cwd)")
    o.add_argument("--agent", default="claude", choices=AGENT_KINDS, help="que agente arrancar si hay que crearlo")
    o.add_argument("--session", help="sesion de Herdr (default: la de siempre)")
    o.add_argument("--timeout", type=int, default=45, help="segundos para que el agente arranque")
    o.set_defaults(func=cmd_open)

    f = g.add_parser("focus", help="enfocar un agente por nombre o pane (el que da status)")
    f.add_argument("target", help="nombre del agente o pane (ej. w2:p1)")
    f.add_argument("--session", help="sesion de Herdr (default: la de siempre)")
    f.set_defaults(func=cmd_focus)

    pl = g.add_parser("plugin", help="lo que corren las acciones del plugin de Herdr (herdr-plugin/)")
    pl.add_argument("action", choices=PLUGIN_ACTIONS)
    pl.set_defaults(func=cmd_plugin)
