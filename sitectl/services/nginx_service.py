from __future__ import annotations

import json
import shutil
from stat import S_IMODE
from datetime import datetime, timezone
from pathlib import Path

from sitectl.config import SiteCtlConfig
from sitectl.exceptions import CommandExecutionError, NginxConfigError, SiteAlreadyExistsError, SiteNotFoundError
from sitectl.models import BackupEntry, NginxSiteSnapshot, SiteRecord, SiteType, SslMode
from sitectl.services.system_service import SystemService
from sitectl.utils import backup_suffix, read_text, render_template


class NginxService:
    def __init__(self, config: SiteCtlConfig, system_service: SystemService) -> None:
        self.config = config
        self.system_service = system_service

    def config_path(self, domain: str) -> Path:
        return self.config.nginx_available_dir / domain

    def enabled_path(self, domain: str) -> Path:
        return self.config.nginx_enabled_dir / domain

    def template_path(self, site_type: SiteType) -> Path:
        mapping = {
            SiteType.NODE: "nginx_node.conf.j2",
            SiteType.PROXY: "nginx_proxy.conf.j2",
            SiteType.STATIC: "nginx_static.conf.j2",
            SiteType.SYSTEMD: "nginx_proxy.conf.j2",
        }
        return self.config.templates_dir / mapping[site_type]

    def ssl_template_path(self, site_type: SiteType) -> Path:
        mapping = {
            SiteType.NODE: "nginx_node_ssl.conf.j2",
            SiteType.PROXY: "nginx_proxy_ssl.conf.j2",
            SiteType.STATIC: "nginx_static_ssl.conf.j2",
            SiteType.SYSTEMD: "nginx_proxy_ssl.conf.j2",
        }
        return self.config.templates_dir / mapping[site_type]

    def render_config(self, record: SiteRecord) -> str:
        template_path = self.ssl_template_path(record.type) if record.ssl_mode is SslMode.MANUAL else self.template_path(record.type)
        template = read_text(template_path)
        upstream_host = record.upstream_host or "127.0.0.1"
        upstream_address = f"[{upstream_host}]" if ":" in upstream_host and not upstream_host.startswith("[") else upstream_host
        context = {
            "domain": record.domain,
            "server_names": " ".join([record.domain, *(record.aliases or [])]),
            "listen_http_directives": self._listen_directives(80, ipv6=record.listen_ipv6),
            "listen_https_directives": self._listen_directives(443, ssl=True, ipv6=record.listen_ipv6),
            "port": record.port or "",
            "root": record.root or "",
            "upstream_url": f"http://{upstream_address}:{record.port}" if record.port else "",
            "ssl_cert_path": record.ssl_cert_path or "",
            "ssl_key_path": record.ssl_key_path or "",
            "access_log": self.config.log_dir / f"{record.domain}.access.log",
            "error_log": self.config.log_dir / f"{record.domain}.error.log",
        }
        return render_template(template, context)

    def _listen_directives(self, port: int, *, ssl: bool = False, ipv6: bool = False) -> str:
        directives = [f"    listen {port}{' ssl' if ssl else ''};"]
        if ipv6:
            directives.append(f"    listen [::]:{port}{' ssl' if ssl else ''};")
        return "\n".join(directives)

    def write_config(
        self,
        record: SiteRecord,
        force: bool = False,
        backup_metadata: dict[str, object] | None = None,
    ) -> Path:
        return self.write_config_text(
            record.domain,
            self.render_config(record),
            force=force,
            backup_metadata=backup_metadata,
        )

    def create_backup(self, domain: str, metadata: dict[str, object] | None = None) -> Path:
        target = self.config_path(domain)
        if not target.exists():
            raise SiteNotFoundError(f"Nginx config does not exist for {domain}")
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        backup_path = target.with_name(f"{target.name}{backup_suffix(timestamp)}")
        shutil.copy2(target, backup_path)
        if metadata is not None:
            backup_path.with_name(f"{backup_path.name}.meta.json").write_text(
                json.dumps(metadata, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        return backup_path

    def write_config_text(
        self,
        domain: str,
        content: str,
        force: bool = False,
        backup_metadata: dict[str, object] | None = None,
    ) -> Path:
        self.config.nginx_available_dir.mkdir(parents=True, exist_ok=True)
        self.config.nginx_enabled_dir.mkdir(parents=True, exist_ok=True)
        self.config.log_dir.mkdir(parents=True, exist_ok=True)

        target = self.config_path(domain)
        if target.exists():
            if not force:
                raise SiteAlreadyExistsError(f"Nginx config already exists for {domain}")
            self.create_backup(domain, metadata=backup_metadata)

        target.write_text(content, encoding="utf-8")
        return target

    def enable_site(self, domain: str) -> Path:
        self.config.nginx_enabled_dir.mkdir(parents=True, exist_ok=True)
        enabled_path = self.enabled_path(domain)
        config_path = self.config_path(domain)
        if enabled_path.is_symlink() or enabled_path.exists():
            enabled_path.unlink()
        enabled_path.symlink_to(config_path)
        return enabled_path

    def disable_site(self, domain: str) -> None:
        enabled_path = self.enabled_path(domain)
        if enabled_path.is_symlink() or enabled_path.exists():
            enabled_path.unlink()

    def remove_config(self, domain: str) -> None:
        config_path = self.config_path(domain)
        config_path.unlink(missing_ok=True)

    def snapshot_site(self, domain: str) -> NginxSiteSnapshot:
        config_path = self.config_path(domain)
        enabled_path = self.enabled_path(domain)
        enabled_exists = enabled_path.exists() or enabled_path.is_symlink()
        enabled_target: str | None = None
        if enabled_path.is_symlink():
            enabled_target = str(enabled_path.readlink())
        config_target = str(config_path.readlink()) if config_path.is_symlink() else None
        config_exists = config_path.exists()
        enabled_regular_file = enabled_exists and enabled_target is None
        return NginxSiteSnapshot(
            domain=domain,
            config_exists=config_exists,
            config_content=config_path.read_bytes().decode("utf-8") if config_exists else None,
            enabled_exists=enabled_exists,
            enabled_target=enabled_target,
            config_target=config_target,
            config_mode=S_IMODE(config_path.stat().st_mode) if config_exists and config_target is None else None,
            enabled_content=enabled_path.read_bytes() if enabled_regular_file else None,
            enabled_mode=S_IMODE(enabled_path.stat().st_mode) if enabled_regular_file else None,
        )

    def restore_snapshot(self, snapshot: NginxSiteSnapshot) -> None:
        config_path = self.config_path(snapshot.domain)
        enabled_path = self.enabled_path(snapshot.domain)

        try:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            enabled_path.parent.mkdir(parents=True, exist_ok=True)

            if snapshot.config_target is not None:
                if not config_path.is_symlink() or str(config_path.readlink()) != snapshot.config_target:
                    config_path.unlink(missing_ok=True)
                    config_path.symlink_to(snapshot.config_target)
                elif snapshot.config_content is not None:
                    config_path.write_text(snapshot.config_content, encoding="utf-8")
            elif snapshot.config_exists and snapshot.config_content is not None:
                if config_path.is_symlink():
                    config_path.unlink()
                config_path.write_text(snapshot.config_content, encoding="utf-8")
                if snapshot.config_mode is not None:
                    config_path.chmod(snapshot.config_mode)
            else:
                config_path.unlink(missing_ok=True)

            if enabled_path.is_symlink() or enabled_path.exists():
                enabled_path.unlink()

            if snapshot.enabled_exists and snapshot.enabled_target:
                enabled_path.symlink_to(Path(snapshot.enabled_target))
            elif snapshot.enabled_content is not None:
                enabled_path.write_bytes(snapshot.enabled_content)
                if snapshot.enabled_mode is not None:
                    enabled_path.chmod(snapshot.enabled_mode)
        except OSError as exc:
            raise NginxConfigError(f"Failed to restore Nginx snapshot for {snapshot.domain}: {exc}") from exc

    def validate_nginx_config(self) -> None:
        try:
            self.system_service.run(["nginx", "-c", str(self.config.nginx_main_config.absolute()), "-t"])
        except CommandExecutionError as exc:
            raise NginxConfigError(str(exc)) from exc

    def _is_not_running_reload_error(self, exc: CommandExecutionError) -> bool:
        stderr = (exc.stderr or "").lower()
        return (
            "invalid pid number" in stderr
            or ("open() " in stderr and ".pid" in stderr and "no such file or directory" in stderr)
            or ("kill(" in stderr and "no such process" in stderr)
        )

    def reload_nginx(self, *, validate_first: bool = True) -> None:
        if validate_first:
            self.validate_nginx_config()
        try:
            self.system_service.run(["nginx", "-c", str(self.config.nginx_main_config.absolute()), "-s", "reload"])
        except CommandExecutionError as exc:
            if self._is_not_running_reload_error(exc):
                raise NginxConfigError(f"Nginx is not running for {self.config.nginx_main_config} or its PID file is unavailable.\n{exc}") from exc
            raise NginxConfigError(f"Nginx reload failed:\n{exc}") from exc

    def list_available_domains(self) -> list[str]:
        if not self.config.nginx_available_dir.exists():
            return []
        domains: list[str] = []
        for path in self.config.nginx_available_dir.iterdir():
            if not path.is_file():
                continue
            if ".bak." in path.name:
                continue
            domains.append(path.name)
        return sorted(domains)

    def list_backups(self, domain: str) -> list[BackupEntry]:
        if not self.config.nginx_available_dir.exists():
            return []
        entries: list[BackupEntry] = []
        for path in sorted(self.config.nginx_available_dir.glob(f"{domain}.bak.*"), reverse=True):
            if path.name.endswith(".meta.json") or not path.is_file():
                continue
            metadata_path = path.with_name(f"{path.name}.meta.json")
            entries.append(
                BackupEntry(
                    name=path.name,
                    path=str(path),
                    metadata_path=str(metadata_path) if metadata_path.exists() else None,
                    has_metadata=metadata_path.exists(),
                )
            )
        return entries
