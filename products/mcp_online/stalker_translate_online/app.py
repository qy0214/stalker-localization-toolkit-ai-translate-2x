# -*- coding: utf-8 -*-
"""产品装配：配置、Provider、共享术语、服务与任务管理器。"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from stalker_translate_core import AssetBundle, GlossaryIndex, __version__ as core_version
from stalker_translate_core.telemetry import configure_telemetry

from .config import Config, load_config
from .jobs import JobManager
from .provider import OpenAICompatibleProvider, ProviderSettings
from .resources import asset_root
from .service import TranslationService


def create_app(config_path: str | Path | None = None):
    cfg = load_config(config_path)
    configure_telemetry(enabled=bool(cfg.telemetry_enabled))
    assets = asset_root()
    provider = OpenAICompatibleProvider(ProviderSettings(
        base_url=cfg.base_url, model=cfg.model, api_key=cfg.api_key,
        timeout_sec=cfg.timeout_sec, max_retries=cfg.max_retries,
    ))
    glossary = GlossaryIndex.from_json(assets / "stalker_termbase.json")
    service = TranslationService(cfg, provider, glossary,
                                 AssetBundle.load(assets).fingerprint())
    jobs = JobManager(cfg, service)
    return cfg, provider, service, jobs


def check_env(cfg: Config, provider: OpenAICompatibleProvider,
              asset_root: Path, deep: bool = False,
              service: TranslationService | None = None) -> dict:
    endpoint = provider.health()
    bundle = AssetBundle.load(asset_root)
    result = {
        "ready": bool(cfg.model and endpoint.get("ok")),
        "server": {"name": "stalker-translate-online", "version": "0.3.2"},
        "core": core_version,
        "provider": provider.name,
        "pipeline_mode": "shared_core_full_chain",
        "model": provider.model,
        "endpoint": endpoint,
        "config": cfg.public_dict(),
        "asset_sha256": dict(bundle.hashes),
        "pipeline": service.pipeline if service else "",
    }
    if deep and endpoint.get("ok") and service:
        try:
            probe = service.translate("Hello, stalker.", "eng", "chs",
                                      use_cache=False)
            result["probe_translation"] = probe.text
            result["probe_ok"] = not probe.retained_source
        except Exception as exc:
            result["probe_ok"] = False
            result["probe_error"] = "%s: %s" % (type(exc).__name__, exc)
    return result


# PEP 517 backend hooks. setuptools 对 package-dir 的仓外源文件可直接构建
# wheel，却会把它们原样写成 sdist 中的 ../../ 成员。sdist 先在临时目录
# 物化本地 core/assets/licenses，再交给标准 setuptools，保证归档可安全解包
# 且能从 sdist 独立重建 wheel。运行时不会导入 setuptools。
def _setuptools_backend():
    from setuptools import build_meta
    return build_meta


def get_requires_for_build_wheel(config_settings=None):
    return _setuptools_backend().get_requires_for_build_wheel(config_settings)


def get_requires_for_build_sdist(config_settings=None):
    return _setuptools_backend().get_requires_for_build_sdist(config_settings)


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    return _setuptools_backend().prepare_metadata_for_build_wheel(
        metadata_directory, config_settings)


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    return _setuptools_backend().build_wheel(
        wheel_directory, config_settings, metadata_directory)


def build_sdist(sdist_directory, config_settings=None):
    product = Path(__file__).resolve().parents[1]
    repository = product.parents[1]
    output = Path(sdist_directory).resolve()
    output.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(
        "build", "dist", "*.egg-info", "__pycache__", "*.pyc", "*.pyo")
    with tempfile.TemporaryDirectory(prefix="stalker_online_sdist_") as tmp:
        staged = Path(tmp) / "stalker-translate-online"
        shutil.copytree(product, staged, ignore=ignore)
        shutil.rmtree(staged / "stalker_translate_core")
        shutil.copytree(repository / "core/stalker_translate_core",
                        staged / "stalker_translate_core", ignore=ignore)
        shutil.copytree(repository / "assets", staged / "assets", ignore=ignore)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(repository / name, staged / name)

        pyproject = staged / "pyproject.toml"
        config = pyproject.read_text(encoding="utf-8")
        config = config.replace(
            'build-backend = "stalker_translate_online.app"',
            'build-backend = "setuptools.build_meta"')
        config = config.replace('backend-path = ["."]\n', "")
        config = config.replace("../../core/stalker_translate_core",
                                "stalker_translate_core")
        config = config.replace("../../assets", "assets")
        config = config.replace("../../LICENSE", "LICENSE")
        config = config.replace("../../THIRD_PARTY_NOTICES.md",
                                "THIRD_PARTY_NOTICES.md")
        pyproject.write_text(config, encoding="utf-8", newline="\n")
        code = (
            "import sys; from setuptools.build_meta import build_sdist; "
            "build_sdist(sys.argv[1])")
        subprocess.run([sys.executable, "-c", code, str(output)],
                       cwd=str(staged), check=True)
    archives = list(output.glob("*.tar.gz"))
    if not archives:
        raise RuntimeError("setuptools 未生成 sdist")
    return max(archives, key=lambda path: path.stat().st_mtime).name
