"""Sistema de Atualização do ReimsOS via GitHub Releases e Git.

Responsável por consultar atualizações públicas no GitHub, comparar versões,
baixar pacotes .deb de releases e aplicar atualizações no sistema operacional.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_REPO = "joaosantiag0/reims-desktop"
DEFAULT_VERSION = "0.1.0"


@dataclass
class ReleaseAsset:
    name: str
    size: int
    download_url: str
    content_type: str = "application/vnd.debian.binary-package"
    updated_at: str = ""


@dataclass
class ReleaseInfo:
    tag_name: str
    version: str
    name: str
    body: str
    published_at: str
    html_url: str
    assets: List[ReleaseAsset] = field(default_factory=list)

    @property
    def deb_assets(self) -> List[ReleaseAsset]:
        """Retorna apenas os assets de pacotes Debian (.deb)."""
        return [a for a in self.assets if a.name.endswith(".deb")]


REIMS_PACKAGES = ("reims-core", "reims-gui", "reims-web", "reims-vgpu")


@dataclass
class ComponentUpdate:
    """Uma versão instalada comparada com a disponível para um pacote."""

    package: str
    installed: Optional[str]
    available: Optional[str]
    needs_update: bool
    source: str = "apt"


def parse_datetime(value: str) -> Optional[float]:
    """Parse an ISO date from GitHub ("2026-12-15T04:00:00Z") to a timestamp."""
    if not value:
        return None
    try:
        from datetime import datetime

        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def compare_debian_versions(remote: str, local: str) -> int:
    """Compare two Debian-ish versions: -1, 0 or 1 (remote vs local).

    The packages use ``0.1.0+build.<timestamp>+<commit>`` and releases use
    ``v0.1.3``. ``parse_version`` reads every digit, so it compared the build
    timestamp against the release patch number and a 2026 build looked newer
    than ``0.1.3``. Here the base version decides first; build metadata only
    breaks ties when the base is the same, which is what apt does.
    """

    def split(value: str) -> tuple[Tuple[int, ...], Tuple[int, ...], bool]:
        clean = str(value).strip().lstrip("vV")
        clean = clean.split(":", 1)[-1]
        base, _, build = clean.partition("+")
        base_nums = tuple(int(n) for n in re.findall(r"\d+", base))
        build_nums = tuple(int(n) for n in re.findall(r"\d+", build))
        return base_nums, build_nums, bool(build)

    def padded(a: Tuple[int, ...], b: Tuple[int, ...]) -> Tuple[Tuple[int, ...], Tuple[int, ...]]:
        width = max(len(a), len(b))
        return a + (0,) * (width - len(a)), b + (0,) * (width - len(b))

    r_base, r_build, r_has_build = split(remote)
    l_base, l_build, l_has_build = split(local)
    r_base, l_base = padded(r_base, l_base)
    if r_base != l_base:
        return 1 if r_base > l_base else -1
    if r_has_build != l_has_build:
        return 1 if r_has_build else -1
    if not r_has_build:
        return 0
    r_build, l_build = padded(r_build, l_build)
    if r_build == l_build:
        return 0
    return 1 if r_build > l_build else -1


class SystemUpdater:
    """Gerenciador de atualizações do ReimsOS."""

    def __init__(
        self,
        repo: Optional[str] = None,
        current_version: Optional[str] = None,
    ) -> None:
        self.repo = repo or os.environ.get("REIMS_GITHUB_REPO", DEFAULT_REPO)
        self.current_version = current_version or self._detect_current_version()
        self.last_check_error: Optional[str] = None

    @staticmethod
    def _detect_current_version() -> str:
        """Detect the installed Reims Desktop GUI version from disk, dpkg, or package."""
        # 1. Explicit override file when present
        version_file = Path("/etc/reims-version")
        if version_file.exists():
            try:
                v = version_file.read_text(encoding="utf-8").strip()
                if v:
                    return v
            except Exception as e:
                logger.debug("Failed to read /etc/reims-version: %s", e)

        # 2. Query dpkg for reims-gui first (so a newer reims-core cannot mask
        #    an outdated GUI), falling back to reims-core if reims-gui is absent.
        for pkg in ("reims-gui", "reims-core"):
            try:
                res = subprocess.run(
                    ["dpkg-query", "-W", "-f=${Version}", pkg],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip()
            except Exception:
                continue

        # 3. Fallback to the Python package __version__ (stamped by build_gui_deb.sh)
        try:
            import reims_gui
            return getattr(reims_gui, "__version__", DEFAULT_VERSION)
        except Exception:
            return DEFAULT_VERSION

    def refresh_current_version(self) -> str:
        """Re-detect the installed version after an upgrade."""
        self.current_version = self._detect_current_version()
        return self.current_version

    @staticmethod
    def _privilege_prefix() -> Optional[List[str]]:
        """Return the command prefix to run a shell command as root.

        Uses polkit (``pkexec``) when running unprivileged from the desktop so
        the user gets a password prompt instead of failing inside ``sudo`` with
        no TTY; falls back to non-interactive ``sudo -n``.
        """
        if os.geteuid() == 0:
            return []
        pkexec = shutil.which("pkexec")
        if pkexec:
            return [pkexec, "sh", "-c"]
        sudo = shutil.which("sudo")
        if sudo:
            return [sudo, "-n", "sh", "-c"]
        return None

    def _run_privileged(self, cmd: List[str] | str, *, description: str) -> Tuple[bool, str]:
        """Run a command with root privileges and return ``(ok, detail)``."""
        prefix = self._privilege_prefix()
        if prefix is None:
            logger.error("No privilege elevation tool available for %s", description)
            return False, "No privilege elevation tool available (pkexec/sudo)."

        if not prefix:
            exec_cmd: List[str] = ["sh", "-c", cmd] if isinstance(cmd, str) else cmd
        else:
            shell_cmd = cmd if isinstance(cmd, str) else shlex.join(cmd)
            exec_cmd = prefix + [shell_cmd]

        logger.info("Executing privileged %s: %s", description, exec_cmd)
        try:
            res = subprocess.run(
                exec_cmd,
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as e:
            logger.error("Exception during %s: %s", description, e)
            return False, str(e)

        if res.returncode == 0:
            return True, ""

        # pkexec: 126 = authentication dismissed/denied, 127 = not authorized.
        if prefix and os.path.basename(prefix[0]) == "pkexec" and res.returncode in (126, 127):
            return False, f"Authentication cancelled or denied (exit {res.returncode})."

        err_msg = (res.stderr or res.stdout or "").strip()
        return False, err_msg or f"Command exited with status {res.returncode}."

    @staticmethod
    def parse_version(v_str: str) -> Tuple[int, ...]:
        """Converte uma string de versão (ex: 'v0.2.1', '1.0.0') em tupla numérica para comparação."""
        clean = v_str.strip().lstrip("vV")
        # Extrai partes numéricas
        nums = re.findall(r"\d+", clean)
        if not nums:
            return (0, 0, 0)
        return tuple(int(n) for n in nums)

    def is_newer(self, remote_ver: str, local_ver: Optional[str] = None) -> bool:
        """Verifica se a versão remota é estritamente maior que a versão local."""
        local = local_ver or self.current_version
        return compare_debian_versions(remote_ver, local) > 0

    def installed_packages(self, packages: Tuple[str, ...] = REIMS_PACKAGES) -> Dict[str, str]:
        """Return {package: installed version} from dpkg; {} where dpkg is absent."""
        try:
            res = subprocess.run(
                ["dpkg-query", "-W", "-f=${Package} ${Version}\n", *packages],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except Exception as e:
            logger.debug("dpkg-query unavailable: %s", e)
            return {}
        result: Dict[str, str] = {}
        for line in (res.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                result[parts[0]] = parts[1]
        return result

    def apt_candidates(self, packages: Tuple[str, ...] = REIMS_PACKAGES) -> Dict[str, str]:
        """Return {package: candidate version} from the local apt lists."""
        try:
            res = subprocess.run(
                ["apt-cache", "policy", *packages],
                capture_output=True,
                text=True,
                timeout=8,
            )
        except Exception as e:
            logger.debug("apt-cache unavailable: %s", e)
            return {}
        candidates: Dict[str, str] = {}
        current = ""
        for raw in (res.stdout or "").splitlines():
            if not raw.strip():
                continue
            if not raw.startswith((" ", "\t")):
                name = raw.strip().rstrip(":")
                if name in packages:
                    current = name
                continue
            m = re.match(r"\s*Candidate:\s*(\S+)", raw)
            if m and current:
                candidates[current] = m.group(1)
        return {p: v for p, v in candidates.items() if v and v != "(none)"}

    @staticmethod
    def _release_component_versions(release: Optional[ReleaseInfo]) -> Dict[str, str]:
        """Read package versions from the release asset filenames.

        ``reims-gui_0.1.3_all.deb`` names its version; the upstream vgpu asset
        is normalized to ``reims-vgpu-amd64.deb`` and has no version in the
        name, so it is handled by timestamp in ``check_component_updates``.
        """
        versions: Dict[str, str] = {}
        if not release:
            return versions
        for asset in release.assets:
            m = re.match(r"^(reims-(?:core|gui|web|vgpu))_(.+?)_(?:all|amd64|arm64)\.deb$", asset.name)
            if m:
                versions[m.group(1)] = m.group(2)
        return versions

    @staticmethod
    def _package_installed_at(package: str) -> Optional[float]:
        """When dpkg unpacked the package; used only for the versionless vgpu asset."""
        try:
            return Path(f"/var/lib/dpkg/info/{package}.list").stat().st_mtime
        except OSError:
            return None

    def check_component_updates(
        self,
        release: Optional[ReleaseInfo] = None,
    ) -> List[ComponentUpdate]:
        """Compare installed reims-core/gui/web/vgpu with what is available.

        Two sources: the apt lists (the same channel the machine tracks, so a
        build published after the installed one is seen) and the GitHub release
        assets. ``reims-vgpu`` is not in the apt repository (GitHub Pages'
        100 MB limit); its normalized asset has no version in the name, so a
        newer upload than the installed package's unpack time is an update.
        """
        installed = self.installed_packages()
        candidates = self.apt_candidates()
        release_versions = self._release_component_versions(release)

        updates: List[ComponentUpdate] = []
        for package in REIMS_PACKAGES:
            current = installed.get(package)
            available_candidates = [
                v for v in (candidates.get(package), release_versions.get(package)) if v
            ]
            available = None
            for candidate in available_candidates:
                if available is None or compare_debian_versions(candidate, available) > 0:
                    available = candidate
            source = "apt"
            if available is None and release and package == "reims-vgpu":
                vgpu_assets = [a for a in release.assets if a.name == "reims-vgpu-amd64.deb"]
                released_at = max((parse_datetime(a.updated_at) or 0 for a in vgpu_assets), default=0)
                installed_at = self._package_installed_at(package)
                if released_at and installed_at and released_at > installed_at + 60:
                    available = release.tag_name
                    source = "release"
            needs = bool(current and available and compare_debian_versions(available, current) > 0)
            updates.append(
                ComponentUpdate(
                    package=package,
                    installed=current,
                    available=available,
                    needs_update=needs,
                    source=source if available else "apt",
                )
            )
        return updates

    def check_for_updates(self) -> Optional[ReleaseInfo]:
        """Consulta a API do GitHub Releases para verificar se há versão mais recente."""
        # Modo Mock para testes unitários ou ambientes sem rede
        if os.environ.get("REIMS_MOCK_UPDATER") == "1":
            mock_tag = os.environ.get("REIMS_MOCK_TAG", "v0.2.0")
            if self.is_newer(mock_tag, self.current_version):
                return ReleaseInfo(
                    tag_name=mock_tag,
                    version=mock_tag.lstrip("vV"),
                    name=f"ReimsOS {mock_tag} Release",
                    body="## Novidades do ReimsOS\n- Atualização de performance\n- Correções de compatibilidade",
                    published_at="2026-11-23T20:00:00Z",
                    html_url=f"https://github.com/{self.repo}/releases/tag/{mock_tag}",
                    assets=[
                        ReleaseAsset(
                            name=f"reims-core_{mock_tag.lstrip('vV')}_all.deb",
                            size=102400,
                            download_url=f"https://github.com/{self.repo}/releases/download/{mock_tag}/reims-core.deb",
                        ),
                        ReleaseAsset(
                            name=f"reims-gui_{mock_tag.lstrip('vV')}_all.deb",
                            size=204800,
                            download_url=f"https://github.com/{self.repo}/releases/download/{mock_tag}/reims-gui.deb",
                        ),
                    ],
                )
            return None

        url = f"https://api.github.com/repos/{self.repo}/releases/latest"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"ReimsOS-Updater/{self.current_version}",
                "Accept": "application/vnd.github.v3+json",
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            tag_name = data.get("tag_name", "")
            remote_version = tag_name.lstrip("vV")

            if not self.is_newer(remote_version, self.current_version):
                logger.info(
                    "ReimsOS está atualizado (%s >= %s)",
                    self.current_version,
                    remote_version,
                )
                return None

            assets: List[ReleaseAsset] = []
            for asset in data.get("assets", []):
                assets.append(
                    ReleaseAsset(
                        name=asset.get("name", ""),
                        size=asset.get("size", 0),
                        download_url=asset.get("browser_download_url", ""),
                        content_type=asset.get("content_type", ""),
                        updated_at=asset.get("updated_at", ""),
                    )
                )

            return ReleaseInfo(
                tag_name=tag_name,
                version=remote_version,
                name=data.get("name", tag_name),
                body=data.get("body", ""),
                published_at=data.get("published_at", ""),
                html_url=data.get("html_url", ""),
                assets=assets,
            )

        except urllib.error.HTTPError as e:
            if e.code == 404:
                logger.warning("Nenhuma release encontrada no repositório %s", self.repo)
                self.last_check_error = f"Nenhuma release encontrada (HTTP 404) no repositório {self.repo}"
            else:
                logger.error("Erro HTTP ao consultar GitHub Releases: %s", e)
                self.last_check_error = f"Erro HTTP {e.code}: {e.reason}"
            return None
        except Exception as e:
            logger.error("Falha ao verificar atualizações do ReimsOS: %s", e)
            self.last_check_error = str(e)
            return None

    def download_assets(
        self,
        release: ReleaseInfo,
        target_dir: Path | str,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[Path]:
        """Baixa os pacotes .deb da release para a pasta especificada."""
        dest = Path(target_dir)
        dest.mkdir(parents=True, exist_ok=True)
        downloaded: List[Path] = []

        deb_assets = release.deb_assets
        if not deb_assets:
            logger.warning("Nenhum pacote .deb encontrado nos assets da release %s", release.tag_name)
            return []

        # Modo Mock
        if os.environ.get("REIMS_MOCK_UPDATER") == "1":
            for asset in deb_assets:
                pkg_path = dest / asset.name
                pkg_path.write_bytes(b"MOCK_DEBIAN_PACKAGE")
                downloaded.append(pkg_path)
                if progress_callback:
                    progress_callback(asset.size, asset.size, asset.name)
            return downloaded

        for asset in deb_assets:
            pkg_path = dest / asset.name
            req = urllib.request.Request(
                asset.download_url,
                headers={"User-Agent": f"ReimsOS-Updater/{self.current_version}"},
            )

            logger.info("Baixando %s de %s...", asset.name, asset.download_url)
            with urllib.request.urlopen(req, timeout=30) as resp, open(pkg_path, "wb") as f:
                total_size = asset.size or int(resp.headers.get("Content-Length", 0))
                downloaded_size = 0
                block_size = 65536

                while True:
                    chunk = resp.read(block_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded_size += len(chunk)
                    if progress_callback:
                        progress_callback(downloaded_size, total_size, asset.name)

            downloaded.append(pkg_path)

        return downloaded

    def install_debs(
        self,
        deb_files: List[Path],
        dry_run: bool = False,
    ) -> Tuple[bool, str]:
        """Aplica os pacotes .deb no sistema usando apt/dpkg."""
        if not deb_files:
            return False, "Nenhum pacote fornecido para instalação"

        if dry_run or os.environ.get("REIMS_MOCK_UPDATER") == "1":
            file_names = ", ".join(p.name for p in deb_files)
            logger.info("[MODO SIMULAÇÃO] Instalando pacotes: %s", file_names)
            return True, f"Simulação de instalação bem-sucedida ({file_names})"

        file_paths = [str(p.resolve()) for p in deb_files]
        # `-o DPkg::Lock::Timeout`: unattended-upgrades often runs right after
        # login and apt/dpkg otherwise fails immediately with a lock error.
        cmd = [
            "apt-get", "install", "--reinstall", "-y",
            "-o", "DPkg::Lock::Timeout=600",
        ] + file_paths

        ok, err_msg = self._run_privileged(cmd, description="package installation")
        if ok:
            logger.info("Update installed successfully")
            self.refresh_current_version()
            return True, "Pacotes instalados com sucesso!"
        logger.error("Failed to install packages: %s", err_msg)
        return False, f"Falha na instalação: {err_msg}"

    def upgrade_packages(
        self,
        packages: List[str],
        dry_run: bool = False,
    ) -> Tuple[bool, str]:
        """Refresh APT lists and upgrade the requested Reims packages in one prompt."""
        valid = [pkg for pkg in packages if pkg in REIMS_PACKAGES]
        if not valid:
            return False, "No valid Reims packages specified for upgrade."

        if dry_run or os.environ.get("REIMS_MOCK_UPDATER") == "1":
            names = ", ".join(valid)
            logger.info("[MOCK] Upgrading packages via APT: %s", names)
            return True, f"Simulated APT upgrade completed ({names})"

        shell_cmd = " && ".join(
            [
                shlex.join(["apt-get", "update", "-o", "DPkg::Lock::Timeout=600"]),
                shlex.join(["apt-get", "install", "-y", "-o", "DPkg::Lock::Timeout=600", *valid]),
            ]
        )
        ok, err_msg = self._run_privileged(shell_cmd, description="APT package upgrade")
        if ok:
            logger.info("APT packages upgraded successfully: %s", ", ".join(valid))
            self.refresh_current_version()
            return True, f"Packages upgraded successfully: {', '.join(valid)}"
        logger.error("Failed to upgrade APT packages: %s", err_msg)
        return False, err_msg

    def update_system(
        self,
        dry_run: bool = False,
    ) -> Tuple[bool, str]:
        """Atualiza a base do sistema operacional (Ubuntu packages, kernel, drivers) via APT."""
        if dry_run or os.environ.get("REIMS_MOCK_UPDATER") == "1":
            logger.info("[MODO SIMULAÇÃO] Atualizando pacotes do sistema operacional via apt-get...")
            return True, "Simulação de atualização do sistema operacional concluída com sucesso!"

        shell_cmd = " && ".join(
            [
                shlex.join(["apt-get", "update", "-o", "DPkg::Lock::Timeout=600"]),
                shlex.join(["apt-get", "dist-upgrade", "-y", "-o", "DPkg::Lock::Timeout=600"]),
            ]
        )
        ok, err_msg = self._run_privileged(shell_cmd, description="OS dist-upgrade")
        if ok:
            logger.info("Sistema operacional atualizado com sucesso!")
            return True, "Sistema operacional e drivers atualizados com sucesso!"
        logger.error("Falha na atualização do sistema: %s", err_msg)
        return False, f"Falha na atualização do sistema: {err_msg}"

    def update_from_git(
        self,
        repo_url: Optional[str] = None,
        branch: str = "main",
        commit: Optional[str] = None,
        dry_run: bool = False,
    ) -> Tuple[bool, str]:
        """Atualiza componentes do sistema clonando/puxando a branch ou commit especificado do GitHub."""
        git_url = repo_url or f"https://github.com/{self.repo}.git"
        target_ref = commit if commit else branch

        if dry_run or os.environ.get("REIMS_MOCK_UPDATER") == "1":
            logger.info("[MODO SIMULAÇÃO] Atualização git de %s (ref: %s)", git_url, target_ref)
            return True, f"Simulação de atualização via git concluída ({git_url} @ {target_ref})"

        work_dir = Path("/tmp/reims-git-update")
        try:
            if work_dir.exists() and not (work_dir / ".git").exists():
                shutil.rmtree(work_dir)

            if not (work_dir / ".git").exists():
                logger.info("Clonando repositório %s para %s...", git_url, work_dir)
                subprocess.run(
                    ["git", "clone", git_url, str(work_dir)],
                    check=True,
                    capture_output=True,
                    text=True,
                )
            else:
                logger.info("Puxando atualizações do git em %s...", work_dir)
                subprocess.run(
                    ["git", "-C", str(work_dir), "fetch", "--all", "--tags", "--prune"],
                    check=True,
                    capture_output=True,
                    text=True,
                )

            # Alterna para branch ou commit desejado
            logger.info("Alternando para o target git: %s...", target_ref)
            subprocess.run(
                ["git", "-C", str(work_dir), "checkout", target_ref],
                check=True,
                capture_output=True,
                text=True,
            )

            # Se for uma branch (não um commit fixo), garante sincronização com a ponta do origin
            if not commit:
                try:
                    subprocess.run(
                        ["git", "-C", str(work_dir), "pull", "--ff-only", "origin", branch],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                except subprocess.CalledProcessError:
                    subprocess.run(
                        ["git", "-C", str(work_dir), "reset", "--hard", f"origin/{branch}"],
                        check=True,
                        capture_output=True,
                        text=True,
                    )

            # Obtém hash do commit atual
            rev_res = subprocess.run(
                ["git", "-C", str(work_dir), "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
            )
            head_commit = rev_res.stdout.strip() if rev_res.returncode == 0 else target_ref

            # Build and install local packages if the build script is present.
            # Resolve REIMS_VERSION from the repository tags so git-built .debs
            # never fall back to 0.1.0 and trigger a downgrade error in apt.
            build_script = work_dir / "packaging" / "scripts" / "build_all.sh"
            if build_script.exists():
                logger.info("Rebuilding packages from cloned commit %s...", head_commit)
                build_env = os.environ.copy()
                resolver = work_dir / "scripts" / "resolve_version.py"
                if resolver.exists():
                    ver_res = subprocess.run(
                        ["python3", str(resolver), "--channel", "build", "--repo-root", str(work_dir)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if ver_res.returncode == 0 and ver_res.stdout.strip():
                        build_env["REIMS_VERSION"] = ver_res.stdout.strip()
                        logger.info("Using resolved REIMS_VERSION=%s", build_env["REIMS_VERSION"])
                os.chmod(build_script, 0o755)
                subprocess.run(
                    [str(build_script)],
                    check=True,
                    cwd=str(work_dir),
                    env=build_env,
                    capture_output=True,
                    text=True,
                )
                debs = list((work_dir / "dist").glob("*.deb"))
                if debs:
                    return self.install_debs(debs, dry_run=dry_run)

            return True, f"Repositório git sincronizado com sucesso no commit {head_commit} ({target_ref})!"

        except subprocess.CalledProcessError as e:
            err_msg = (e.stderr or e.stdout or str(e)).strip()
            logger.error("Erro durante atualização via git: %s", err_msg)
            return False, f"Falha no git: {err_msg}"
        except Exception as e:
            logger.error("Erro durante atualização via git: %s", e)
            return False, str(e)
