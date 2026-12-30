"""Long-running, offline SDK evaluation on disposable databases. No user notes."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

from .contrast import build_contrast
from .memory import build_memory
from .prepare import ROOT, stable_order
from .transfer import build_transfer

BASE = "2b49318b7c26331e91e0d4021283b364b3c425f4"
WORK = ROOT / "package" / "v0.5.3" / "long-study"
BACKGROUNDS = (
    "项目{unit}的访客卡在{day}由{who}交回前台，保留记录{n}个月。",
    "资料组{unit}因磁盘维护将夜间归档时间改为{hour}点，旧时间表已作废。",
    "站点{unit}的日照探头型号为 LUX-{i}，每{n}分钟记录一次变化。",
    "订单{unit}退件后，纸质凭据由{who}保存，{day}之前交给财务。",
    "库区{unit}决定保留人工核货，因为自动分拣遇到反光封条会误判。",
    "设备{unit}故障码 ALM-{i} 表示水位超过{n}厘米，需先断开进水阀。",
    "展位{unit}试过扫码进场，最后选择纸质凭证，访客在{hour}点后可领取。",
    "交接单{unit}曾要求上门前付款，本月调整为验收后结算。",
    "温室{unit}周末只开侧门，挂牌人是{who}，{day}上午例行检查。",
    "客户{unit}选择到店取件，取货号为 BX-{i}，超时{n}小时后自动取消。",
    "录音室{unit}在开场前{n}分钟完成返听测试，主演使用有线耳机。",
    "工位{unit}的云端备份仍在评估，不影响本地定时保存。",
)


def dataset():
    docs = []
    queries = []
    for name, ds in (
        ("memory", build_memory()),
        ("transfer", build_transfer()),
        ("contrast", build_contrast()),
    ):
        docs.extend(ds["corpus"])
        queries.extend([{**q, "set": name} for q in ds["queries"]])
    for i in range(10000 - len(docs)):
        body = BACKGROUNDS[i % len(BACKGROUNDS)].format(
            unit=f"{i:04}",
            i=i + 1000,
            n=1 + i % 79,
            hour=i % 24,
            day="星期" + "一二三四五六日"[i % 7],
            who=("值日员", "店长", "测试员", "保管员", "值班经理")[i % 5],
        )
        docs.append({"id": "d-" + stable_order(body)[:20], "text": body})
    assert len({d["id"] for d in docs}) == len({d["text"] for d in docs}) == 10000
    assert len({q["id"] for q in queries}) == 244
    return {"docs": sorted(docs, key=lambda d: d["id"]), "queries": queries}


def signature(ds):
    return hashlib.sha256(
        json.dumps(ds, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def activate(work, variant):
    for v in (
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "ANTHROPIC_API_KEY",
        "MEMPALACE_LAUNCHER",
        "MEMPALACE_VECTOR_CACHE",
    ):
        os.environ.pop(v, None)
    os.environ.update(
        MEMPALACE_PATH=str(work),
        MEMPALACE_ROOT=str(work),
        MEMPALACE_WING="evaluation",
        MEMPALACE_EMBEDDING_BACKEND="auto",
        MEMPALACE_ADAPTIVE_BASELINES_PATH=str(work / "adaptive.json"),
        ANONYMIZED_TELEMETRY="False",
        HF_HUB_OFFLINE="1",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
    )
    root = ROOT if variant == "current" else WORK / BASE
    sys.path.insert(0, str(root / "src"))
    import mempalace_evolve as sdk

    assert Path(sdk.__file__).resolve().is_relative_to((root / "src").resolve())
    return sdk.MemPalace


def seed(cls, path):
    ds = dataset()
    from mempalace_evolve.core.embeddings import get_ef_status
    from mempalace_evolve.core.chroma_helper import close_client
    from mempalace_evolve.core.zh_encoder import get_encoder
    from mempalace_evolve.core.cross_encoder import get_reranker

    if not get_encoder() or not get_reranker():
        raise RuntimeError("Real local models required")
    with cls(path, wing="evaluation", llm_enabled=False) as p:
        col = p._get_collection()
        assert not get_ef_status()["fallback"] and col.count() == 0
        meta = {
            "wing": "evaluation",
            "room": "benchmark",
            "filed_at": "2026-01-01T00:00:00+00:00",
            "last_accessed": "2026-01-01T00:00:00+00:00",
            "importance": 0.5,
            "memory_type": "semantic",
        }
        begin = time.perf_counter()
        for start in range(0, 10000, 128):
            rows = ds["docs"][start : start + 128]
            col.add(
                ids=[d["id"] for d in rows],
                documents=[d["text"] for d in rows],
                metadatas=[dict(meta) for _ in rows],
            )
            if start % 1024 == 0:
                print("indexed", start + len(rows), flush=True)
        assert col.count() == 10000
        print(
            "seeded",
            signature(ds),
            "index seconds",
            round(time.perf_counter() - begin, 2),
            flush=True,
        )
    close_client(str(path / "palace"))
    (path / "digest").write_text(signature(ds), encoding="ascii")


def prepare():
    WORK.mkdir(parents=True, exist_ok=True)
    src = WORK / BASE
    if not (src / "src" / "mempalace_evolve" / "sdk.py").exists():
        blob = subprocess.check_output(["git", "archive", "--format=zip", BASE, "src"], cwd=ROOT)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            z.extractall(src)
    target = WORK / "seed"
    if not target.exists():
        work = Path(tempfile.mkdtemp(prefix="seed-", dir=WORK))
        seed(activate(work, "baseline"), work)
        work.rename(target)
    assert (target / "digest").read_text(encoding="ascii") == signature(dataset())


def quantiles(values):
    return {
        "p50_ms": round(statistics.median(values), 1),
        "p95_ms": round(statistics.quantiles(values, n=100, method="inclusive")[94], 1),
    }


def peak_memory_mib():
    """Peak resident memory of the isolated evaluation process only."""
    if os.name == "nt":
        import ctypes as ct

        class Counters(ct.Structure):
            _fields_ = [
                ("size", ct.c_uint32),
                ("faults", ct.c_uint32),
                ("peak", ct.c_size_t),
                ("rest", ct.c_size_t * 7),
            ]

        counters = Counters()
        counters.size = ct.sizeof(counters)
        process = ct.windll.kernel32.GetCurrentProcess
        process.restype = ct.c_void_p
        info = ct.windll.psapi.GetProcessMemoryInfo
        info.argtypes = [ct.c_void_p, ct.POINTER(Counters), ct.c_uint32]
        if not info(process(), ct.byref(counters), counters.size):
            raise OSError("Unable to read process memory")
        return round(counters.peak / 1048576, 1)
    import resource

    high = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(high / (1048576 if sys.platform == "darwin" else 1024), 1)


def measure_scale(cls, path):
    from .metrics import evaluate
    from mempalace_evolve.core.zh_encoder import get_encoder
    from mempalace_evolve.core.cross_encoder import get_reranker

    ds = dataset()
    assert signature(ds) == (path / "digest").read_text(encoding="ascii")
    assert get_encoder() and get_reranker()
    measurements = {}
    with cls(path, wing="evaluation", llm_enabled=False) as p:
        docs = p._get_collection().get(include=["documents"])
        assert dict(zip(docs["ids"], docs["documents"])) == {r["id"]: r["text"] for r in ds["docs"]}
        for mode in ("hybrid", "deep"):
            elapsed = []
            ranks = {}
            for i, q in enumerate(ds["queries"]):
                before = time.perf_counter()
                hits = p.recall(q["text"], limit=10, threshold=0.8, mode=mode)
                elapsed.append((time.perf_counter() - before) * 1000)
                if not i:
                    print(
                        mode,
                        "cold ms",
                        round(elapsed[0], 1),
                        "chunks",
                        p.advanced_query.index.last_index,
                        flush=True,
                    )
                if hits:
                    evidence = hits[0]["explanation"]["retrieval"]
                    assert evidence["model"].startswith("bge-")
                    if mode == "deep":
                        assert evidence["cross_encoder"]
                ranks[q["id"]] = [r["drawer_id"] for r in hits]
                if (i + 1) % 40 == 0:
                    print(mode, i + 1, flush=True)
            measurements[mode] = {
                "first_ms": round(elapsed[0], 1),
                **quantiles(elapsed[1:]),
                "all": evaluate(ds["queries"], ranks),
                "by_set": {
                    n: evaluate([q for q in ds["queries"] if q["set"] == n], ranks)
                    for n in ("memory", "transfer", "contrast")
                },
            }
    return {
        "signature": signature(ds),
        "records": len(ds["docs"]),
        "queries": len(ds["queries"]),
        "methods": measurements,
        "peak_mib": peak_memory_mib(),
    }


def child(task, variant, path, step=0):
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "benchmarks.long_memory",
            task,
            "--version",
            variant,
            "--work",
            str(path),
            "--step",
            str(step),
        ],
        cwd=ROOT,
        check=True,
    )


def save(label, obj):
    (WORK / (label + ".json")).write_text(
        json.dumps(obj, sort_keys=True, indent=2, allow_nan=False), encoding="utf8"
    )


def parent(task, variant):
    prepare()
    if task == "prepare":
        return
    if task == "scale":
        with tempfile.TemporaryDirectory(prefix="eval-", dir=WORK) as folder:
            path = Path(folder)
            shutil.copytree(WORK / "seed", path, dirs_exist_ok=True)
            child(task, variant, path)
            child("restart", variant, path)
        return
    from .long_sessions import run_sequence

    run_sequence(task, variant)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "task",
        choices=("prepare", "scale", "restart", "sessions", "changes", "lifecycle"),
        default="prepare",
        nargs="?",
    )
    parser.add_argument("--version", choices=("baseline", "current"), default="current")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--step", type=int, default=0)
    args = parser.parse_args()
    if not args.work:
        parent(args.task, args.version)
        return
    work = args.work.resolve()
    if work.parent != WORK.resolve() or not work.name.startswith("eval-"):
        raise ValueError("Use the parent process to allocate a new test store")
    cls = activate(work, args.version)
    if args.task == "scale":
        result = measure_scale(cls, work)
        save("scale-" + args.version, result)
    elif args.task == "restart":
        from mempalace_evolve.core.zh_encoder import get_encoder

        assert get_encoder()
        q = dataset()["queries"][0]["text"]
        with cls(work, wing="evaluation", llm_enabled=False) as p:
            assert p._get_collection().count() == 10000
            start = time.perf_counter()
            p.recall(q, limit=10, mode="hybrid")
            info = p.advanced_query.index.last_index
            assert info["disk"] == info["chunks"] == 10000 and info["encoded"] == 0
            save(
                "restart-" + args.version,
                {"first_ms": round((time.perf_counter() - start) * 1000, 1), **info},
            )
    else:
        from .long_sessions import episode

        episode(cls, args.task, work, args.step)


if __name__ == "__main__":
    main()
