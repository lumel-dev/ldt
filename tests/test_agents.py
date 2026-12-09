"""Tests de `ldt agents`. Sin Herdr: la CLI se simula con lo que devuelve de verdad.

    python -m unittest discover -s tests
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ldt.cmds import agents


def snapshot(panes: list[dict], workspaces: list[dict]) -> dict:
    return {"snapshot": {"version": "0.9.5", "panes": panes, "workspaces": workspaces}}


def fake_herdr(responses: dict):
    """Un `agents.herdr` que contesta por los dos primeros argumentos y anota las llamadas."""
    calls: list[list[str]] = []

    def run(args, session=None, timeout=20):
        calls.append(args)
        key = " ".join(args[:2])
        value = responses.get(key)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise AssertionError(f"llamada inesperada a herdr: {args}")
        return value

    return run, calls


def run_cmd(func, **kw) -> tuple[int, dict | str, str]:
    """Corre un comando y devuelve (codigo de salida, stdout parseado si es JSON, stderr)."""
    a = argparse.Namespace(json=True, session=None, **kw)
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            func(a)
        except SystemExit as exc:
            code = int(exc.code or 0)
    text = out.getvalue()
    try:
        return code, json.loads(text), err.getvalue()
    except json.JSONDecodeError:
        return code, text, err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patcher = mock.patch.object(agents, "STATE", self.tmp / "agents.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def repo(self, name: str) -> Path:
        path = self.tmp / name
        (path / "src").mkdir(parents=True)
        (path / "package.json").write_text("{}", encoding="utf-8")
        return path


class AgentName(unittest.TestCase):
    def test_valido_para_herdr(self):
        self.assertEqual(agents._agent_name("Barrio Radar API", set()), "barrio-radar-api")
        self.assertEqual(agents._agent_name("2026-web", set()), "a-2026-web")
        self.assertEqual(agents._agent_name("¡¡¡", set()), "agente")

    def test_unico_entre_los_vivos(self):
        self.assertEqual(agents._agent_name("web", {"web", "web-2"}), "web-3")

    def test_entra_en_32_caracteres(self):
        name = agents._agent_name("x" * 60, {"x" * 28})
        self.assertLessEqual(len(name), 32)
        self.assertRegex(name, r"^[a-z][a-z0-9_-]{0,31}$")


class Since(Base):
    def agent(self, status, seq):
        return {"pane_id": "w1:p1", "terminal_id": "term_1", "status": status, "state_change_seq": seq}

    def test_primera_vez_es_una_cota(self):
        a = self.agent("idle", 1)
        agents.track_since([a], "default", now=100)
        self.assertEqual((a["since"], a["since_known"]), (100, False))

    def test_mismo_estado_conserva_el_momento(self):
        agents.track_since([self.agent("idle", 1)], "default", now=100)
        a = self.agent("idle", 1)
        agents.track_since([a], "default", now=160)
        self.assertEqual((a["since"], a["since_known"]), (100, False))

    def test_un_cambio_visto_es_exacto(self):
        agents.track_since([self.agent("idle", 1)], "default", now=100)
        a = self.agent("working", 2)
        agents.track_since([a], "default", now=130)
        self.assertEqual((a["since"], a["since_known"]), (130, True))
        b = self.agent("working", 2)
        agents.track_since([b], "default", now=150)
        self.assertEqual((b["since"], b["since_known"]), (130, True))

    def test_olvida_los_agentes_que_ya_no_estan_sin_tocar_otras_sesiones(self):
        agents.track_since([self.agent("idle", 1)], "default", now=100)
        agents.track_since([self.agent("idle", 1)], "otra", now=100)
        agents.track_since([], "default", now=200)
        seen = json.loads(agents.STATE.read_text(encoding="utf-8"))
        self.assertEqual(list(seen), ["otra:term_1"])


class Status(Base):
    def test_agentes_con_repo_y_estado(self):
        repo = self.repo("web")
        run, _ = fake_herdr(
            {
                "api snapshot": snapshot(
                    panes=[
                        {"pane_id": "w1:p1", "workspace_id": "w1", "cwd": str(repo / "src")},
                        {"pane_id": "w2:p1", "workspace_id": "w2", "cwd": str(self.tmp)},
                    ],
                    workspaces=[
                        {"workspace_id": "w1", "label": "web", "focused": True, "agent_status": "blocked", "pane_count": 1},
                        {"workspace_id": "w2", "label": "tmp", "focused": False, "agent_status": "unknown", "pane_count": 1},
                    ],
                ),
                "agent list": {
                    "agents": [
                        {
                            "name": "web", "agent": "claude", "agent_status": "blocked", "cwd": str(repo / "src"),
                            "pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "terminal_id": "term_1",
                            "state_change_seq": 3,
                        }
                    ]
                },
            }
        )
        with mock.patch.object(agents, "herdr", run), mock.patch.object(agents, "find_herdr", return_value=__file__):
            code, data, _ = run_cmd(agents.cmd_status)
        self.assertEqual(code, 0)
        self.assertEqual(data["v"], 1)
        self.assertTrue(data["server"]["running"])
        (ag,) = data["agents"]
        self.assertEqual((ag["name"], ag["agent"], ag["status"]), ("web", "claude", "blocked"))
        self.assertEqual(ag["repo"], str(repo.resolve()))
        self.assertFalse(ag["since_known"])
        self.assertEqual([w["repo_name"] for w in data["workspaces"]], ["web", None])

    def test_sin_servidor_es_un_error_en_el_contrato(self):
        run, _ = fake_herdr({"api snapshot": agents.HerdrError("server_not_running", "no herdr server is running")})
        with mock.patch.object(agents, "herdr", run), mock.patch.object(agents, "find_herdr", return_value=__file__):
            code, data, _ = run_cmd(agents.cmd_status)
        self.assertEqual(code, 1)
        self.assertFalse(data["server"]["running"])
        self.assertEqual(data["error"]["code"], "server_not_running")

    def test_sin_herdr(self):
        with mock.patch.object(agents, "find_herdr", return_value=None):
            code, data, _ = run_cmd(agents.cmd_status)
        self.assertEqual(code, 1)
        self.assertFalse(data["herdr"]["installed"])
        self.assertEqual(data["error"]["code"], "herdr_missing")


class Open(Base):
    def test_enfoca_el_agente_que_ya_esta_y_no_duplica(self):
        repo = self.repo("api")
        run, calls = fake_herdr(
            {
                "api snapshot": snapshot(
                    panes=[{"pane_id": "w3:p2", "workspace_id": "w3", "cwd": str(repo)}],
                    workspaces=[{"workspace_id": "w3", "label": "api"}],
                ),
                "agent list": {
                    "agents": [
                        {"name": "api", "agent": "codex", "agent_status": "idle", "cwd": str(repo),
                         "pane_id": "w3:p2", "workspace_id": "w3", "terminal_id": "t"}
                    ]
                },
                "agent focus": {"type": "ok"},
            }
        )
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_open, repo=str(repo / "src"), cwd=str(self.tmp), agent="claude", timeout=5)
        self.assertEqual(code, 0)
        self.assertEqual((data["action"], data["pane_id"]), ("focused", "w3:p2"))
        self.assertNotIn(["workspace", "create"], [c[:2] for c in calls])
        self.assertIn(["agent", "focus", "w3:p2"], calls)

    def test_un_pane_sin_agente_en_el_repo_tambien_cuenta(self):
        repo = self.repo("api")
        run, calls = fake_herdr(
            {
                "api snapshot": snapshot(
                    panes=[{"pane_id": "w1:p1", "workspace_id": "w1", "cwd": str(repo)}],
                    workspaces=[{"workspace_id": "w1", "label": "api"}],
                ),
                "agent list": {"agents": []},
                "workspace focus": {"type": "ok"},
            }
        )
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_open, repo=str(repo), cwd=str(self.tmp), agent="claude", timeout=5)
        self.assertEqual((code, data["action"]), (0, "focused"))
        self.assertIn(["workspace", "focus", "w1"], calls)

    def test_crea_el_workspace_y_arranca_el_agente(self):
        repo = self.repo("web")
        run, calls = fake_herdr(
            {
                "api snapshot": snapshot(panes=[], workspaces=[]),
                "agent list": {"agents": [{"name": "web", "pane_id": "w9:p1", "cwd": "C:/otro"}]},
                "workspace create": {"workspace": {"workspace_id": "w2"}, "root_pane": {"pane_id": "w2:p1"}},
                "agent start": {"agent": {"name": "web-2", "agent": "claude", "agent_status": "idle"}},
            }
        )
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_open, repo=str(repo), cwd=str(self.tmp), agent="claude", timeout=5)
        self.assertEqual(code, 0)
        self.assertEqual((data["action"], data["workspace_id"], data["agent"]["name"]), ("created", "w2", "web-2"))
        start = next(c for c in calls if c[:2] == ["agent", "start"])
        self.assertEqual(start[2], "web-2")  # "web" ya estaba tomado
        self.assertIn("--pane", start)

    def test_un_agente_que_arranca_preguntando_no_es_un_error(self):
        repo = self.repo("web")
        run, _ = fake_herdr(
            {
                "api snapshot": snapshot(panes=[], workspaces=[]),
                "agent list": {"agents": []},
                "workspace create": {"workspace": {"workspace_id": "w1"}, "root_pane": {"pane_id": "w1:p1"}},
                "agent start": agents.HerdrError("agent_not_ready", "blocked during startup"),
                "agent get": {"agent": {"name": "web", "agent": "claude", "agent_status": "blocked"}},
            }
        )
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_open, repo=str(repo), cwd=str(self.tmp), agent="claude", timeout=5)
        self.assertEqual((code, data["agent"]["status"]), (0, "blocked"))

    def test_sin_servidor(self):
        repo = self.repo("web")
        run, calls = fake_herdr({"api snapshot": agents.HerdrError("server_not_running", "no herdr server")})
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_open, repo=str(repo), cwd=str(self.tmp), agent="claude", timeout=5)
        self.assertEqual((code, data["error"]["code"]), (1, "server_not_running"))
        self.assertEqual(len(calls), 1)  # no intento crear nada


class Focus(Base):
    def test_open_prefiere_el_agente_que_espera_respuesta(self):
        repo = self.repo("api")
        listed = [
            {"name": "a1", "agent": "claude", "agent_status": "idle", "cwd": str(repo), "pane_id": "w1:p1", "workspace_id": "w1", "terminal_id": "t1"},
            {"name": "a2", "agent": "claude", "agent_status": "blocked", "cwd": str(repo), "pane_id": "w1:p2", "workspace_id": "w1", "terminal_id": "t2"},
        ]
        run, calls = fake_herdr(
            {
                "api snapshot": snapshot(panes=[], workspaces=[]),
                "agent list": {"agents": listed},
                "agent focus": {"type": "ok"},
            }
        )
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_open, repo=str(repo), cwd=str(self.tmp), agent="claude", timeout=5)
        self.assertEqual((code, data["pane_id"]), (0, "w1:p2"))
        self.assertIn(["agent", "focus", "w1:p2"], calls)

    def test_focus_por_pane(self):
        run, calls = fake_herdr(
            {
                "agent get": {"agent": {"name": "web", "agent": "claude", "agent_status": "blocked", "pane_id": "w2:p1", "workspace_id": "w2"}},
                "agent focus": {"type": "ok"},
            }
        )
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_focus, target="w2:p1")
        self.assertEqual((code, data["action"], data["agent"]["status"]), (0, "focused", "blocked"))
        self.assertEqual(calls[-1], ["agent", "focus", "w2:p1"])

    def test_focus_de_algo_que_no_existe(self):
        run, _ = fake_herdr({"agent get": agents.HerdrError("agent_not_found", "no agent w9:p9")})
        with mock.patch.object(agents, "herdr", run):
            code, data, _ = run_cmd(agents.cmd_focus, target="w9:p9")
        self.assertEqual((code, data["error"]["code"]), (1, "agent_not_found"))


class Plugin(Base):
    def test_el_repo_sale_del_workspace_del_contexto(self):
        repo = self.repo("web")
        # Herdr manda el cwd con el separador al final ("...\\repo\\").
        ctx = {"workspace_cwd": str(repo / "src") + agents.os.sep, "focused_pane_cwd": str(self.tmp)}
        with mock.patch.dict(agents.os.environ, {"HERDR_PLUGIN_CONTEXT_JSON": json.dumps(ctx)}):
            self.assertEqual(agents.plugin_root(str(self.tmp)), repo.resolve())

    def test_sin_contexto_usa_el_cwd(self):
        repo = self.repo("web")
        with mock.patch.dict(agents.os.environ, {"HERDR_PLUGIN_CONTEXT_JSON": "no es json"}):
            self.assertEqual(agents.plugin_root(str(repo / "src")), repo.resolve())

    def test_dev_start_llama_a_ldt_y_avisa(self):
        repo = self.repo("web")
        avisos = []
        ok = (0, {"url": "http://localhost:3000/", "port": 3000}, "")
        with mock.patch.object(agents, "_ldt", return_value=ok) as ldt, mock.patch.object(
            agents, "notify", side_effect=lambda t, b="": avisos.append((t, b))
        ):
            code, data, _ = run_cmd(agents.cmd_plugin, action="dev-start", cwd=str(repo))
        self.assertEqual((code, data["ok"], data["url"]), (0, True, "http://localhost:3000/"))
        self.assertEqual(ldt.call_args.args, (["dev", "start"], repo.resolve()))
        self.assertEqual(avisos, [("web levantado", "http://localhost:3000/")])

    def test_abrir_sin_server_levantado_avisa_y_falla(self):
        repo = self.repo("web")
        with mock.patch.object(agents, "_running", return_value=None), mock.patch.object(agents, "notify"), mock.patch.object(
            agents.webbrowser, "open"
        ) as abrir:
            code, data, _ = run_cmd(agents.cmd_plugin, action="open-browser", cwd=str(repo))
        self.assertEqual((code, data["ok"]), (1, False))
        abrir.assert_not_called()


class HerdrCli(unittest.TestCase):
    """`agents.herdr` sobre lo que imprime la CLI real: `result` en stdout, errores en stdout o stderr."""

    def call(self, stdout="", stderr="", code=0):
        done = subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)
        with mock.patch.object(agents, "find_herdr", return_value="herdr"), mock.patch.object(
            agents.subprocess, "run", return_value=done
        ) as run:
            return agents.herdr(["workspace", "list"], session="s1"), run

    def test_devuelve_result_y_pasa_la_sesion(self):
        result, run = self.call(stdout='{"id":"cli","result":{"type":"workspace_list","workspaces":[]}}')
        self.assertEqual(result["type"], "workspace_list")
        self.assertEqual(run.call_args.args[0][:3], ["herdr", "--session", "s1"])

    def test_error_en_stderr(self):
        with self.assertRaises(agents.HerdrError) as ctx:
            self.call(stderr='{"error":{"code":"server_not_running","message":"no server"},"id":"x"}', code=1)
        self.assertEqual(ctx.exception.code, "server_not_running")

    def test_sin_salida_y_codigo_0_es_exito(self):
        result, _ = self.call(stdout="", code=0)  # `pane run` no imprime nada
        self.assertEqual(result, {})

    def test_salida_que_no_es_json(self):
        with self.assertRaises(agents.HerdrError) as ctx:
            self.call(stderr="error: unknown command\n", code=2)
        self.assertEqual((ctx.exception.code, str(ctx.exception)), ("herdr_error", "error: unknown command"))


if __name__ == "__main__":
    unittest.main()
