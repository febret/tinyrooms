"""Mission-control supervisor process-ownership tests."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from server.mission_control.audit import McAuditLog
from server.mission_control.config import load_mc_config
from server.mission_control.registry import (
    STATUS_RUNNING,
    STATUS_STOPPED,
    InstanceRegistry,
)
from server.mission_control.supervisor import (
    SPAWN_LOG_MAX_BYTES,
    RestoredChildProcess,
    Supervisor,
    _proc_identity_matches,
    read_spawn_log_tail,
)
from tests.common import REPO_ROOT
from tests.mc_helpers import McHttpTestCase, mc_env


class _FakeProcess:
    def __init__(self, pid: int | None = 4242) -> None:
        self.pid = pid
        self.stdout = None
        self.terminated = False
        self.killed = False
        self._exited = threading.Event()

    def poll(self) -> int | None:
        return 0 if self._exited.is_set() else None

    def terminate(self) -> None:
        self.terminated = True
        self._exited.set()

    def kill(self) -> None:
        self.killed = True
        self._exited.set()

    def wait(self, timeout: float | None = None) -> int:
        if self._exited.wait(timeout):
            return 0
        raise subprocess.TimeoutExpired(["fake"], timeout)


class SupervisorPidTests(unittest.TestCase):
    def setUp(self) -> None:
        from tempfile import TemporaryDirectory

        self._temporary = TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.config = load_mc_config(env=mc_env(self.root), repo_root=REPO_ROOT)
        self.registry = InstanceRegistry()
        self.audit = McAuditLog()

    def make_supervisor(self, **kwargs: object) -> Supervisor:
        return Supervisor(self.config, self.registry, self.audit, **kwargs)  # type: ignore[arg-type]

    def spawn_config(self, **overrides: object) -> dict[str, object]:
        config: dict[str, object] = {
            "instance_id": "mc-pidtest",
            "client_url": "https://127.0.0.1:5099/pidtest",
            "name": "pidtest",
            "world_path": str(REPO_ROOT / "worlds" / "tutorial"),
            "worldstate_path": str(self.root / "worldstate.sqlite3"),
            "users_path": str(self.root / "users"),
            "host": "127.0.0.1",
            "port": 5099,
            "features": "",
            "admins": "",
            "mods": "*",
            "base_path": "/pidtest",
            "version_path": "",
            "version_id": "running",
        }
        config.update(overrides)
        return config

    def write_identity(self, instance_id: str, config: dict[str, object]) -> Path:
        directory = self.config.instances_path / instance_id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "instance.json").write_text(
            json.dumps({"instance_id": instance_id, "spawn_config": config}, indent=2) + "\n",
            encoding="utf-8",
        )
        return directory

    def test_start_persists_child_pid(self) -> None:
        supervisor = self.make_supervisor(spawn=lambda *args, **kwargs: _FakeProcess(pid=7777))
        record = supervisor.start(
            name="pidtest",
            world_path=REPO_ROOT / "worlds" / "tutorial",
            host="127.0.0.1",
            port=5099,
        )
        self.assertEqual(record.spawn_config["pid"], 7777)
        saved = json.loads((Path(record.instance_dir) / "instance.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["spawn_config"]["pid"], 7777)

    def test_restored_child_is_adopted_not_orphaned(self) -> None:
        adopted = _FakeProcess(pid=4321)
        self.write_identity("mc-adopted", self.spawn_config(instance_id="mc-adopted", pid=4321))
        with mock.patch.object(Supervisor, "_adopt_restored_process", return_value=adopted):
            supervisor = self.make_supervisor()
        record = self.registry.get("mc-adopted")
        self.assertIsNotNone(record)
        self.assertIs(record.process_handle, adopted)
        self.assertTrue(supervisor.stop("mc-adopted"))
        self.assertTrue(adopted.terminated)
        self.assertEqual(self.registry.get("mc-adopted").status, STATUS_STOPPED)

    def test_change_version_stops_restored_child_before_respawning(self) -> None:
        adopted = _FakeProcess(pid=4321)
        self.write_identity("mc-switch", self.spawn_config(instance_id="mc-switch", pid=4321))
        spawned: list[_FakeProcess] = []
        with mock.patch.object(Supervisor, "_adopt_restored_process", return_value=adopted):
            supervisor = self.make_supervisor(
                spawn=lambda *args, **kwargs: spawned.append(_FakeProcess(pid=9999)) or spawned[-1]
            )
        record = self.registry.get("mc-switch")
        self.registry.set_status("mc-switch", STATUS_RUNNING)
        self.registry.heartbeat("mc-switch", uptime_seconds=1.0)
        updated = supervisor.change_version(
            "mc-switch",
            version_id="v2",
            version_path=REPO_ROOT,
            world_path=REPO_ROOT / "worlds" / "tutorial",
        )
        self.assertIsNotNone(updated)
        self.assertTrue(adopted.terminated)
        self.assertEqual(len(spawned), 1)
        self.assertEqual(record.spawn_config["version_id"], "v2")
        self.assertEqual(record.spawn_config["pid"], 9999)

    def test_restart_refuses_unmanageable_live_child(self) -> None:
        supervisor = self.make_supervisor()
        record = self.registry.register_spawned(
            instance_id="mc-ghost",
            name="ghost",
            endpoint="https://127.0.0.1:5099",
            instance_dir=str(self.root / "ghost"),
            process_handle=None,
            base_path="/ghost",
            spawn_config=self.spawn_config(instance_id="mc-ghost"),
        )
        self.registry.set_status(record.instance_id, STATUS_RUNNING)
        with mock.patch.object(supervisor, "_saved_port_occupied", return_value=True):
            with mock.patch.object(supervisor, "_spawn_process") as spawn:
                self.assertIsNone(supervisor.restart("mc-ghost"))
                spawn.assert_not_called()
            self.assertFalse(supervisor.stop("mc-ghost"))

    def test_revive_clears_reported_build(self) -> None:
        record = self.registry.register_spawned(
            instance_id="mc-rev",
            name="rev",
            endpoint="https://127.0.0.1:5099",
            instance_dir=str(self.root / "rev"),
            process_handle=None,
            base_path="/rev",
            spawn_config=self.spawn_config(instance_id="mc-rev"),
        )
        record.version = "1.0.0"
        self.registry.revive("mc-rev", process_handle=_FakeProcess())
        self.assertIsNone(self.registry.get("mc-rev").version)

    def test_restored_handle_never_signals_unverified_pid(self) -> None:
        handle = RestoredChildProcess(999999, instance_id="mc-nope", port=5099)
        with mock.patch(
            "server.mission_control.supervisor._pid_alive", return_value=False
        ):
            self.assertEqual(handle.poll(), -1)
            handle.terminate()
            handle.kill()
            self.assertEqual(handle.wait(timeout=0.01), 0)

    def test_restored_handle_wait_times_out_while_child_lives(self) -> None:
        handle = RestoredChildProcess(999999, instance_id="mc-nope", port=5099)
        with mock.patch(
            "server.mission_control.supervisor._pid_alive", return_value=True
        ), mock.patch(
            "server.mission_control.supervisor._proc_identity_matches",
            return_value=True,
        ):
            with self.assertRaises(subprocess.TimeoutExpired):
                handle.wait(timeout=0.01)

    @unittest.skipUnless(sys.platform == "linux", "requires /proc")
    def test_proc_identity_match_requires_managed_environment(self) -> None:
        self.assertFalse(_proc_identity_matches(1, instance_id="mc-nope", port=5099))


class FleetPidGuardTests(McHttpTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.login()
        self.root = Path(self.temporary_directory.name)
        self.runtime = self.app.state.mc

    def register_pid_guarded(self) -> str:
        return self.runtime.registry.register_spawned(
            name="guarded",
            endpoint="https://127.0.0.1:5099",
            instance_dir=str(self.root / "guarded"),
            process_handle=None,
            base_path="/guarded",
            spawn_config={
                "name": "guarded",
                "world_path": str(REPO_ROOT / "worlds" / "tutorial"),
                "worldstate_path": str(self.root / "worldstate.sqlite3"),
                "users_path": str(self.root / "users"),
                "host": "127.0.0.1",
                "port": 5099,
                "features": "",
                "admins": "",
                "mods": "*",
                "base_path": "/guarded",
                "client_url": "https://127.0.0.1:5099/guarded",
                "pid": 1111,
            },
        ).instance_id

    @unittest.skipIf(os.name == "nt", "PID staleness is not enforceable on Windows")
    def test_stale_registration_is_rejected(self) -> None:
        instance_id = self.register_pid_guarded()
        response = self.client.post(
            "/api/mc/register",
            json={
                "instance_name": "guarded",
                "instance_id": instance_id,
                "endpoint": "https://127.0.0.1:5099",
                "base_path": "/guarded",
                "client_url": "https://127.0.0.1:5099/guarded",
                "version": "9.9.9",
                "pid": 2222,
            },
            headers={"x-mc-token": self.config.token},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "stale_instance")
        self.assertIsNone(self.runtime.registry.get(instance_id).version)

    def test_matching_pid_registers_and_heartbeats(self) -> None:
        instance_id = self.register_pid_guarded()
        response = self.client.post(
            "/api/mc/register",
            json={
                "instance_name": "guarded",
                "instance_id": instance_id,
                "endpoint": "https://127.0.0.1:5099",
                "base_path": "/guarded",
                "client_url": "https://127.0.0.1:5099/guarded",
                "version": "2.1.0",
                "pid": 1111,
            },
            headers={"x-mc-token": self.config.token},
        )
        self.assertEqual(response.status_code, 200)
        heartbeat = self.client.post(
            "/api/mc/heartbeat",
            json={"instance_id": instance_id, "uptime_seconds": 3, "pid": 1111},
            headers={"x-mc-token": self.config.token},
        )
        self.assertTrue(heartbeat.json()["ok"])

    @unittest.skipIf(os.name == "nt", "PID staleness is not enforceable on Windows")
    def test_stale_heartbeat_and_deregister_are_ignored(self) -> None:
        instance_id = self.register_pid_guarded()
        stale = self.client.post(
            "/api/mc/heartbeat",
            json={"instance_id": instance_id, "uptime_seconds": 3, "pid": 2222},
            headers={"x-mc-token": self.config.token},
        )
        self.assertEqual(stale.json()["code"], "stale_instance")
        deregister = self.client.post(
            "/api/mc/deregister",
            json={"instance_id": instance_id, "pid": 2222},
            headers={"X-MC-Token": self.config.token},
        )
        self.assertTrue(deregister.json()["ok"])
        self.assertNotEqual(self.runtime.registry.get(instance_id).status, STATUS_STOPPED)
        live = self.client.post(
            "/api/mc/deregister",
            json={"instance_id": instance_id, "pid": 1111},
            headers={"X-MC-Token": self.config.token},
        )
        self.assertTrue(live.json()["ok"])
        self.assertEqual(self.runtime.registry.get(instance_id).status, STATUS_STOPPED)


if __name__ == "__main__":
    unittest.main()


class SpawnLogTests(unittest.TestCase):
    setUp = SupervisorPidTests.setUp
    make_supervisor = SupervisorPidTests.make_supervisor
    spawn_config = SupervisorPidTests.spawn_config

    def _capture(self, supervisor: Supervisor, record: object, lines: list[str]) -> None:
        process = _FakeProcess(pid=5151)
        process.stdout = io.StringIO("".join(lines))
        supervisor._capture_output(record, process)  # type: ignore[arg-type]

    def _wait_for(self, path: Path, needle: str) -> str:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                if needle in text:
                    return text
            time.sleep(0.01)
        self.fail(f"{needle!r} never appeared in {path}")

    def test_child_output_is_persisted_beside_worldstate(self) -> None:
        supervisor = self.make_supervisor(spawn=lambda *args, **kwargs: _FakeProcess())
        record = self.registry.register_spawned(
            name="pidtest",
            endpoint="https://127.0.0.1:5099",
            instance_dir=str(self.root / "instance"),
            process_handle=None,
            base_path="/pidtest",
            spawn_config=self.spawn_config(),
        )
        log_path = self.root / "spawn.log"
        self._capture(supervisor, record, ["first\n", "ContentError: boom\n"])
        text = self._wait_for(log_path, "ContentError: boom")
        self._capture(supervisor, record, ["second run\n"])
        text = self._wait_for(log_path, "second run")
        self.assertEqual(text.count(" spawn pid=5151 ====="), 2)
        self.assertIn("first\n", text)
        self.assertEqual(read_spawn_log_tail(record.spawn_config, 1), ["second run"])

    def test_oversized_spawn_log_rotates_once(self) -> None:
        supervisor = self.make_supervisor(spawn=lambda *args, **kwargs: _FakeProcess())
        record = self.registry.register_spawned(
            name="pidtest",
            endpoint="https://127.0.0.1:5099",
            instance_dir=str(self.root / "instance"),
            process_handle=None,
            base_path="/pidtest",
            spawn_config=self.spawn_config(),
        )
        log_path = self.root / "spawn.log"
        log_path.write_text("x" * (SPAWN_LOG_MAX_BYTES + 1), encoding="utf-8")
        self._capture(supervisor, record, ["fresh\n"])
        text = self._wait_for(log_path, "fresh")
        self.assertNotIn("xxx", text)
        self.assertEqual((self.root / "spawn.log.1").stat().st_size, SPAWN_LOG_MAX_BYTES + 1)

    def test_unwritable_spawn_log_does_not_break_capture(self) -> None:
        supervisor = self.make_supervisor(spawn=lambda *args, **kwargs: _FakeProcess())
        blocker = self.root / "blocked"
        blocker.write_text("file, not a directory", encoding="utf-8")
        record = self.registry.register_spawned(
            name="pidtest",
            endpoint="https://127.0.0.1:5099",
            instance_dir=str(self.root / "instance"),
            process_handle=None,
            base_path="/pidtest",
            spawn_config=self.spawn_config(worldstate_path=str(blocker / "worldstate.sqlite3")),
        )
        self._capture(supervisor, record, ["still captured\n"])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not self.registry.logs(record.instance_id):
            time.sleep(0.01)
        self.assertEqual(self.registry.logs(record.instance_id), ["still captured"])


"""Same-origin world path and persisted identity migration tests."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.mission_control.audit import McAuditLog
from server.mission_control.config import load_mc_config
from server.mission_control.registry import InstanceRegistry
from server.mission_control.supervisor import Supervisor, same_origin_base_path, same_origin_client_url
from tests.common import REPO_ROOT
from tests.mc_helpers import mc_env


class SameOriginWorldTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)
        self.config = load_mc_config(
            env=mc_env(
                self.root,
                TRSERVER_MC_SAME_ORIGIN_WORLDS="1",
                TRSERVER_MC_WORLD_MAP=str(self.root / "worlds.map"),
                TRSERVER_MC_WORLD_MAP_RELOAD="true",
                TRSERVER_MC_PUBLIC_ORIGIN="https://tinyrooms.app",
                TRSERVER_MC_INSTANCE_PUBLIC_HOST="tinyrooms.app",
                TRSERVER_MC_INSTANCE_HOST="127.0.0.1",
            ),
            repo_root=REPO_ROOT,
        )

    def test_path_helpers_include_mc_base_path(self) -> None:
        self.assertEqual(same_origin_base_path("", "mc-one"), "/world/mc-one")
        self.assertEqual(same_origin_base_path("/base", "mc-one"), "/base/world/mc-one")
        self.assertEqual(
            same_origin_client_url("", "tinyrooms.app", "mc-one"),
            "https://tinyrooms.app/world/mc-one/",
        )
        self.assertEqual(
            same_origin_client_url("/base", "tinyrooms.app", "mc-one"),
            "https://tinyrooms.app/base/world/mc-one/",
        )

    def test_restore_migrates_legacy_identity(self) -> None:
        instance_dir = self.config.instances_path / "mc-legacy"
        instance_dir.mkdir(parents=True)
        identity = instance_dir / "instance.json"
        identity.write_text(
            json.dumps({
                "instance_id": "mc-legacy",
                "spawn_config": {
                    "instance_id": "mc-legacy",
                    "name": "tutorial",
                    "world_path": str(self.root / "world"),
                    "worldstate_path": str(instance_dir / "worldstate.sqlite3"),
                    "users_path": str(self.config.users_path),
                    "host": "0.0.0.0",
                    "port": 10000,
                    "features": "",
                    "admins": "",
                    "mods": "*",
                    "base_path": "",
                    "client_url": "https://tinyrooms.febret.com:10000",
                },
            }),
            encoding="utf-8",
        )

        registry = InstanceRegistry()
        Supervisor(self.config, registry, McAuditLog())
        record = registry.get("mc-legacy")
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.endpoint, "https://127.0.0.1:10000")
        self.assertEqual(record.base_path, "/world/mc-legacy")
        self.assertEqual(record.client_url, "https://tinyrooms.app/world/mc-legacy/")
        persisted = json.loads(identity.read_text(encoding="utf-8"))["spawn_config"]
        self.assertEqual(persisted["host"], "127.0.0.1")
        self.assertEqual(persisted["base_path"], "/world/mc-legacy")
        self.assertEqual(persisted["client_url"], "https://tinyrooms.app/world/mc-legacy/")


