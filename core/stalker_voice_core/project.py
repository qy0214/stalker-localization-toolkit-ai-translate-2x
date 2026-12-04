# -*- coding: utf-8 -*-
"""持久化语音项目、阶段、条目和事件。

数据库只保存编排元数据，不保存音频或台词正文。SQLite 使用 WAL 与
``BEGIN IMMEDIATE`` 保证同一项目不会被两个 worker 同时推进；阶段通过可过期的
租约区分活跃执行与进程崩溃。恢复只改状态，不自动启动 ASR/TTS。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .diagnostics import sanitize

SCHEMA_VERSION = 1
PROJECT_STATUSES = {"active", "completed", "failed", "cancelled", "interrupted"}
STAGE_STATUSES = {"pending", "running", "done", "failed", "cancelled", "blocked"}
ITEM_STATUSES = {"pending", "running", "done", "failed", "skipped", "cancelled"}
JOB_STATUSES = {"queued", "running", "done", "error", "cancelled", "interrupted"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    config_snapshot TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    config_version INTEGER NOT NULL DEFAULT 1,
    cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS config_snapshots (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    created_at REAL NOT NULL,
    config_json TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    PRIMARY KEY (project_id, version)
);
CREATE TABLE IF NOT EXISTS stages (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    input_snapshot TEXT,
    output_snapshot TEXT,
    error_code TEXT,
    error_message TEXT,
    lease_owner TEXT,
    lease_until REAL,
    run_id TEXT,
    started_at REAL,
    finished_at REAL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (project_id, name)
);
CREATE TABLE IF NOT EXISTS items (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    source_path TEXT,
    audio_rel TEXT NOT NULL,
    role TEXT,
    stage TEXT NOT NULL DEFAULT 'index',
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    error_code TEXT,
    error_message TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (project_id, item_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    stage TEXT,
    item_id TEXT,
    level TEXT NOT NULL DEFAULT 'info',
    code TEXT NOT NULL,
    message TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_project_time ON events(project_id, id);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    result_json TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_project_time ON jobs(project_id, created_at);
"""


def utc_now():
    return time.time()


