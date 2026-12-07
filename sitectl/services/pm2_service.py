from __future__ import annotations

import json
import os
from pathlib import Path

from sitectl.exceptions import ValidationError
from sitectl.services.system_service import SystemService


class PM2Service:
    def __init__(self, system_service: SystemService) -> None:
        self.system_service = system_service

    def _load_package_json(self, root: Path) -> dict[str, object]:
        package_json = root / "package.json"
        try:
            return json.loads(package_json.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValidationError(f"package.json not found in {root}") from exc
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Invalid package.json in {root}: {exc}") from exc

    def package_manager(self, root: Path) -> str:
        package_data = self._load_package_json(root)
        configured = package_data.get("packageManager")
        if isinstance(configured, str) and configured:
            manager = configured.split("@", 1)[0]
            if manager in {"npm", "pnpm", "yarn"}:
                if self.system_service.command_exists(manager):
                    return manager
                raise ValidationError(f"{manager} is required by packageManager in {root / 'package.json'} but is not installed")

        for manager, lockfile in (
            ("pnpm", "pnpm-lock.yaml"),
            ("yarn", "yarn.lock"),
            ("npm", "package-lock.json"),
            ("npm", "npm-shrinkwrap.json"),
        ):
            if (root / lockfile).exists():
                if manager == "npm" or self.system_service.command_exists(manager):
                    return manager
                raise ValidationError(f"{manager} lockfile detected in {root} but {manager} is not installed")

        if self.system_service.command_exists("npm"):
            return "npm"
        raise ValidationError(f"No supported package manager found for {root}")

    def install_dependencies(self, root: Path) -> None:
        package_manager = self.package_manager(root)
        self.system_service.run([package_manager, "install"], cwd=root)

    def build_if_present(self, root: Path) -> None:
        package_data = self._load_package_json(root)
        scripts = package_data.get("scripts")
        if isinstance(scripts, dict) and "build" in scripts:
            package_manager = self.package_manager(root)
            self.system_service.run([package_manager, "run", "build"], cwd=root)

    def pm2_process_exists(self, pm2_name: str) -> bool:
        completed = self.system_service.run(["pm2", "jlist"], check=False)
        if completed.returncode != 0:
            return False
        try:
            processes = json.loads(completed.stdout or "[]")
        except json.JSONDecodeError:
            return False
        return any(item.get("name") == pm2_name for item in processes if isinstance(item, dict))

    def process_status(self, pm2_name: str) -> str | None:
        completed = self.system_service.run(["pm2", "jlist"])
        try:
            processes = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Could not read PM2 process status for {pm2_name}: {exc}") from exc
        if not isinstance(processes, list):
            raise ValidationError(f"Unexpected PM2 process list when checking {pm2_name}")
        for process in processes:
            if isinstance(process, dict) and process.get("name") == pm2_name:
                environment = process.get("pm2_env")
                return str(environment.get("status", "unknown")) if isinstance(environment, dict) else "unknown"
        return None

    def start_or_restart(self, pm2_name: str, root: Path, port: int) -> None:
        env = os.environ.copy()
        env["PORT"] = str(port)
        if self.pm2_process_exists(pm2_name):
            self.system_service.run(["pm2", "restart", pm2_name, "--update-env"], cwd=root, env=env)
            return
        package_manager = self.package_manager(root)
        self.system_service.run(
            ["pm2", "start", package_manager, "--name", pm2_name, "--", "run", "start"],
            cwd=root,
            env=env,
        )

    def delete_process(self, pm2_name: str) -> None:
        self.system_service.run(["pm2", "delete", pm2_name])

    def stop_process(self, pm2_name: str) -> None:
        self.system_service.run(["pm2", "stop", pm2_name])