if __name__ == "__main__":
    unittest.main()


"""Nginx world-map generation and installation tests."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from server.mission_control.config import load_mc_config
from server.mission_control.registry import STATUS_RUNNING, STATUS_STOPPED, InstanceRegistry
from server.mission_control.world_map import WorldMapManager, render_world_map
from tests.common import REPO_ROOT
from tests.mc_helpers import mc_env


class WorldMapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)
        self.target = self.root / "nginx" / "tinyrooms-worlds.map"
        self.target.parent.mkdir(parents=True)
        self.config = load_mc_config(
            env=mc_env(
                self.root,
                TRSERVER_MC_SAME_ORIGIN_WORLDS="1",
                TRSERVER_MC_WORLD_MAP=str(self.target),
                TRSERVER_MC_WORLD_MAP_RELOAD="true",
            ),
            repo_root=REPO_ROOT,
        )
        self.registry = InstanceRegistry()

    def add_instance(self, instance_id: str, port: int, status: str = STATUS_RUNNING) -> None:
        record = self.registry.register_spawned(
            instance_id=instance_id,
            name=instance_id,
            endpoint=f"https://127.0.0.1:{port}",
            instance_dir=str(self.root / instance_id),
            process_handle=None,
            spawn_config={"port": port, "base_path": f"/world/{instance_id}"},
            base_path=f"/world/{instance_id}",
        )
        self.registry.set_status(record.instance_id, status)

    def test_renders_running_instances_and_skips_stopped(self) -> None:
        self.add_instance("mc-one", 10000)
        self.add_instance("mc-two", 10001, STATUS_STOPPED)
        content = render_world_map(self.registry.list())
        self.assertIn('mc-one "https://127.0.0.1:10000";', content)
        self.assertNotIn("mc-two", content)
        self.assertIn('default "";', content)

    def test_update_installs_map_and_reloads(self) -> None:
        self.add_instance("mc-one", 10000)
        calls: list[object] = []

        def runner(command: object, *, shell: bool = False) -> None:
            calls.append((command, shell))
            if isinstance(command, list) and command[:3] == ["sudo", "-n", "install"]:
                shutil.copyfile(command[-2], command[-1])

        manager = WorldMapManager(self.config, self.registry, command_runner=runner)
        manager.update()
        content = self.target.read_text(encoding="utf-8")
        self.assertIn('mc-one "https://127.0.0.1:10000";', content)
        self.assertTrue(any(isinstance(call[0], list) for call in calls))
        self.assertTrue(any(call[1] for call in calls))

    def test_reload_failure_restores_previous_map(self) -> None:
        self.add_instance("mc-one", 10000)
        self.target.write_text(
            'map $tinyrooms_world_id $tinyrooms_world_upstream {\n    default "";\n}\n',
            encoding="utf-8",
        )

        def runner(command: object, *, shell: bool = False) -> None:
            if isinstance(command, list) and command[:3] == ["sudo", "-n", "install"]:
                shutil.copyfile(command[-2], command[-1])
                return
            if shell:
                raise RuntimeError("reload failed")

        manager = WorldMapManager(self.config, self.registry, command_runner=runner)
        with self.assertRaises(RuntimeError):
            manager.update()
        self.assertNotIn("mc-one", self.target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
