"""Gen3D Cloud orchestrator.

Fixes vs the pasted draft this adapts:
- GpuPool does NOT reference a global orchestrator. It accepts an
  `on_preempt` callback in __init__ (job_id -> None) which the
  Orchestrator wires to its own cancellation path.
- `asyncio.get_event_loop().create_task` -> `asyncio.create_task`.
- GPU-release accounting records ACTUAL elapsed time (release time
  minus acquire time), not `busy_until - now + 180`.

Behaviour:
- Conditioning.cache_key() = SHA256 of sorted JSON of the conditioning.
- Cache by conditioning hash: a cache hit returns a DONE job with
  0 GPU seconds and no GPU slot taken.
- Draft-first gating: HD requires an accepted draft. accept_draft()
  marks a draft job; submit() for HD without an accepted, completed
  draft raises DraftRequiredError (the app turns it into HTTP 409).
- Preemptible priority queue: HD > standard > draft; a higher tier
  may preempt a running draft job (via the pool's on_preempt hook).
- Cancellation propagates end-to-end: every stage checks
  job.cancelled, and cancel() sets the event + state.
- Stage metrics: wall / GPU / CPU seconds per job.
"""
import asyncio
import hashlib
import heapq
import json
import os
import time
import uuid
from dataclasses import dataclass, field

from adapters import DraftAdapter, KclAdapter, ProductionAdapter
from geometry import build_asset  # noqa: F401  (re-exported for callers)
from store import ObjectStore, get_store

STAGE_DELAY = float(os.environ.get("GEN3D_STAGE_DELAY", "0.05"))

TIER_PRIORITY = {"draft": 1, "standard": 2, "hd": 3}
TIER_SLOTS = {"draft": 2, "standard": 2, "hd": 1}

JOB_STAGES = ("queued", "conditioning", "multiview", "geometry", "post", "uploading", "done")


class DraftRequiredError(Exception):
    """HD submitted without an accepted draft. Carries the draft id
    (if any) so the app can return HTTP 409 with {"detail", "draft_job_id"}."""

    def __init__(self, detail: str, draft_job_id: str | None = None):
        super().__init__(detail)
        self.detail = detail
        self.draft_job_id = draft_job_id


@dataclass(frozen=True)
class Conditioning:
    prompt: str = ""
    image_key: str | None = None
    style_tags: tuple = ()
    symmetry: bool = False
    poly_budget: str = "high"
    seed: int = 0
    tier: str = "standard"
    engine: str = "kcl"

    def cache_key(self) -> str:
        payload = {
            "prompt": self.prompt,
            "image_key": self.image_key,
            "style_tags": sorted(self.style_tags),
            "symmetry": self.symmetry,
            "poly_budget": self.poly_budget,
            "seed": self.seed,
            "tier": self.tier,
            "engine": self.engine,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class JobState:
    QUEUED = "queued"
    CONDITIONING = "conditioning"
    MULTIVIEW = "multiview"
    GEOMETRY = "geometry"
    POST = "post"
    UPLOADING = "uploading"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Job:
    id: str
    conditioning: Conditioning
    state: str = JobState.QUEUED
    draft_accepted: bool = False
    cache_hit: bool = False
    progress: float = 0.0
    metrics: dict = field(default_factory=lambda: {
        "wall_s": 0.0, "gpu_s": 0.0, "cpu_s": 0.0, "stages": {}})
    provenance: str | None = None
    kcl_source: str | None = None
    template: str | None = None
    tri_count: int = 0
    report: dict = field(default_factory=dict)
    manifest: dict = field(default_factory=dict)
    store_key: str | None = None
    download_url: str | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "state": self.state,
            "tier": self.conditioning.tier, "engine": self.conditioning.engine,
            "prompt": self.conditioning.prompt,
            "draft_accepted": self.draft_accepted,
            "cache_hit": self.cache_hit, "progress": self.progress,
            "metrics": self.metrics, "provenance": self.provenance,
            "tri_count": self.tri_count, "report": self.report,
            "manifest": self.manifest, "store_key": self.store_key,
            "download_url": self.download_url, "error": self.error,
            "created_at": self.created_at,
        }


