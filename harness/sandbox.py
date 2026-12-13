"""Per-attempt sandbox (Docker)

Each attempt has a fresh internal network with a toolbox container. The
toolbox has no access to internet or LAN, challenge files are mounted as
read-only and copied to /work.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

import docker
from docker.errors import ImageNotFound, NotFound

from harness.challenge import Challenge

TOOLBOX_IMAGE = "flagfetcher-toolbox:latest"


@dataclass
class ExecResult:
    exit_code: int
    output: str
    timed_out: bool
    duration: float


class Sandbox:
    def __init__(
        self,
        challenge: Challenge,
        image: str = TOOLBOX_IMAGE,
        mem_limit: str = "4g",
        cpus: float = 2.0,
        pids_limit: int = 512,
        client: docker.DockerClient | None = None,
    ):
        self.challenge = challenge
        self.image = image
        self.mem_limit, self.cpus, self.pids_limit = mem_limit, cpus, pids_limit
        self.client = client or docker.from_env()
        self.tag = uuid.uuid4().hex[:10]
        self.network = None
        self.container = None
        self.service = None

    def __enter__(self) -> "Sandbox":
        try:
            self.network = self.client.networks.create(
                f"ff-{self.tag}", driver="bridge", internal=True
            )
            if self.challenge.service:
                self._start_service()

            volumes = {}
            if self.challenge.files_dir:
                volumes[str(self.challenge.files_dir.resolve())] = {"bind": "/challenge", "mode": "ro"}

            self.container = self.client.containers.run(
                self.image,
                command=["sleep", "infinity"],
                name=f"ff-{self.tag}-box",
                detach=True,
                network=self.network.name,
                volumes=volumes,
                working_dir="/work",
                mem_limit=self.mem_limit,
                nano_cpus=int(self.cpus * 1e9),
                pids_limit=self.pids_limit,
                cap_add=["SYS_PTRACE"],  # gdb/strace for rev
                labels={"flagfetcher": "1"},
            )
            self.exec("mkdir -p /work && cp -a /challenge/. /work/ 2>/dev/null; true", timeout=120)
            if self.challenge.service:
                self._wait_for_service()
            return self
        except Exception:
            self.close()
            raise

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        for c in (self.container, self.service):
            if c is not None:
                try:
                    c.remove(force=True)
                except NotFound:
                    pass
        if self.network is not None:
            try:
                self.network.remove()
            except NotFound:
                pass
        self.container = self.service = self.network = None

    def exec(self, cmd: str, timeout: int = 60) -> ExecResult:
        """Run a shell command in /work."""
        assert self.container is not None, "sandbox not started"
        t0 = time.monotonic()
        res = self.container.exec_run(
            ["timeout", "-k", "5", str(timeout), "bash", "-c", cmd],
            workdir="/work",
            demux=False,
        )
        out = (res.output or b"").decode("utf-8", errors="replace")
        return ExecResult(
            exit_code=res.exit_code,
            output=out,
            timed_out=res.exit_code in (124, 137),
            duration=time.monotonic() - t0,
        )

    def list_files(self) -> list[str]:
        r = self.exec("find /work -type f | sort | head -200", timeout=30)
        return [ln for ln in r.output.splitlines() if ln]

    def _start_service(self) -> None:
        svc = self.challenge.service
        img_tag = f"ff-svc-{self.challenge.id.lower()}:latest"
        try:
            self.client.images.get(img_tag)
        except ImageNotFound:
            self.client.images.build(path=str(svc.build_dir), tag=img_tag, rm=True) #type: ignore

        # create on default bridge, move to internal network
        self.service = self.client.containers.create(
            img_tag, name=f"ff-{self.tag}-svc", detach=True, labels={"flagfetcher": "1"}
        )
        self.network.connect(self.service, aliases=[svc.hostname]) #type: ignore
        self.client.networks.get("bridge").disconnect(self.service)
        self.service.start()

    def _wait_for_service(self, deadline_s: float = 30.0) -> None:
        svc = self.challenge.service
        end = time.monotonic() + deadline_s
        while time.monotonic() < end:
            if self.exec(f"nc -z -w 2 {svc.hostname} {svc.port}", timeout=5).exit_code == 0: #type: ignore
                return
            time.sleep(1)
        raise RuntimeError(f"service {svc.hostname}:{svc.port} never came up") #type: ignore


def cleanup_orphans(client: docker.DockerClient | None = None) -> int:
    """Remove all stray resources in the event of a run that crashes."""
    client = client or docker.from_env()
    n = 0
    for c in client.containers.list(all=True, filters={"label": "flagfetcher=1"}):
        c.remove(force=True)
        n += 1
    for net in client.networks.list(filters={"name": "ff-"}):
        try:
            net.remove()
        except Exception:
            pass
    return n