def canonical_json(value):
    return json.dumps(sanitize(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def config_hash(config):
    return hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()


def default_database_path():
    """worker 与调用方共享的可写数据目录；不把状态放进 NS7。"""
    explicit = os.environ.get("STALKER_VOICE_PROJECT_DB")
    if explicit:
        return Path(explicit).expanduser().resolve()
    data = os.environ.get("STALKER_VOICE_DATA_DIR")
    if data:
        return Path(data).expanduser().resolve() / "projects.sqlite3"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "StalkerAiTranslate" / "zh_voice" / "projects.sqlite3"
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "stalker-ai-translate" / "zh_voice" / "projects.sqlite3"


class ProjectError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class StageBusy(ProjectError):
    pass


class ProjectStore:
    """线程安全的项目库。一个实例对应一个 SQLite 文件。"""

    def __init__(self, path=None, owner=None, timeout=30.0):
        self.path = str(path or default_database_path())
        self.owner = owner or "%s:%s" % (os.getpid(), uuid.uuid4().hex)
        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
            self.path = str(Path(self.path).expanduser().resolve())
        self.timeout = float(timeout)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            self.path, timeout=self.timeout, isolation_level=None,
            check_same_thread=False, uri=self.path.startswith("file:"))
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=%d" % int(self.timeout * 1000))
        if self.path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        with self.transaction():
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    self._db.execute(statement)

    def close(self):
        with self._lock:
            self._db.close()

    @contextlib.contextmanager
    def transaction(self):
        """显式事务；嵌套调用复用当前事务，任一异常整体回滚。"""
        with self._lock:
            nested = self._db.in_transaction
            self._db.execute("BEGIN IMMEDIATE" if not nested else "SAVEPOINT nested")
            try:
                yield self
            except BaseException:
                if nested:
                    self._db.execute("ROLLBACK TO nested")
                    self._db.execute("RELEASE nested")
                else:
                    self._db.rollback()
                raise
            else:
                if nested:
                    self._db.execute("RELEASE nested")
                else:
                    self._db.commit()

    @staticmethod
    def _one(row):
        return dict(row) if row is not None else None

    @staticmethod
    def _stage_row(row):
        result = ProjectStore._decode(row, ("input_snapshot", "output_snapshot"))
        if result is not None:
            result["input"] = result.pop("input_snapshot", None)
            result["output"] = result.pop("output_snapshot", None)
        return result

    @staticmethod
    def _decode(row, fields):
        if row is None:
            return None
        result = dict(row)
        for field in fields:
            value = result.get(field)
            if value:
                try:
                    result[field[:-5] if field.endswith("_json") else field] = json.loads(value)
                except (ValueError, TypeError):
                    pass
        return result

    def _project(self, project_id):
        row = self._db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ProjectError("PROJECT_NOT_FOUND", "项目不存在：%s" % project_id)
        return row

    def create_project(self, name, config=None, work_root=None, project_id=None):
        name = str(name or "").strip()
        if not name:
            raise ProjectError("INVALID_CONFIG", "项目名称不能为空")
        cfg = dict(config or {})
        if work_root:
            cfg["work_root"] = str(work_root)
        if not cfg.get("work_root"):
            raise ProjectError("INVALID_CONFIG", "work_root 不能为空")
        work = Path(str(cfg["work_root"])).expanduser().resolve()
        if not work.is_dir():
            raise ProjectError("INVALID_CONFIG", "work_root 不存在或不是目录")
        cfg["work_root"] = str(work)
        if cfg.get("game_root"):
            cfg["game_root"] = str(Path(str(cfg["game_root"])).expanduser().resolve())
        safe = sanitize(cfg)
        snapshot = canonical_json(safe)
        digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
        pid = str(project_id or "vp_%s_%s" % (time.strftime("%Y%m%d"), uuid.uuid4().hex[:12]))
        if len(pid) > 128 or not re.fullmatch(r"[A-Za-z0-9_.-]+", pid) or ".." in pid:
            raise ProjectError("INVALID_CONFIG", "project_id 只能含字母、数字、点、下划线和连字符")
        now = utc_now()
        with self.transaction():
            if self._db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise ProjectError("PROJECT_EXISTS", "项目 ID 已存在：%s" % pid)
            self._db.execute(
                "INSERT INTO projects(id,name,status,created_at,updated_at,"
                "config_snapshot,config_hash) VALUES(?,?,'active',?,?,?,?)",
                (pid, name, now, now, snapshot, digest))
            self._db.execute(
                "INSERT INTO config_snapshots(project_id,version,created_at,"
                "config_json,config_hash) VALUES(?,1,?,?,?)",
                (pid, now, snapshot, digest))
            self.event(pid, code="PROJECT_CREATED", message="项目已创建", data={
                "name": name, "config_hash": digest})
        return self.load_project(pid)

    def load_project(self, project_id):
        with self._lock:
            row = self._project(project_id)
            project = self._decode(row, ("config_snapshot",))
            project["config"] = project.pop("config_snapshot")
            project["stages"] = [self._stage_row(r)
                                 for r in self._db.execute(
                                     "SELECT * FROM stages WHERE project_id=? ORDER BY position,name",
                                     (project_id,))]
            project["item_counts"] = {r["status"]: r["n"] for r in self._db.execute(
                "SELECT status,count(*) n FROM items WHERE project_id=? GROUP BY status",
                (project_id,))}
            project["config_versions"] = [r[0] for r in self._db.execute(
                "SELECT version FROM config_snapshots WHERE project_id=? ORDER BY version DESC",
                (project_id,))]
            return project

    def update_project(self, project_id, name=None, status=None, config=None):
        with self.transaction():
            row = self._project(project_id)
            if name is not None and str(name).strip():
                self._db.execute("UPDATE projects SET name=? WHERE id=?",
                                 (str(name).strip(), project_id))
            if status is not None:
                if status not in PROJECT_STATUSES:
                    raise ProjectError("INVALID_STATUS", "未知项目状态：%s" % status)
                self._db.execute("UPDATE projects SET status=? WHERE id=?", (status, project_id))
            if config is not None:
                merged = json.loads(row["config_snapshot"])
                merged.update(config or {})
                work = Path(str(merged["work_root"])).expanduser().resolve()
                if not work.is_dir():
                    raise ProjectError("INVALID_CONFIG", "work_root 不存在或不是目录")
                merged["work_root"] = str(work)
                safe = sanitize(merged)
                snapshot = canonical_json(safe)
                digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
                version = int(row["config_version"]) + 1
                self._db.execute(
                    "UPDATE projects SET config_snapshot=?,config_hash=?,config_version=? WHERE id=?",
                    (snapshot, digest, version, project_id))
                self._db.execute(
                    "INSERT INTO config_snapshots VALUES(?,?,?,?,?)",
                    (project_id, version, utc_now(), snapshot, digest))
                self.event(project_id, code="CONFIG_SNAPSHOT", message="配置快照已更新",
                           data={"version": version, "config_hash": digest})
            self._db.execute("UPDATE projects SET updated_at=? WHERE id=?", (utc_now(), project_id))
        return self.load_project(project_id)

    def list_projects(self, status=None, limit=100):
        if limit < 1 or limit > 1000:
            raise ProjectError("INVALID_CONFIG", "limit 必须在 1..1000")
        query = "SELECT * FROM projects"
        args = []
        if status:
            if status not in PROJECT_STATUSES:
                raise ProjectError("INVALID_STATUS", "未知项目状态：%s" % status)
            query += " WHERE status=?"
            args.append(status)
        query += " ORDER BY updated_at DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            return [self._decode(r, ("config_snapshot",)) for r in self._db.execute(query, args)]

    def init_stages(self, project_id, stage_names):
        with self.transaction():
            self._project(project_id)
            for position, name in enumerate(stage_names):
                self._db.execute(
                    "INSERT OR IGNORE INTO stages(project_id,name,position,updated_at) "
                    "VALUES(?,?,?,?)", (project_id, name, position, utc_now()))

    def get_stage(self, project_id, stage):
        with self._lock:
            return self._stage_row(self._db.execute(
                "SELECT * FROM stages WHERE project_id=? AND name=?",
                (project_id, stage)).fetchone())

    def list_stages(self, project_id):
        with self._lock:
            self._project(project_id)
            return [self._stage_row(r) for r in self._db.execute(
                "SELECT * FROM stages WHERE project_id=? ORDER BY position,name", (project_id,))]

    def invalidate_stale_stages(self, project_id, downstream_of=None):
        """把配置已变的已完成阶段重置为 pending，并级联失效其下游阶段。

        阶段完成时会把当时的 ``config_hash`` 写进 input_snapshot。项目配置
        （游戏目录、MOD 来源、参考音等）变更后，旧快照对应的产物不再代表当前
        配置，必须重跑，否则会一直复用上一次的结果。

        ``downstream_of`` 是阶段名到其下游阶段集合的映射（可传空）。
        返回被失效的阶段名列表。
        """
        now = utc_now()
        invalidated: list[str] = []
        seen: set[str] = set()
        with self.transaction():
            project = self._project(project_id)
            current_hash = project["config_hash"]
            rows = {row["name"]: row for row in self.list_stages(project_id)}
            for name, row in rows.items():
                if row["status"] != "done":
                    continue
                snapshot = row.get("input") or {}
                recorded = snapshot.get("config_hash") if isinstance(snapshot, dict) else None
                # 旧数据没有记录 config_hash 的阶段无法判定，保持原状不误伤。
                if recorded is None or recorded == current_hash:
                    continue
                self._db.execute(
                    "UPDATE stages SET status='pending',error_code=NULL,error_message=NULL,"
                    "finished_at=NULL,lease_owner=NULL,lease_until=NULL,run_id=NULL,"
                    "input_snapshot=NULL,output_snapshot=NULL,updated_at=? "
                    "WHERE project_id=? AND name=?", (now, project_id, name))
                self._db.execute(
                    "UPDATE items SET status='pending',error_code=NULL,error_message=NULL "
                    "WHERE project_id=? AND stage=? AND status IN ('failed','cancelled')",
                    (project_id, name))
                self.event(project_id, name, code="STAGE_INVALIDATED",
                           message="配置已变更，阶段需重跑",
                           data={"recorded_config_hash": recorded,
                                  "current_config_hash": current_hash})
                invalidated.append(name)
                seen.add(name)
            # 级联：失效阶段的下游同样不再可信。
            pending = list(invalidated)
            while pending:
                parent = pending.pop()
                for child in (downstream_of or {}).get(parent, ()):
                    if child in seen:
                        continue
                    child_row = rows.get(child)
                    if child_row is None or child_row["status"] != "done":
                        continue
                    self._db.execute(
                        "UPDATE stages SET status='pending',error_code=NULL,error_message=NULL,"
                        "finished_at=NULL,lease_owner=NULL,lease_until=NULL,run_id=NULL,"
                        "input_snapshot=NULL,output_snapshot=NULL,updated_at=? "
                        "WHERE project_id=? AND name=?", (now, project_id, child))
                    self._db.execute(
                        "UPDATE items SET status='pending',error_code=NULL,error_message=NULL "
                        "WHERE project_id=? AND stage=? AND status IN ('failed','cancelled')",
                        (project_id, child))
                    self.event(project_id, child, code="STAGE_INVALIDATED",
                               message="上游阶段已失效，需重跑",
                               data={"because": parent})
                    invalidated.append(child)
                    seen.add(child)
                    pending.append(child)
            if invalidated:
                self._db.execute(
                    "UPDATE projects SET status='active',updated_at=? WHERE id=?",
                    (now, project_id))
        return invalidated

    def claim_stage(self, project_id, stage, lease_seconds=300, owner=None):
        owner = owner or self.owner
        lease_seconds = max(1, float(lease_seconds))
        with self.transaction():
            project = self._project(project_id)
            row = self._db.execute(
                "SELECT * FROM stages WHERE project_id=? AND name=?",
                (project_id, stage)).fetchone()
            if row is None:
                raise ProjectError("STAGE_NOT_FOUND", "阶段不存在：%s" % stage)
            if project["cancel_requested"]:
                self._mark_cancelled(project_id, stage, "项目已请求取消")
                raise ProjectError("CANCELLED", "项目已请求取消")
            if row["status"] == "done":
                return None
            if row["status"] == "blocked":
                raise ProjectError("STAGE_BLOCKED", "阶段被阻断，请先执行 repair")
            now = utc_now()
            if row["status"] == "running" and (row["lease_until"] or 0) > now:
                raise StageBusy("STAGE_BUSY", "阶段仍在运行：%s" % stage)
            run_id = uuid.uuid4().hex
            self._db.execute(
                "UPDATE stages SET status='running',attempts=attempts+1,started_at=?,"
                "finished_at=NULL,input_snapshot=NULL,output_snapshot=NULL,error_code=NULL,"
                "error_message=NULL,lease_owner=?,lease_until=?,run_id=?,updated_at=? "
                "WHERE project_id=? AND name=?",
                (now, owner, now + lease_seconds, run_id, now, project_id, stage))
            self.event(project_id, stage, code="STAGE_STARTED", message="阶段开始",
                       data={"attempt": int(row["attempts"]) + 1, "run_id": run_id, "owner": owner})
            self._db.execute("UPDATE projects SET status='active',cancel_requested=0,updated_at=? WHERE id=?",
                             (now, project_id))
        return {"run_id": run_id, "owner": owner, "attempts": int(row["attempts"]) + 1,
                "lease_until": now + lease_seconds}

    def heartbeat_stage(self, project_id, stage, run_id, lease_seconds=300):
        with self.transaction():
            row = self._db.execute(
                "SELECT * FROM stages WHERE project_id=? AND name=?", (project_id, stage)).fetchone()
            if row is None or row["status"] != "running" or row["run_id"] != run_id:
                raise ProjectError("LEASE_LOST", "阶段租约已丢失")
            until = utc_now() + max(1, float(lease_seconds))
            self._db.execute(
                "UPDATE stages SET lease_until=?,updated_at=? WHERE project_id=? AND name=?",
                (until, utc_now(), project_id, stage))
            return until

    def complete_stage(self, project_id, stage, run_id, inputs=None, outputs=None):
        with self.transaction():
            row = self._db.execute(
                "SELECT * FROM stages WHERE project_id=? AND name=?", (project_id, stage)).fetchone()
            if row is None or row["run_id"] != run_id or row["status"] != "running":
                raise ProjectError("LEASE_LOST", "阶段已完成、取消或租约已丢失")
            if row["lease_until"] and row["lease_until"] <= utc_now():
                raise ProjectError("LEASE_LOST", "阶段租约已过期")
            now = utc_now()
            self._db.execute(
                "UPDATE stages SET status='done',input_snapshot=?,output_snapshot=?,"
                "finished_at=?,lease_owner=NULL,lease_until=NULL,updated_at=? "
                "WHERE project_id=? AND name=?",
                (canonical_json(inputs or {}), canonical_json(outputs or {}), now, now,
                 project_id, stage))
            self._db.execute("UPDATE projects SET status='active',updated_at=? WHERE id=?",
                             (now, project_id))
            self.event(project_id, stage, code="STAGE_DONE", message="阶段完成",
                       data={"output_keys": sorted((outputs or {}).keys())})
        return self.get_stage(project_id, stage)

    def fail_stage(self, project_id, stage, run_id, code, message, data=None):
        with self.transaction():
            row = self._db.execute(
                "SELECT * FROM stages WHERE project_id=? AND name=?", (project_id, stage)).fetchone()
            if row is None or row["run_id"] != run_id or row["status"] != "running":
                raise ProjectError("LEASE_LOST", "阶段不再接受失败提交")
            now = utc_now()
            self._db.execute(
                "UPDATE stages SET status='failed',error_code=?,error_message=?,finished_at=?,"
                "lease_owner=NULL,lease_until=NULL,updated_at=? WHERE project_id=? AND name=?",
                (str(code or "STAGE_FAILED"), sanitize(message), now, now, project_id, stage))
            self._db.execute("UPDATE projects SET status='failed',updated_at=? WHERE id=?",
                             (now, project_id))
            self.event(project_id, stage, level="error", code=code, message=message, data=data)

    def block_stage(self, project_id, stage, code, message, data=None):
        with self.transaction():
            row = self.get_stage(project_id, stage)
            if row["status"] in ("running", "done"):
                raise ProjectError("INVALID_STATUS", "运行中或已完成阶段不能标记 blocked")
            now = utc_now()
            self._db.execute(
                "UPDATE stages SET status='blocked',error_code=?,error_message=?,finished_at=?,"
                "lease_owner=NULL,lease_until=NULL,updated_at=? WHERE project_id=? AND name=?",
                (str(code), sanitize(message), now, now, project_id, stage))
            self.event(project_id, stage, level="warning", code=code, message=message, data=data)

    def _mark_cancelled(self, project_id, stage, message):
        row = self.get_stage(project_id, stage)
        if row["status"] in ("done", "blocked"):
            return
        self._db.execute(
            "UPDATE stages SET status='cancelled',error_code='CANCELLED',error_message=?,"
            "finished_at=?,lease_owner=NULL,lease_until=NULL,updated_at=? "
            "WHERE project_id=? AND name=?",
            (message, utc_now(), utc_now(), project_id, stage))
        self.event(project_id, stage, level="warning", code="CANCELLED", message=message)

    def request_cancel(self, project_id, stage=None):
        with self.transaction():
            self._project(project_id)
            self._db.execute("UPDATE projects SET cancel_requested=1,status='cancelled',updated_at=? WHERE id=?",
                             (utc_now(), project_id))
            if stage:
                self._mark_cancelled(project_id, stage, "已请求取消")
            else:
                for row in self.list_stages(project_id):
                    if row["status"] in ("pending", "running"):
                        self._mark_cancelled(project_id, row["name"], "项目已请求取消")
            self.event(project_id, stage, level="warning", code="CANCEL_REQUESTED",
                       message="已请求取消")
        return self.load_project(project_id)

    def resume_project(self, project_id):
        """显式恢复入口清除全局取消标志；阶段是否可运行仍由门禁决定。"""
        with self.transaction():
            self._project(project_id)
            self._db.execute(
                "UPDATE projects SET cancel_requested=0,status='active',updated_at=? WHERE id=?",
                (utc_now(), project_id))
            self.event(project_id, code="PROJECT_RESUME", message="项目进入显式恢复")
        return self.load_project(project_id)

    def repair_stage(self, project_id, stage):
        with self.transaction():
            row = self.get_stage(project_id, stage)
            if row["status"] == "running" and (row["lease_until"] or 0) > utc_now():
                raise StageBusy("STAGE_BUSY", "活跃阶段不能 repair")
            if row["status"] == "done":
                return row
            self._db.execute(
                "UPDATE stages SET status='pending',error_code=NULL,error_message=NULL,"
                "finished_at=NULL,lease_owner=NULL,lease_until=NULL,run_id=NULL,updated_at=? "
                "WHERE project_id=? AND name=?", (utc_now(), project_id, stage))
            self._db.execute(
                "UPDATE items SET status='pending',error_code=NULL,error_message=NULL "
                "WHERE project_id=? AND stage=? AND status IN ('failed','cancelled')",
                (project_id, stage))
            self._db.execute("UPDATE projects SET cancel_requested=0,status='active',updated_at=? WHERE id=?",
                             (utc_now(), project_id))
            self.event(project_id, stage, code="STAGE_REPAIRED", message="阶段已重置，可恢复运行")
        return self.get_stage(project_id, stage)

    def recover_interrupted(self, stale_after=None, job_stale_after=None):
        """回收过期租约。返回恢复的阶段与中断的 worker 任务，不自动执行。

        ``stale_after`` 控制阶段租约；默认只回收已过期租约，避免新 worker
        误抢仍在运行的阶段。``job_stale_after`` 可单独控制任务账本回收，
        worker 重启时可用 0 立即把旧 running 任务标为 interrupted。
        """
        now = utc_now()
        recovered = []
        with self.transaction():
            for row in self._db.execute("SELECT * FROM stages WHERE status='running'").fetchall():
                if stale_after is None:
                    stale = (row["lease_until"] or 0) <= now
                else:
                    stale = (now - float(row["started_at"] or row["updated_at"])) >= float(stale_after)
                if not stale:
                    continue
                self._db.execute(
                    "UPDATE stages SET status='pending',lease_owner=NULL,lease_until=NULL,"
                    "run_id=NULL,error_code='INTERRUPTED',error_message='执行中断，等待恢复',"
                    "updated_at=? WHERE project_id=? AND name=?",
                    (now, row["project_id"], row["name"]))
                self._db.execute(
                    "UPDATE items SET status='pending' WHERE project_id=? AND stage=? AND status='running'",
                    (row["project_id"], row["name"]))
                self._db.execute(
                    "UPDATE projects SET status='interrupted',updated_at=? WHERE id=?",
                    (now, row["project_id"]))
                self.event(row["project_id"], row["name"], level="warning", code="INTERRUPTED",
                           message="已回收中断阶段，等待显式恢复")
                recovered.append({"project_id": row["project_id"], "stage": row["name"]})
            if job_stale_after is None:
                job_stale_after = 300.0 if stale_after is None else float(stale_after)
            job_cutoff = now - float(job_stale_after)
            jobs = [r[0] for r in self._db.execute(
                "SELECT id FROM jobs WHERE status IN ('queued','running') "
                "AND updated_at<=?", (job_cutoff,))]
            for job_id in jobs:
                self._db.execute(
                    "UPDATE jobs SET status='interrupted',error='worker interrupted; use project_resume',"
                    "updated_at=? WHERE id=?", (now, job_id))
        return {"stages": recovered, "jobs": jobs}

    def upsert_items(self, project_id, stage, items):
        """原子替换阶段条目。音频正文仍留在文件系统，不入库。"""
        now = utc_now()
        with self.transaction():
            self._project(project_id)
            for item in items:
                item_id = str(item.get("item_id") or "")
                audio_rel = str(item.get("audio_rel") or "").replace("\\", "/")
                if not item_id or not audio_rel or audio_rel.startswith("/") or ".." in audio_rel.split("/"):
                    raise ProjectError("INVALID_ITEM", "条目需要合法 item_id 与相对 audio_rel")
                metadata = sanitize(item.get("metadata") or {})
                self._db.execute(
                    "INSERT INTO items(project_id,item_id,source_path,audio_rel,role,stage,status,"
                    "metadata_json,updated_at) VALUES(?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(project_id,item_id) DO UPDATE SET source_path=excluded.source_path,"
                    "audio_rel=excluded.audio_rel,role=excluded.role,stage=excluded.stage,"
                    "status=CASE WHEN items.status='done' THEN 'done' ELSE excluded.status END,"
                    "metadata_json=excluded.metadata_json,updated_at=excluded.updated_at",
                    (project_id, item_id, item.get("source_path"), audio_rel, item.get("role"),
                     stage, item.get("status", "pending"), canonical_json(metadata), now))
            ids = [str(item.get("item_id") or "") for item in items]
            # An empty item list is an explicit "clear this stage": remove all
            # existing rows so stale entries cannot survive an empty scan.
            if ids:
                marks = ",".join("?" for _ in ids)
                self._db.execute(
                    "DELETE FROM items WHERE project_id=? AND stage=? AND item_id NOT IN (%s)" % marks,
                    (project_id, stage, *ids))
            else:
                self._db.execute(
                    "DELETE FROM items WHERE project_id=? AND stage=?",
                    (project_id, stage))

    def list_items(self, project_id, stage=None, status=None):
        query = "SELECT * FROM items WHERE project_id=?"
        args = [project_id]
        if stage:
            query += " AND stage=?"
            args.append(stage)
        if status:
            if status not in ITEM_STATUSES:
                raise ProjectError("INVALID_STATUS", "未知条目状态：%s" % status)
            query += " AND status=?"
            args.append(status)
        query += " ORDER BY item_id"
        with self._lock:
            return [self._decode(r, ("metadata_json",)) for r in self._db.execute(query, args)]

    def update_item(self, project_id, item_id, status, stage=None, error_code=None,
                    error_message=None, metadata=None):
        if status not in ITEM_STATUSES:
            raise ProjectError("INVALID_STATUS", "未知条目状态：%s" % status)
        with self.transaction():
            row = self._db.execute(
                "SELECT * FROM items WHERE project_id=? AND item_id=?",
                (project_id, item_id)).fetchone()
            if row is None:
                raise ProjectError("ITEM_NOT_FOUND", "条目不存在：%s" % item_id)
            meta = json.loads(row["metadata_json"])
            meta.update(sanitize(metadata or {}))
            self._db.execute(
                "UPDATE items SET stage=COALESCE(?,stage),status=?,attempts=attempts+1,"
                "metadata_json=?,error_code=?,error_message=?,updated_at=? "
                "WHERE project_id=? AND item_id=?",
                (stage, status, canonical_json(meta), error_code, sanitize(error_message),
                 utc_now(), project_id, item_id))

    def event(self, project_id, stage=None, item_id=None, level="info", code="EVENT",
              message="", data=None, **kwargs):
        # 同时兼容 record_error 的直观调用方式。
        code = kwargs.get("error_code", code)
        message = kwargs.get("error_message", message)
        if kwargs.get("error_data") is not None:
            data = kwargs["error_data"]
        now = utc_now()
        safe = sanitize(data or {})
        with self.transaction():
            self._project(project_id)
            self._db.execute(
                "INSERT INTO events(project_id,stage,item_id,level,code,message,data_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (project_id, stage, item_id, level, str(code), sanitize(message),
                 canonical_json(safe), now))
        return now

    def record_error(self, project_id, code, message, stage=None, item_id=None, data=None):
        self.event(project_id, stage, item_id, level="error", code=code, message=message, data=data)
        return self.list_errors(project_id, limit=1)[0]

    def list_events(self, project_id, limit=500):
        if limit < 1 or limit > 10000:
            raise ProjectError("INVALID_CONFIG", "limit 必须在 1..10000")
        with self._lock:
            return [self._decode(r, ("data_json",)) for r in self._db.execute(
                "SELECT * FROM events WHERE project_id=? ORDER BY id DESC LIMIT ?",
                (project_id, int(limit)))]

    def list_errors(self, project_id, limit=500):
        if limit < 1 or limit > 10000:
            raise ProjectError("INVALID_CONFIG", "limit 必须在 1..10000")
        with self._lock:
            return [self._decode(r, ("data_json",)) for r in self._db.execute(
                "SELECT * FROM events WHERE project_id=? AND level='error' ORDER BY id DESC LIMIT ?",
                (project_id, int(limit)))]

    def export_project(self, project_id):
        """诊断专用白名单元数据导出；永不复制数据库或文件系统内容。"""
        project = self.load_project(project_id)
        return sanitize({
            "schema_version": SCHEMA_VERSION,
            "project": project,
            "items": self.list_items(project_id),
            "errors": self.list_errors(project_id),
            "events": self.list_events(project_id),
        })

    # worker 任务账本与项目库同事务域，重启后可查询旧任务。
    def create_job(self, job_id, kind, payload=None, project_id=None, status="queued"):
        now = utc_now()
        with self.transaction():
            if project_id and not self._db.execute(
                    "SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                # project_create/project_scan 可以在项目尚不存在时入队。
                project_id = None
            self._db.execute(
                "INSERT INTO jobs(id,kind,project_id,status,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)", (job_id, kind, project_id, status,
                                           canonical_json(payload or {}), now, now))
        return self.get_job(job_id)

    def link_job_project(self, job_id, project_id):
        with self.transaction():
            self._project(project_id)
            if self.get_job(job_id) is None:
                raise ProjectError("JOB_NOT_FOUND", "任务不存在：%s" % job_id)
            self._db.execute("UPDATE jobs SET project_id=?,updated_at=? WHERE id=?",
                             (project_id, utc_now(), job_id))

    def get_job(self, job_id):
        with self._lock:
            return self._decode(self._db.execute(
                "SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone(),
                ("payload_json", "result_json"))

    def list_jobs(self, project_id=None, limit=100):
        query = "SELECT * FROM jobs"
        args = []
        if project_id:
            query += " WHERE project_id=?"
            args.append(project_id)
        query += " ORDER BY created_at DESC,id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            return [self._decode(r, ("payload_json", "result_json")) for r in self._db.execute(query, args)]

    def update_job(self, job_id, status, result=None, error=None):
        if status not in JOB_STATUSES:
            raise ProjectError("INVALID_STATUS", "未知任务状态：%s" % status)
        with self.transaction():
            if self.get_job(job_id) is None:
                raise ProjectError("JOB_NOT_FOUND", "任务不存在：%s" % job_id)
            self._db.execute(
                "UPDATE jobs SET status=?,result_json=?,error=?,updated_at=? WHERE id=?",
                (status, canonical_json(result) if result is not None else None,
                 sanitize(error), utc_now(), job_id))

    def next_job_id(self):
        with self.transaction():
            row = self._db.execute("SELECT id FROM jobs ORDER BY created_at DESC,id DESC LIMIT 1").fetchone()
            return int(row["id"]) + 1 if row and str(row["id"]).isdigit() else 1