class GpuPool:
    """Tier-partitioned GPU slots with borrowing + draft preemption.

    No global orchestrator reference: preemption is delivered through
    the `on_preempt(job_id)` callback passed to __init__.
    """

    def __init__(self, slots: dict | None = None, on_preempt=None):
        self.slots = dict(slots or TIER_SLOTS)
        self.on_preempt = on_preempt
        self._holders: dict = {t: {} for t in self.slots}  # tier -> {job_id: acquire_time}
        self._borrowed: dict = {}  # job_id -> tier the slot was taken from

    def _free(self, tier: str) -> bool:
        return len(self._holders.get(tier, {})) < self.slots.get(tier, 0)

    def _try_grant(self, tier: str, job_id: str) -> bool:
        if self._free(tier):
            self._holders[tier][job_id] = time.monotonic()
            return True
        if tier != "draft" and self._free("draft"):
            # Borrow a free draft slot.
            self._holders["draft"][job_id] = time.monotonic()
            self._borrowed[job_id] = "draft"
            return True
        return False

    async def acquire(self, tier: str, job_id: str, cancelled: asyncio.Event) -> bool:
        """Wait for a slot. Returns False if cancelled while waiting.
        A higher tier (standard/hd) preempts a running draft job when
        no slot is free anywhere."""
        while not cancelled.is_set():
            if self._try_grant(tier, job_id):
                return True
            if tier != "draft" and self._holders.get("draft"):
                victim = next(iter(self._holders["draft"]))
                if victim != job_id:
                    del self._holders["draft"][victim]
                    self._borrowed.pop(victim, None)
                    if self.on_preempt is not None:
                        try:
                            self.on_preempt(victim)
                        except Exception:
                            pass
                    continue  # re-loop: the freed slot is now grantable
            await asyncio.sleep(0.02)
        return False

    def release(self, tier: str, job_id: str) -> float:
        """Release a slot; returns ACTUAL GPU seconds held
        (release time minus acquire time)."""
        now = time.monotonic()
        held_from = self._borrowed.pop(job_id, None)
        for t in list(self._holders):
            if job_id in self._holders[t]:
                start = self._holders[t].pop(job_id)
                return max(0.0, now - start)
        return 0.0


