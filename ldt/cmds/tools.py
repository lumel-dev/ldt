"""`ldt tools` — Node, Python, uv, pnpm y Rust de esta máquina contra los que usan tus repos.

Existe porque nada mantiene la máquina de desarrollo igual a producción. Dependabot o Renovate
suben la imagen de Node y de Python en los Dockerfiles, pero nadie actualiza el Node local; y
el `packageManager` (pnpm) ni siquiera lo miran: puede quedar muchas versiones atrás sin un
aviso.

- `check` compara tres columnas: lo instalado acá, lo que usan los repos y lo último publicado
  (sólo para pnpm, corepack y uv: Node y Python ya los siguen los bots en los Dockerfiles).
  También dice qué repos quedaron con otra versión que el resto.
- `sync` lleva la máquina a **la versión de los repos, nunca más adelante**: lo que anda acá
  tiene que andar en el deploy. Si lo local está adelante, sólo lo avisa: bajar Node de versión
  por su cuenta rompe más de lo que arregla.

Rust es distinto: ningún repo fija una versión (no hay `rust-toolchain.toml`), y lo que se
compila con él son apps de escritorio, no un deploy que haya que igualar. Cuenta para los repos
con `Cargo.toml` (en la raíz o en `src-tauri/`), y la referencia es la última estable: `sync`
corre `rustup update stable` si lo local quedó atrás. No marca `outdated`, porque no hay versión
de repo que subir. Tauri no entra acá: es una dependencia de cada repo, y la siguen Dependabot y
la CI.

Los repos se buscan hasta tres niveles debajo de la carpeta de trabajo (`--root`, `LDT_REPOS`
o, si no, la carpeta donde está clonado `ldt`). La versión de cada uno sale de su rama default
en `origin` (`--fetch` la actualiza antes), no del working tree: una rama a medio hacer no
tiene que mover la máquina.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from ldt import core

# Lo habitual es clonar `ldt` al lado de los repos: su carpeta padre es la de trabajo.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]
LOG = core.HOME / "logs" / "tools-sync.log"

# winget: id del paquete. Python va por minor (Python.Python.3.14), se completa al usarlo.
WINGET = {"node": "OpenJS.NodeJS.LTS", "uv": "astral-sh.uv", "python": "Python.Python.{minor}"}
RUST_LATEST = "https://api.github.com/repos/rust-lang/rust/releases/latest"
# Ejecutables que, abiertos, impiden actualizar: winget no pisa un uv.exe portable en uso, y
# rustup no puede reemplazar el toolchain mientras compila algo.
IN_USE = {"uv": ("uv.exe",), "rust": ("cargo.exe", "rustc.exe")}
LATEST = {  # de dónde sale lo último publicado
    "pnpm": "https://registry.npmjs.org/pnpm/latest",
    "corepack": "https://registry.npmjs.org/corepack/latest",
    "uv": "https://pypi.org/pypi/uv/json",
}


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    """subprocess.run sin abrir una consola. La tarea semanal corre `sync` con pythonw, que no
    tiene consola: sin CREATE_NO_WINDOW, cada git, pnpm o winget abre la suya un instante (al
    iniciar Windows, si la corrida se había perdido, son decenas de ventanas parpadeando)."""
    if sys.platform == "win32":
        kw.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(cmd, capture_output=True, **kw)


def _v(s: str | None) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", s or "")
    return tuple(int(x) for x in m.groups()) if m else None


def _s(v: tuple[int, ...] | None) -> str | None:
    return ".".join(map(str, v)) if v else None


def _git(repo: Path, *args: str) -> str:
    r = _run(["git", "-C", str(repo), *args], text=True, encoding="utf-8")
    return r.stdout if r.returncode == 0 else ""


def _root(args) -> Path:
    return Path(getattr(args, "root", None) or os.environ.get("LDT_REPOS") or DEFAULT_ROOT).expanduser()


def _ignored(args) -> set[str]:
    """Repos que no cuentan (legacy, forks congelados): `--ignore` y `LDT_TOOLS_IGNORE`.
    Sin esto, uno viejo a propósito aparece siempre como desalineado."""
    names = set(getattr(args, "ignore", None) or [])
    names.update(n.strip() for n in os.environ.get("LDT_TOOLS_IGNORE", "").split(",") if n.strip())
    return names


def _repos(root: Path, ignore: set[str]) -> list[Path]:
    """Los clones debajo de root, hasta tres niveles (clientes/<cliente>/<repo>)."""
    found = []
    for depth in ("*", "*/*", "*/*/*"):
        for git in root.glob(f"{depth}/.git"):
            if "node_modules" not in git.parts and git.parent.name not in ignore:
                found.append(git.parent)
    return sorted(found)


def _branch(repo: Path) -> str:
    """La rama default de origin (origin/HEAD), o main / master si el clon no la conoce."""
    head = _git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
    if head:
        return head
    for ref in ("origin/main", "origin/master"):
        if _git(repo, "rev-parse", "--verify", "-q", ref).strip():
            return ref
    return "origin/main"


def _files(repo: Path, ref: str) -> dict[str, str]:
    """package.json, Dockerfile y workflows tal como están en la rama default."""
    out = {}
    for name in ("package.json", "Dockerfile"):
        text = _git(repo, "show", f"{ref}:{name}")
        if text:
            out[name] = text
    for wf in _git(repo, "ls-tree", "--name-only", ref, ".github/workflows/").split():
        out[wf] = _git(repo, "show", f"{ref}:{wf}")
    return out


def repo_versions(root: Path, ignore: set[str], fetch: bool = False) -> dict[str, dict[str, list[str]]]:
    """{herramienta: {versión: [repos que la usan]}}."""
    found: dict[str, dict[str, list[str]]] = {k: {} for k in ("node", "python", "uv", "pnpm", "corepack", "rust")}

    def add(tool: str, version: str | None, repo: Path) -> None:
        if version:
            found[tool].setdefault(version, []).append(repo.name)

    for repo in _repos(root, ignore):
        ref = _branch(repo)
        if fetch:
            _git(repo, "fetch", "-q", "origin", ref.split("/", 1)[1])
        files = _files(repo, ref)
        pkg = files.get("package.json", "")
        if pkg:
            try:
                pm = json.loads(pkg).get("packageManager", "")
            except ValueError:
                pm = ""
            if pm.startswith("pnpm@"):
                add("pnpm", _s(_v(pm)), repo)
        if _git(repo, "ls-tree", "--name-only", ref, "Cargo.toml", "src-tauri/Cargo.toml").strip():
            add("rust", "stable", repo)
        docker = files.get("Dockerfile", "")
        for tool, rx in (
            ("node", r"^FROM node:(\d+\.\d+\.\d+)"),
            ("python", r"^FROM python:(\d+\.\d+\.\d+)"),
            ("uv", r"astral-sh/uv:(\d+\.\d+\.\d+)"),
            ("corepack", r"corepack@(\d+\.\d+\.\d+)"),
        ):
            for v in set(re.findall(rx, docker, flags=re.M)):
                add(tool, v, repo)
        for name, text in files.items():
            if name.startswith(".github/") and "setup-uv" in text:
                for v in set(re.findall(r'^\s+version:\s*"?(\d+\.\d+\.\d+)"?', text, flags=re.M)):
                    add("uv", v, repo)
    return found


def local_versions() -> dict[str, str | None]:
    def ask(*cmd: str) -> str | None:
        exe = shutil.which(cmd[0])
        if not exe:
            return None
        r = _run([exe, *cmd[1:]], text=True)
        return _s(_v(r.stdout + r.stderr))

    return {
        "node": ask("node", "-v"),
        "python": ask("python", "--version") or ask("python3", "--version"),
        "uv": ask("uv", "--version"),
        "pnpm": ask("pnpm", "-v"),
        "corepack": None,  # sólo se usa adentro de las imágenes
        "rust": ask("rustc", "--version"),
    }


def latest_versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for tool, url in LATEST.items():
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                data = json.load(r)
            out[tool] = data.get("version") or data.get("info", {}).get("version")
        except Exception:
            out[tool] = None
    return out


def latest_rust() -> str | None:
    """La última estable, del release de GitHub (la API pide un User-Agent)."""
    try:
        req = urllib.request.Request(RUST_LATEST, headers={"User-Agent": "ldt", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return _s(_v(json.load(r).get("tag_name")))
    except Exception:
        return None


def _rust_row(users: list[str], local: str | None) -> dict:
    latest = latest_rust()
    lv, tv = _v(local), _v(latest)
    if not lv:
        state = "falta"
    elif not tv:
        state = "?"  # sin red: no se sabe, y sync no toca nada
    else:
        state = "ok" if lv >= tv else "atrasado"
    return {
        "tool": "rust",
        "local": local,
        "repos": "stable",
        "latest": latest,
        "local_state": state,
        "outdated": False,  # ningún repo fija versión: no hay nada que subir en los repos
        "behind_repos": [],
        "used_by": sorted(users),
    }


def report(root: Path, ignore: set[str], fetch: bool = False, with_latest: bool = True) -> list[dict]:
    repos, local = repo_versions(root, ignore, fetch), local_versions()
    latest = latest_versions() if with_latest else {}
    rows = []
    for tool, versions in repos.items():
        if tool == "rust":
            # Sólo si algún repo lo usa; la última estable se consulta igual en sync, que es
            # justamente contra lo que se actualiza.
            if versions:
                rows.append(_rust_row(versions["stable"], local.get("rust")))
            continue
        target = max(versions, key=_v) if versions else None
        lat = latest.get(tool)
        loc = local.get(tool)
        lv, tv = _v(loc), _v(target)
        if tool == "corepack":
            state = "-"
        elif not lv:
            state = "falta"
        elif not tv:
            state = "?"
        else:
            state = "ok" if lv == tv else ("atrasado" if lv < tv else "adelante")
        rows.append(
            {
                "tool": tool,
                "local": loc,
                "repos": target,
                "latest": lat,
                "local_state": state,
                # Hay versión nueva que todavía no está en los repos: hay que subirla.
                "outdated": bool(lat and tv and _v(lat) > tv),
                # Repos que usan otra versión que el resto: hay que alinearlos.
                "behind_repos": sorted(r for v, rs in versions.items() if v != target for r in rs),
            }
        )
    return rows


def _updater(tool: str, version: str) -> list[str] | None:
    if tool == "rust":
        exe = shutil.which("rustup")
        return [exe, "update", "stable", "--no-self-update"] if exe else None
    if tool == "pnpm":
        exe = shutil.which("pnpm")
        return [exe, "self-update", version] if exe else None
    if sys.platform != "win32" or not shutil.which("winget"):
        return None
    pkg = WINGET[tool].format(minor=".".join(version.split(".")[:2]))
    return [
        "winget", "upgrade", "--id", pkg, "--exact", "--version", version, "--silent",
        "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity",
    ]


def _in_use(tool: str) -> int:
    """Cuántos procesos tienen abierto un ejecutable que la actualización tiene que pisar (ver
    IN_USE). Node y Python son MSI y se reemplazan igual."""
    names = IN_USE.get(tool)
    if not names or sys.platform != "win32":
        return 0
    count = 0
    for name in names:
        r = _run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"], text=True)
        count += sum(1 for line in r.stdout.splitlines() if line.lower().startswith(f'"{name}"'))
    return count


def _check_root(root: Path) -> None:
    if not root.is_dir():
        core.die(f"no existe la carpeta de repos {root} (pasala con --root o LDT_REPOS)")


def cmd_check(args):
    root = _root(args)
    _check_root(root)
    rows = report(root, _ignored(args), fetch=args.fetch)
    text = core.table(
        [
            {**r, "repos": r["repos"] or "-", "local": r["local"] or "-", "latest": r["latest"] or "-",
             "nuevo": "SI" if r["outdated"] else "", "desalineados": ", ".join(r["behind_repos"])}
            for r in rows
        ],
        ["tool", "local", "local_state", "repos", "latest", "nuevo", "desalineados"],
    )
    core.out({"root": str(root), "tools": rows}, args.json, f"repos en {root}\n{text}")


def cmd_sync(args):
    root = _root(args)
    _check_root(root)
    rows = report(root, _ignored(args), fetch=args.fetch, with_latest=False)
    lines, done = [], []
    for r in rows:
        target = r["latest"] if r["tool"] == "rust" else r["repos"]
        if r["local_state"] not in ("atrasado", "falta") or not target:
            if r["local_state"] == "adelante":
                lines.append(f"{r['tool']}: local {r['local']} adelante de los repos ({r['repos']}), no se toca")
            continue
        cmd = _updater(r["tool"], target)
        if not cmd:
            lines.append(f"{r['tool']}: {r['local'] or 'no instalado'} -> {target}: actualizar a mano")
            continue
        if args.dry_run:
            lines.append(f"{r['tool']}: {r['local'] or 'no instalado'} -> {target} ({' '.join(cmd[:4])} ...)")
            continue
        busy = _in_use(r["tool"])
        if busy:
            # winget no puede reemplazar un .exe abierto ("remove: Acceso denegado"). Los uv.exe
            # vivos suelen ser servidores MCP que el agente levantó con uvx: no se cierran.
            lines.append(f"{r['tool']}: {r['local']} -> {target} pendiente: {busy} proceso(s) usándolo, se reintenta la próxima corrida")
            continue
        res = _run(cmd, text=True, encoding="utf-8", errors="replace")
        ok = res.returncode == 0
        tail = (res.stdout + res.stderr).strip().splitlines()[-1:] if not ok else []
        lines.append(f"{r['tool']}: {r['local'] or 'no instalado'} -> {target} {'ok' if ok else 'FALLO'} {' '.join(tail)}".rstrip())
        done.append({"tool": r["tool"], "from": r["local"], "to": target, "ok": ok})
    if not lines:
        lines.append("todo igual que los repos")
    if not args.dry_run:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M')}\n" + "".join(f"  {x}\n" for x in lines))
    core.out({"changes": done, "lines": lines}, args.json, "\n".join(lines))
    if any(not d["ok"] for d in done):
        raise SystemExit(1)


def _common(p) -> None:
    p.add_argument("--fetch", action="store_true", help="git fetch de la rama default en cada repo antes de leer")
    p.add_argument("--root", help="carpeta con los repos (default: LDT_REPOS, o donde esta clonado ldt)")
    p.add_argument("--ignore", action="append", metavar="REPO", help="repo a no contar (legacy); repetible. Tambien LDT_TOOLS_IGNORE=a,b")


def register(sub):
    p = sub.add_parser("tools", help="Node, Python, uv, pnpm y Rust de esta maquina contra los de tus repos")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("check", help="local vs repos vs ultima publicada (pnpm, corepack, uv, Rust)")
    _common(c)
    c.set_defaults(func=cmd_check)
    y = s.add_parser("sync", help="llevar esta maquina a las versiones de los repos (nunca mas adelante)")
    _common(y)
    y.add_argument("--dry-run", action="store_true", help="mostrar que haria, sin instalar nada")
    y.set_defaults(func=cmd_sync)