class Orchestrator:
    """Owns jobs, the priority queue, the GPU pool, the result cache,
    and the draft-first gate."""

    def __init__(self, store: ObjectStore | None = None):
        self.store = store or get_store()
        self.jobs: dict = {}
        self.cache: dict = {}  # cache_key -> result dict
        self.pool = GpuPool(on_preempt=self._preempt_job)
        self._queue: list = []  # heap of (-priority, seq, job_id)
        self._seq = 0
        self._draining = False
        self.adapters = {
            "kcl": KclAdapter(),
            "diffusion": ProductionAdapter(),
            "procedural": DraftAdapter(),
        }

    # -- public API ----------------------------------------------------
    def submit(self, conditioning: Conditioning, draft_job_id: str | None = None) -> Job:
        if conditioning.tier not in TIER_PRIORITY:
            raise ValueError(f"unknown tier: {conditioning.tier!r}")
        if conditioning.tier == "hd":
            draft = self.jobs.get(draft_job_id) if draft_job_id else None
            if draft is None:
                raise DraftRequiredError(
                    "HD generation requires an accepted draft job; "
                    "submit a draft first, accept it, then retry with draft_job_id.",
                    draft_job_id=draft_job_id)
            if not draft.draft_accepted:
                raise DraftRequiredError(
                    f"Draft job {draft.id} has not been accepted; "
                    "call accept-draft first.", draft_job_id=draft.id)
            if draft.state != JobState.DONE:
                raise DraftRequiredError(
                    f"Draft job {draft.id} is {draft.state}, not done yet.",
                    draft_job_id=draft.id)
        key = conditioning.cache_key()
        if key in self.cache:
            cached = self.cache[key]
            job = Job(id=str(uuid.uuid4()), conditioning=conditioning,
                      state=JobState.DONE, cache_hit=True, progress=1.0,
                      provenance=cached["provenance"], tri_count=cached["tri_count"],
                      report=dict(cached["report"]), manifest=dict(cached["manifest"]),
                      store_key=cached.get("store_key"), download_url=cached.get("download_url"),
                      kcl_source=cached.get("kcl_source"), template=cached.get("template"))
            job.metrics = {"wall_s": 0.0, "gpu_s": 0.0, "cpu_s": 0.0,
                           "stages": {"cache": {"wall_s": 0.0, "gpu_s": 0.0}}}
            self.jobs[job.id] = job
            return job
        job = Job(id=str(uuid.uuid4()), conditioning=conditioning)
        self.jobs[job.id] = job
        heapq.heappush(self._queue, (-TIER_PRIORITY[conditioning.tier], self._seq, job.id))
        self._seq += 1
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return job  # no loop (e.g. direct sync use): caller drives run_job()
        self._ensure_dispatcher()
        return job

    def accept_draft(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            return False
        job.draft_accepted = True
        return True

    def get_job(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job.state in (JobState.DONE, JobState.FAILED, JobState.CANCELLED):
            return job
        job.cancelled.set()
        job.state = JobState.CANCELLED
        job.error = "cancelled by user"
        return job

    async def wait(self, job_id: str, timeout_s: float = 30.0) -> Job | None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            if job.state in (JobState.DONE, JobState.FAILED, JobState.CANCELLED):
                return job
            await asyncio.sleep(0.02)
        return self.jobs.get(job_id)

    async def run_job(self, job: Job):
        """Run one job through all stages (also used by the dispatcher)."""
        await self._run_job(job)

    # -- internals -----------------------------------------------------
    def _preempt_job(self, job_id: str):
        job = self.jobs.get(job_id)
        if job is not None and job.state not in (JobState.DONE, JobState.FAILED, JobState.CANCELLED):
            job.cancelled.set()
            job.state = JobState.CANCELLED
            job.error = "preempted by a higher-tier job"

    def _ensure_dispatcher(self):
        if self._draining:
            return
        self._draining = True
        asyncio.create_task(self._drain())

    async def _drain(self):
        try:
            while self._queue:
                _, _, job_id = heapq.heappop(self._queue)
                job = self.jobs.get(job_id)
                if job is None or job.state != JobState.QUEUED:
                    continue
                asyncio.create_task(self._run_job(job))
                await asyncio.sleep(0)  # let the new task start before next pop
        finally:
            self._draining = False

    async def _stage(self, job: Job, name: str, coro):
        """Run one stage with cancellation checks + per-stage metrics."""
        if job.cancelled.is_set():
            raise asyncio.CancelledError()
        job.state = name
        t0, c0 = time.monotonic(), time.process_time()
        try:
            result = await coro
        finally:
            job.metrics["stages"][name] = {
                "wall_s": round(time.monotonic() - t0, 4),
                "cpu_s": round(time.process_time() - c0, 4),
            }
        if job.cancelled.is_set():
            raise asyncio.CancelledError()
        return result

    async def _run_job(self, job: Job):
        cond = job.conditioning
        wall0, cpu0 = time.monotonic(), time.process_time()
        gpu_s = 0.0
        adapter = self.adapters.get(cond.engine) or self.adapters["kcl"]
        try:
            await self._stage(job, JobState.CONDITIONING, asyncio.sleep(STAGE_DELAY))
            job.progress = 0.15
            # GPU slot covers multiview + geometry.
            if not await self.pool.acquire(cond.tier, job.id, job.cancelled):
                raise asyncio.CancelledError()
            try:
                await self._stage(job, JobState.MULTIVIEW,
                                  adapter.multiview(cond.prompt, tier=cond.tier))
                job.progress = 0.4
                asset = await self._stage(
                    job, JobState.GEOMETRY,
                    adapter.sdf_latent(cond.prompt, cond.tier))
                job.progress = 0.7
            finally:
                gpu_s = self.pool.release(cond.tier, job.id)
            job.provenance = asset.get("provenance")
            job.kcl_source = asset.get("kcl_source")
            job.template = asset.get("template")
            job.tri_count = int(asset.get("tri_count", 0))
            job.report = dict(asset.get("report", {}))
            job.manifest = dict(asset.get("manifest", {}))
            job._glb = asset["glb"]  # noqa: SLF001  (kept off to_dict)
            await self._stage(job, JobState.POST, asyncio.sleep(STAGE_DELAY))
            job.progress = 0.85
            key = f"{job.id}.glb"

            async def _upload():
                await asyncio.sleep(STAGE_DELAY)
                return self.store.put(key, job._glb, "model/gltf-binary")

            job.store_key = await self._stage(job, JobState.UPLOADING, _upload())
            job.download_url = self.store.signed_url(job.store_key)
            job.progress = 1.0
            job.state = JobState.DONE
        except asyncio.CancelledError:
            if job.state != JobState.CANCELLED:
                job.state = JobState.CANCELLED
                job.error = "cancelled"
        except Exception as e:
            if job.state != JobState.CANCELLED:
                job.state = JobState.FAILED
                job.error = f"{type(e).__name__}: {e}"
        finally:
            job.metrics["wall_s"] = round(time.monotonic() - wall0, 4)
            job.metrics["cpu_s"] = round(time.process_time() - cpu0, 4)
            job.metrics["gpu_s"] = round(gpu_s, 4)
            if job.state == JobState.DONE:
                self.cache[cond.cache_key()] = {
                    "provenance": job.provenance, "tri_count": job.tri_count,
                    "report": dict(job.report), "manifest": dict(job.manifest),
                    "store_key": job.store_key, "download_url": job.download_url,
                    "kcl_source": job.kcl_source, "template": job.template,
                }
