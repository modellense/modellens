# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Read PyTorch checkpoints without executing them (v0.6.0).

`pickle.load` runs code: any global a pickle names can be imported and called. This module never
imports or calls anything a pickle names:

1. A structural pre-pass walks each pickle's opcodes without decoding arguments, simulating the
   stack with a nesting depth per object. Budgets (opcodes, depth, memo) bound memory and recursion.
   Over budget -> unverified, with the globals the bytes name.
2. CPython's own unpickler (the code torch.load runs) parses the pickle, with `find_class` replaced:
   every name is recorded by tier and an inert stand-in is returned; nothing is imported.

     interpreted  torch rebuild_tensor_v2 / rebuild_parameter, OrderedDict, torch.Size -> tensor metadata
     harmless     storage classes, dtypes, plain builtin constructors, torch.nn.modules.* ... -> not flagged
     reported     every other global; a dangerous subset (os.*, subprocess.*, eval, dunders...) listed apart

3. `read_checkpoint` runs all of this in a child process with CPU/memory limits; a crash, signal or
   timeout makes the file unverified.

Safety rule (CON decisions, v0.6.0 security reviews): a file is *verified* only if every pickle torch.load
would read was parsed to its end with no global outside the allowlist. Our own limits, an error after
any lookup (our stand-ins may differ from the real objects), an unreadable container or a crashed child
make it *unverified* (callers fail closed). Only an error before any lookup is a quiet "malformed".
"""
from __future__ import annotations

import _compat_pickle
import io
import json
import pickle
import pickletools
import re
from collections import OrderedDict
import subprocess
import sys
import tarfile
import zipfile

for _m in ("gzip", "bz2", "lzma", "resource"):  # tarfile/limits import these lazily; load them up front
    try:
        __import__(_m)
    except ImportError:
        pass
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_PICKLE_BYTES = 64 * 1024 * 1024
MAX_OPCODES = 2_000_000
MAX_MEMO = 1_000_000
MAX_NODES = 500_000
MAX_TENSORS = 100_000
MAX_DEPTH = 100
MAX_TREE = 20_000_000
CHILD_CPU_S = 60
CHILD_MEMORY = 4 * 1024 ** 3
MAX_COPIED = 1_000_000
CHILD_WALL_S = CHILD_CPU_S + 30
RSS_POLL = not sys.platform.startswith("linux")  # RLIMIT_AS is enforced only on Linux
MAX_NUMEL = 10 ** 13
MAX_DIMS = 64
MAX_KEY = 256
MAX_NAME = 1024
LEGACY_MAGIC = 0x1950A86A20F9469CFC6C

STORAGE_DTYPES = {
    "FloatStorage": "F32", "DoubleStorage": "F64", "HalfStorage": "F16", "BFloat16Storage": "BF16",
    "LongStorage": "I64", "IntStorage": "I32", "ShortStorage": "I16", "CharStorage": "I8",
    "ByteStorage": "U8", "BoolStorage": "BOOL", "ComplexFloatStorage": "C64", "ComplexDoubleStorage": "C128",
    "UntypedStorage": "U8", "QInt8Storage": "QI8", "QUInt8Storage": "QU8", "QInt32Storage": "QI32",
    "Float8_e4m3fnStorage": "F8_E4M3", "Float8_e5m2Storage": "F8_E5M2",
}
INTERPRETED = {"torch._utils._rebuild_tensor_v2", "torch._utils._rebuild_parameter",
               "torch._utils._rebuild_parameter_with_state", "collections.OrderedDict", "torch.Size"}
HARMLESS_EXACT = {
    "torch.device", "torch.storage.UntypedStorage",
    "torch._utils._rebuild_tensor", "torch._utils._rebuild_qtensor", "torch._utils._rebuild_sparse_tensor",
    "torch._utils._rebuild_device_tensor_from_numpy", "torch._utils._rebuild_meta_tensor_no_storage",
    "torch._utils._rebuild_wrapper_subclass", "torch._utils._rebuild_nested_tensor",
    "torch._tensor._rebuild_from_type_v2", "torch.nn.parameter.Parameter",
    "numpy.core.multiarray._reconstruct", "numpy._core.multiarray._reconstruct", "numpy.dtype", "numpy.ndarray",
    "numpy.core.multiarray.scalar", "numpy._core.multiarray.scalar",
    "_codecs.encode", "argparse.Namespace", "builtins.set", "builtins.frozenset", "builtins.slice",
    "builtins.complex", "builtins.bytearray",
}
TORCH_DTYPES = {"float32", "float16", "bfloat16", "float64", "int64", "int32", "int16", "int8", "uint8", "bool",
                "complex64", "complex128", "float", "half", "double", "long", "int"}
NN_SUBMODULES = {"activation", "batchnorm", "container", "conv", "dropout", "linear", "normalization",
                 "pooling", "rnn", "sparse", "transformer", "flatten", "padding", "pixelshuffle", "upsampling",
                 "instancenorm", "loss", "module"}
PY2_ALIASES = {**_compat_pickle.IMPORT_MAPPING, "commands": "subprocess"}
DANGEROUS_MODULES = {"os", "posix", "nt", "subprocess", "importlib", "runpy", "pickle", "_pickle", "marshal",
                     "shutil", "socket", "sys", "types", "code", "codeop", "ctypes", "webbrowser", "pty",
                     "multiprocessing", "asyncio", "pathlib", "tempfile", "urllib", "http", "requests", "pip",
                     "io", "_io", "operator", "functools", "dill", "cloudpickle", "joblib", "copyreg", "posixpath",
                     "ntpath", "signal", "threading", "_thread", "inspect", "platform", "zipimport", "builtins"}
DANGEROUS_BUILTINS = {"eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "delattr",
                      "globals", "locals", "vars", "input", "breakpoint", "exit", "quit", "help", "memoryview",
                      "print", "type", "object", "classmethod", "staticmethod", "super", "property"}
DANGEROUS_EXACT_PREFIXES = ("torch.load", "torch.hub", "torch.jit.load", "torch.package", "torch.serialization",
                            "torch.utils.cpp_extension", "torch.storage._load_from_bytes", "torch.ops",
                            "torch.classes", "torch._C", "numpy.load", "numpy.lib.npyio", "numpy.ctypeslib",
                            "numpy.testing")
SAFE_BUILTINS = {"set", "frozenset", "slice", "complex", "bytearray", "dict", "list", "tuple", "int", "float",
                 "str", "bool", "bytes", "range"}


def _normalise(name: str) -> str:
    mod, _, rest = name.partition(".")
    return PY2_ALIASES.get(mod, mod) + ("." + rest if rest else "")


def classify(name: str) -> str:
    """'interpreted' | 'harmless' | 'dangerous' | 'reported'. Exact rules; see the module docstring."""
    name = _normalise(name)
    parts = name.split(".")
    if any(p.startswith("__") and p.endswith("__") for p in parts):
        return "dangerous"  # dunder access (__init__, __call__, __globals__...) is a gadget
    if any(name == p or name.startswith(p + ".") for p in DANGEROUS_EXACT_PREFIXES):
        return "dangerous"
    if parts[0] == "builtins":
        if len(parts) == 2 and parts[1] in SAFE_BUILTINS:
            return "harmless"
        return "dangerous"  # any other builtin (eval, getattr, ...) and dotted builtins.eval.x
    if any(p in DANGEROUS_MODULES for p in parts):
        return "dangerous"  # also catches dotted names such as torch.os.system
    if name in INTERPRETED:
        return "interpreted"
    if name in HARMLESS_EXACT:
        return "harmless"
    if len(parts) == 2 and parts[0] == "torch" and (
            parts[1] in TORCH_DTYPES or (parts[1].endswith("Storage") and parts[1] in STORAGE_DTYPES)):
        return "harmless"
    if len(parts) == 5 and parts[:3] == ["torch", "nn", "modules"] and parts[3] in NN_SUBMODULES \
            and re.fullmatch(r"[A-Z][A-Za-z0-9_]*", parts[4]):
        return "harmless"
    return "reported"


@dataclass(slots=True)
class TensorMeta:
    dtype: str
    shape: tuple
    # v0.10.0 (forensics): where the values are. Set only when the persistent id is exactly torch's
    # ('storage', torch.<X>Storage, key, location, numel) and offset/stride are plain ints; else storage is None.
    storage: str | None = None
    snumel: int | None = None
    offset: int = 0
    stride: tuple = ()

    def __setstate__(self, state):  # BUILD on a rebuilt tensor changes nothing (re-check R2)
        pass

    @property
    def numel(self) -> int:
        n = 1
        for d in self.shape:
            n *= d
        return n


@dataclass
class CheckpointInfo:
    path: str
    format: str = "unknown"
    tensors: dict[str, TensorMeta] = field(default_factory=dict)
    unsafe_globals: list[str] = field(default_factory=list)
    dangerous_globals: list[str] = field(default_factory=list)
    harmless_globals: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    verified: bool = True        # False: something torch would read was not fully checked (fail closed)
    globals_seen: int = 0
    copied: int = 0              # elements copied by stand-ins that keep copies (re-check S2)
    is_pickle: bool = False      # at least one opcode parsed, or a torch container recognised
    malformed: bool = False      # torch.load would fail on these bytes
    # v0.10.0 completeness counts (forensics refuses a file unless rebuilt == located == reached == kept)
    rebuilt: int = 0             # _rebuild_tensor_v2 calls
    located: int = 0             # ... that returned a TensorMeta with a storage location
    reached: int = 0             # distinct TensorMeta objects _flatten reached from the root
    kept: int = 0                # distinct TensorMeta objects under a (unique, untruncated) name
    archive: str = ""            # zip prefix of data.pkl's folder
    byteorder: str | None = None  # content of <archive>/byteorder (None: no record)

    def unverify(self, why: str) -> None:
        self.verified = False
        self.warnings.append(why)

    @property
    def parameters(self) -> int:
        return sum(t.numel for t in self.tensors.values())


@dataclass(frozen=True, slots=True)
class Persistent:
    pid: Any


class _InertBase:
    """Base of every placeholder class. Accepts whatever the unpickler does with an object
    (construct, call, __setstate__, append, extend, __setitem__) and does nothing."""

    def __new__(cls, *args, **kwargs):
        return object.__new__(cls)

    def __init__(self, *args, **kwargs):
        pass

    def __call__(self, *args, **kwargs):
        return _InertBase()

    def __setstate__(self, state):
        pass

    def append(self, item):
        pass

    def extend(self, items):
        pass

    def __setitem__(self, key, value):
        pass


def _charge(info: "CheckpointInfo", n: int) -> None:
    info.copied += n
    if info.copied > MAX_COPIED:
        raise ValueError(f"copy budget ({MAX_COPIED} elements) exceeded")


def _sized(obj) -> int:
    try:
        return len(obj)
    except Exception:  # noqa: BLE001
        raise ValueError("unsized argument to a copying stand-in") from None


def _ordered_dict(info: "CheckpointInfo"):
    def make(*args, **kwargs):
        if len(args) > 1:
            raise ValueError("OrderedDict takes at most one argument")
        _charge(info, (_sized(args[0]) if args else 0) + len(kwargs))
        return OrderedDict(*args, **kwargs)
    return make


def _size_class(info: "CheckpointInfo"):
    class _Size(tuple):
        """Stands in for torch.Size (a tuple subclass, so NEWOBJ and REDUCE both work)."""
        def __new__(cls, items=()):
            n = _sized(items)
            if n > MAX_DIMS:
                raise ValueError("torch.Size with too many dimensions")
            _charge(info, n)
            return tuple.__new__(cls, items)
    return _Size


_KEY_RE = re.compile(r"[0-9A-Za-z_]{1,64}")


def _plain_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _locate(meta: "TensorMeta", pid, offset, stride) -> bool:
    """Fill meta's storage location from literal pickle values only (v0.10.0 plan review #4)."""
    if not (type(pid) is tuple and len(pid) == 5 and pid[0] == "storage" and isinstance(pid[1], type)):
        return False
    cls = getattr(pid[1], "_ml_name", "")
    if not (cls.startswith("torch.") and cls.count(".") == 1 and cls[6:] in STORAGE_DTYPES):
        return False
    key, location, numel = pid[2], pid[3], pid[4]
    if not (type(key) is str and _KEY_RE.fullmatch(key) and type(location) is str and _plain_int(numel)
            and 0 <= numel <= MAX_NUMEL and _plain_int(offset) and 0 <= offset <= MAX_NUMEL):
        return False
    if not (type(stride) in (tuple, list) and len(stride) == len(meta.shape) and all(_plain_int(x) for x in stride)):
        return False
    # a size-1 (or size-0) dimension's stride never moves the address: torch may write any value there
    # (review W3: 2**62 overflowed numpy); every other stride is bounded
    stride = tuple(0 if d <= 1 else s for d, s in zip(meta.shape, stride))
    if any(abs(s) > MAX_NUMEL for s in stride):
        return False
    meta.storage, meta.snumel, meta.offset, meta.stride = key, numel, offset, stride
    return True


def _rebuild_tensor_v2(info: "CheckpointInfo"):
    def rebuild(storage=None, offset=None, size=None, stride=None, *rest, **kw):
        info.rebuilt += 1
        try:
            if not isinstance(size, (tuple, list)) or len(size) > MAX_DIMS:
                info.warnings.append("invalid tensor shape: tensor skipped")
                return _InertBase()
            _charge(info, len(size))
            shape = tuple(size)
            if shape is None or len(shape) > MAX_DIMS or not all(
                    isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= MAX_NUMEL for d in shape):
                info.warnings.append("invalid tensor shape: tensor skipped")
                return _InertBase()
            numel = 1
            for d in shape:
                numel *= d
                if numel > MAX_NUMEL:
                    info.warnings.append("implausible tensor size: tensor skipped")
                    return _InertBase()
            pid = storage.pid if isinstance(storage, Persistent) else None
            dtype = "unknown"
            if isinstance(pid, tuple) and len(pid) >= 5 and isinstance(pid[1], type):
                dtype = STORAGE_DTYPES.get(getattr(pid[1], "_ml_name", "").rpartition(".")[2], "unknown")
            meta = TensorMeta(dtype, shape)
            try:
                if _locate(meta, pid, offset, stride):
                    info.located += 1
            except Exception:  # noqa: BLE001 — un-located: forensics refuses, scan is unaffected
                meta.storage = None
            return meta
        except ValueError:
            raise
        except Exception:  # noqa: BLE001 — never let our code be the reason parsing stops
            return _InertBase()
    return rebuild


def _first_arg(*args, **kwargs):
    return args[0] if args else _InertBase()


class _SafeUnpickler(pickle.Unpickler):
    """CPython's own unpickler (the code torch.load runs) with imports replaced by inert stand-ins."""

    def __init__(self, f, info: "CheckpointInfo"):
        super().__init__(f, encoding="latin1")
        self.info = info
        self.types: dict[str, type] = {}
        self.size_class = _size_class(info)

    def find_class(self, module, name):
        full = f"{module}.{name}"
        _record(self.info, full)
        self.info.globals_seen += 1
        norm = _normalise(full)
        if norm == "torch._utils._rebuild_tensor_v2":
            return _rebuild_tensor_v2(self.info)
        if norm in ("torch._utils._rebuild_parameter", "torch._utils._rebuild_parameter_with_state"):
            return _first_arg
        if norm == "collections.OrderedDict":
            return _ordered_dict(self.info)
        if norm == "torch.Size":
            return self.size_class
        if norm not in self.types:  # a fresh inert *class* per name, so NEWOBJ/OBJ/INST behave like real classes
            t = type(name if name.isidentifier() else "Inert", (_InertBase,), {"_ml_name": norm})
            self.types[norm] = t
        return self.types[norm]

    def persistent_load(self, pid):
        self.info.globals_seen += 1
        return Persistent(pid)


def _record(info: "CheckpointInfo", full: str) -> None:
    tier = classify(full)
    if tier == "harmless":
        info.harmless_globals.append(full)
    elif tier in ("reported", "dangerous"):
        info.unsafe_globals.append(full)
        if tier == "dangerous":
            info.dangerous_globals.append(full)


def _key(k: Any) -> str:
    """Dict keys as names. Only scalars are turned into text: str() of an aliased container can
    take exponential time (review B7)."""
    if isinstance(k, str):
        return k[:MAX_KEY]
    if isinstance(k, (int, float, bool)) or k is None:
        return str(k)[:MAX_KEY]
    if isinstance(k, (bytes, bytearray)):
        return bytes(k[:MAX_KEY]).decode("latin-1")
    return f"<{type(k).__name__}>"


def _flatten(root: Any, info: CheckpointInfo) -> None:
    """Collect tensors with dotted names; iterative, cycle-safe, budgeted."""
    stack = [("", root, 0)]
    visited: set[int] = set()
    reached: set[int] = set()
    try:
        _flatten_walk(stack, visited, reached, info)
    finally:
        info.reached += len(reached)
        info.kept += len({id(t) for t in info.tensors.values()})


def _flatten_walk(stack, visited, reached, info: CheckpointInfo) -> None:
    nodes = 0
    depth_warned = False
    while stack:
        prefix, obj, depth = stack.pop()
        nodes += 1
        if nodes > MAX_NODES:
            info.warnings.append(f"node budget ({MAX_NODES}) exhausted while walking the checkpoint")
            return
        if isinstance(obj, TensorMeta):
            reached.add(id(obj))
            if len(info.tensors) >= MAX_TENSORS:
                info.warnings.append(f"tensor limit ({MAX_TENSORS}) reached")
                return
            if (prefix or "<root>") in info.tensors:     # truncated or repeated name: forensics refuses
                info.warnings.append(f"tensor name {prefix[:80]!r} occurs twice")
            info.tensors[prefix or "<root>"] = obj
            continue
        if not isinstance(obj, (dict, list, tuple)):
            continue
        if id(obj) in visited:
            continue
        visited.add(id(obj))
        if depth >= MAX_DEPTH:
            if not depth_warned:
                info.warnings.append(f"nesting depth limit ({MAX_DEPTH}) reached")
                depth_warned = True
            continue
        items = obj.items() if isinstance(obj, dict) else enumerate(obj)
        for k, v in items:
            name = f"{prefix}.{_key(k)}" if prefix else _key(k)
            if isinstance(v, TensorMeta) and ((isinstance(k, str) and len(k) > MAX_KEY) or len(name) > MAX_NAME):
                info.warnings.append(f"tensor name truncated: {name[:80]!r}")    # forensics refuses (review W6)
            stack.append((name[:MAX_NAME], v, depth + 1))


def _bounded_member(z: zipfile.ZipFile, info_: zipfile.ZipInfo, info: CheckpointInfo) -> bytes | None:
    if info_.flag_bits & 0x1:
        info.unverify(f"{info_.filename}: encrypted zip member cannot be checked")
        return None
    out = bytearray()
    with z.open(info_) as f:
        while chunk := f.read(1 << 20):
            out += chunk
            if len(out) > MAX_PICKLE_BYTES:
                info.unverify(f"{info_.filename}: size limit ({MAX_PICKLE_BYTES} bytes) exceeded")
                return None
    return bytes(out)


_CHILD_CODE = ("import sys; sys.path.insert(0, sys.argv[1]); "
               "from modellens.detectors.pickle_safe import _child_main; _child_main(sys.argv[2])")


def _child_limits() -> None:  # first thing the child does (not preexec_fn: unsafe with threads)
    try:
        import resource
    except ImportError:  # Windows
        return
    for lim, val in ((resource.RLIMIT_CPU, CHILD_CPU_S), (resource.RLIMIT_AS, CHILD_MEMORY)):
        try:
            resource.setrlimit(lim, (val, val))
        except (ValueError, OSError):  # macOS does not enforce RLIMIT_AS; the pre-pass budgets still apply
            pass


def _child_main(path: str) -> None:
    _child_limits()
    info = read_checkpoint_here(path)
    d = {k: getattr(info, k) for k in ("path", "format", "unsafe_globals", "dangerous_globals", "harmless_globals",
                                       "warnings", "verified", "is_pickle", "malformed", "rebuilt", "located",
                                       "reached", "kept", "archive", "byteorder")}
    d["tensors"] = [[n, t.dtype, list(t.shape), t.storage, t.snumel, t.offset, list(t.stride)]
                    for n, t in info.tensors.items()]
    sys.stdout.write(json.dumps(d))


def _rss(pid: int) -> int:
    """Resident memory of a process in bytes (ps is on macOS and other Unixes); None if unreadable."""
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) * 1024
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _run_child(cmd: list[str]):
    """Run the checker. Returns (CompletedProcess or None if the memory watchdog killed it, notes).
    Raises subprocess.TimeoutExpired after CHILD_WALL_S of wall time, with the child killed."""
    import threading
    import time
    notes: list[str] = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL) as proc:
        try:
            if not RSS_POLL:
                out, err = proc.communicate(timeout=CHILD_WALL_S)
                return subprocess.CompletedProcess(cmd, proc.returncode, out, err), notes
            chunks: dict[str, bytes] = {}
            reader = threading.Thread(target=lambda: chunks.update(zip(("out", "err"), proc.communicate())),
                                      daemon=True)
            reader.start()
            deadline = time.monotonic() + CHILD_WALL_S
            while reader.is_alive():
                reader.join(0.2)
                if not reader.is_alive():
                    break
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(cmd, CHILD_WALL_S)
                rss = _rss(proc.pid)
                if rss is None and proc.poll() is None:
                    if not notes:
                        notes.append("memory limit not enforced: could not read the checker's memory use")
                elif rss is not None and rss > CHILD_MEMORY:
                    proc.kill()
                    reader.join(5)
                    return None, notes
            return subprocess.CompletedProcess(cmd, proc.returncode, chunks.get("out", b""),
                                               chunks.get("err", b"")), notes
        except subprocess.TimeoutExpired:
            proc.kill()      # Popen.__exit__ would otherwise wait for the child (re-check T1)
            proc.wait(5)
            raise


def read_checkpoint(path: str | Path) -> CheckpointInfo:
    """read_checkpoint_here in a child process (re-check R3): a crash, signal, timeout or bad output in
    the parser cannot take the scanner down; it makes the file unverified. Never raises."""
    path = Path(path)
    info = CheckpointInfo(path=str(path))
    root = str(Path(__file__).resolve().parents[2])
    try:
        r, notes = _run_child([sys.executable, "-I", "-c", _CHILD_CODE, root, str(path)])
        info.warnings += notes
        if r is None:
            info.is_pickle = True
            info.unverify(f"checker process exceeded the memory limit ({CHILD_MEMORY} bytes): file could not be checked")
            return info
        if r.returncode != 0:
            info.is_pickle = True
            info.unverify(f"checker process failed (exit {r.returncode}): file could not be checked")
            return info
        d = json.loads(r.stdout)
        tensors = d.pop("tensors")
        out = CheckpointInfo(**d)
        out.tensors = {n: TensorMeta(dt, tuple(sh), key, sn, off, tuple(st)) for n, dt, sh, key, sn, off, st in tensors}
        out.warnings += notes
        return out
    except subprocess.TimeoutExpired:
        info.is_pickle = True
        info.unverify("checker process timed out: file could not be checked")
    except Exception as exc:  # noqa: BLE001
        info.is_pickle = True
        info.unverify(f"checker process failed: {type(exc).__name__}: {str(exc)[:120]}")
    return info


def read_checkpoint_here(path: str | Path) -> CheckpointInfo:
    """The parser, in this process. Never raises: any problem becomes a warning (and, if checking was
    incomplete, verified=False). Use read_checkpoint, which isolates this in a child process."""
    path = Path(path)
    info = CheckpointInfo(path=str(path))
    try:
        size = path.stat().st_size
        if size == 0:
            info.warnings.append("empty file")
            return info
        with open(path, "rb") as fh:
            head4 = fh.read(4)
        if head4 == b"PK\x03\x04":          # torch's own test for the zip format
            info.is_pickle = True            # torch.load would try it: unreadable means unverified
            info.format = "pytorch zip"
            _read_zip(path, info)
        elif tarfile.is_tarfile(path):
            _read_tar(path, info)
        else:
            _read_stream(path, info)
            if zipfile.is_zipfile(path):     # polyglot: also check the zip reading
                extra = CheckpointInfo(path=str(path))
                _read_zip(path, extra, tensors=False)
                _merge_globals(info, extra)
                info.warnings.append("file is both a pickle stream and a zip archive (polyglot)")
    except MemoryError:
        info.unverify("memory exhausted while reading")
    except Exception as exc:  # noqa: BLE001 — corrupt zips (zlib.error, BadZipFile, CRC), OS errors, ...
        info.unverify(f"could not read: {type(exc).__name__}: {str(exc)[:120]}")
    info.unsafe_globals = sorted(set(info.unsafe_globals))
    info.dangerous_globals = sorted(set(info.dangerous_globals))
    info.harmless_globals = sorted(set(info.harmless_globals))
    return info


def _merge_globals(into: CheckpointInfo, other: CheckpointInfo) -> None:
    into.unsafe_globals += other.unsafe_globals
    into.dangerous_globals += other.dangerous_globals
    into.harmless_globals += other.harmless_globals
    into.warnings += other.warnings
    if not other.verified:
        into.verified = False
    into.is_pickle = into.is_pickle or other.is_pickle


OPCODE_BYTES = {op.code.encode("latin-1") for op in pickletools.opcodes}


def _prescan_ext(data: bytes, info: CheckpointInfo) -> None:
    """EXT1/2/4 resolve through copyreg's extension registry inside CPython; record them by code.
    Best effort (genops may stop earlier than CPython); CPython itself rejects unregistered codes."""
    try:
        for op, arg, _ in pickletools.genops(data):
            if op.name in ("EXT1", "EXT2", "EXT4"):
                info.unsafe_globals.append(f"ext:{arg}")
    except Exception:  # noqa: BLE001
        pass


_OPS = {op.code.encode("latin-1"): op for op in pickletools.opcodes}
_INPLACE = {"APPEND", "APPENDS", "SETITEM", "SETITEMS", "ADDITEMS", "BUILD"}
_PUTS = {"PUT", "BINPUT", "LONG_BINPUT"}
_GETS = {"GET", "BINGET", "LONG_BINGET"}
_STRS = {"SHORT_BINUNICODE", "BINUNICODE", "BINUNICODE8", "UNICODE", "STRING", "BINSTRING", "SHORT_BINSTRING"}


@dataclass
class _Shape:
    status: str           # "stop" (reached STOP), "incomplete" (could not walk on), "over" (budget)
    end: int
    names: list[str]
    why: str = ""


_WIDTH = {pickletools.TAKEN_FROM_ARGUMENT1: 1, pickletools.TAKEN_FROM_ARGUMENT4: 4,
          pickletools.TAKEN_FROM_ARGUMENT4U: 4, pickletools.TAKEN_FROM_ARGUMENT8U: 8}


def _skip_arg(data: bytes, pos: int, op) -> int:
    """Offset after op's argument, without decoding it; -1 if the bytes end first."""
    a = op.arg
    if a is None:
        return pos
    if a.name == "stringnl_noescape_pair" or a.n == pickletools.UP_TO_NEWLINE:
        for _ in range(2 if a.name == "stringnl_noescape_pair" else 1):
            nl = data.find(b"\n", pos)
            if nl < 0:
                return -1
            pos = nl + 1
        return pos
    if a.n >= 0:
        pos += a.n
    else:
        width = _WIDTH[a.n]
        size = int.from_bytes(data[pos:pos + width], "little", signed=a.n == pickletools.TAKEN_FROM_ARGUMENT4)
        if size < 0:
            return -1
        pos += width + size
    return pos if pos <= len(data) else -1


def _names_after(data: bytes, pos: int, names: list[str]) -> None:
    """Linear walk to the end of the bytes recording GLOBAL/INST names and STACK_GLOBAL string pairs."""
    strs: list[str] = []
    while pos < len(data):
        op = _OPS.get(data[pos:pos + 1])
        if op is None:
            pos += 1          # resynchronise byte by byte: best effort only
            continue
        start = pos + 1
        end = _skip_arg(data, start, op)
        if end < 0:
            return
        _note_name(op.name, data[start:end], names, strs)
        pos = end


def _note_name(name: str, raw: bytes, names: list[str], strs: list[str]) -> None:
    if name in ("GLOBAL", "INST"):
        parts = raw.decode("latin-1").split("\n")
        names.append(f"{parts[0]}.{parts[1]}"[:MAX_NAME])
    elif name in _STRS:
        txt = raw.decode("latin-1")
        txt = txt[{"SHORT_BINUNICODE": 1, "SHORT_BINSTRING": 1, "BINUNICODE8": 8, "BINUNICODE": 4,
                   "BINSTRING": 4}.get(name, 0):]
        strs.append(txt.strip().strip("'\"")[:MAX_NAME])
        del strs[:-2]
    elif name == "STACK_GLOBAL" and len(strs) == 2:
        names.append(f"{strs[0]}.{strs[1]}")


def _prepass(data: bytes, pos: int) -> _Shape:
    """Walk one pickle's opcodes without decoding arguments (so literals cannot be read differently
    from CPython), simulating the stack with a nesting depth per object (re-check R3). Records the
    globals the bytes name (GLOBAL/INST text; STACK_GLOBAL from the last two string literals)."""
    MARK = None
    stack: list = []          # cells: [depth, size]; size counts aliased sub-objects again; MARK = None
    memo: dict = {}
    names: list[str] = []
    strs: list[str] = []
    n = len(data)
    count = 0

    def done(status, why=""):
        if status == "over":
            _names_after(data, pos, names)
        return _Shape(status, pos, names, why)
    while True:
        if pos >= n:
            return done("incomplete", "truncated")
        op = _OPS.get(data[pos:pos + 1])
        if op is None:
            return done("incomplete", "unknown opcode")
        count += 1
        if count > MAX_OPCODES:
            return done("over", f"opcode budget ({MAX_OPCODES}) exceeded")
        pos += 1
        arg_start = pos
        pos = _skip_arg(data, pos, op)
        if pos < 0:
            return done("incomplete", "truncated argument")
        raw = data[arg_start:pos]
        name = op.name
        _note_name(name, raw, names, strs)
        # ---- stack effect
        before, after = op.stack_before, op.stack_after
        inputs = []
        if pickletools.markobject in before:
            k = before.index(pickletools.markobject)
            while stack and stack[-1] is not MARK:
                inputs.append(stack.pop())
            if not stack:
                return done("incomplete", "missing MARK")
            stack.pop()
            inputs.reverse()
            if len(stack) < k:
                return done("incomplete", "stack underflow")
            low = [stack.pop() for _ in range(k)][::-1]
            inputs = low + inputs
        else:
            if len(stack) < len(before) or any(c is MARK for c in stack[len(stack) - len(before):]):
                return done("incomplete", "stack underflow")
            inputs = stack[len(stack) - len(before):]
            del stack[len(stack) - len(before):]
        if name == "STOP":
            return done("stop")
        if name == "MARK":
            stack.append(MARK)
        elif name in _PUTS or name == "MEMOIZE":
            if not stack or stack[-1] is MARK:
                return done("incomplete", "memo of nothing")
            try:
                idx = len(memo) if name == "MEMOIZE" else (int(raw) if name == "PUT" else int.from_bytes(raw, "little"))
            except ValueError:
                return done("incomplete", "bad memo index")
            memo[idx] = stack[-1]
            if len(memo) > MAX_MEMO:
                return done("over", f"memo budget ({MAX_MEMO}) exceeded")
        elif name in _GETS:
            try:
                idx = int(raw) if name == "GET" else int.from_bytes(raw, "little")
            except ValueError:
                return done("incomplete", "bad memo index")
            if idx not in memo:
                return done("incomplete", "memo miss")
            stack.append(memo[idx])
        elif name == "DUP":
            stack.extend([inputs[0], inputs[0]])
        elif name in _INPLACE:
            target = inputs[0]
            deepest = max((c[0] for c in inputs[1:]), default=-1)
            target[0] = max(target[0], deepest + 1)
            target[1] += sum(c[1] for c in inputs[1:])
            if target[0] > MAX_DEPTH:
                return done("over", f"nesting budget ({MAX_DEPTH}) exceeded")
            if target[1] > MAX_TREE:
                return done("over", f"aliasing budget ({MAX_TREE} nodes) exceeded")
            stack.append(target)
        elif after:
            cell = [max((c[0] for c in inputs), default=-1) + 1, 1 + sum(c[1] for c in inputs)]
            if cell[0] > MAX_DEPTH:
                return done("over", f"nesting budget ({MAX_DEPTH}) exceeded")
            if cell[1] > MAX_TREE:
                return done("over", f"aliasing budget ({MAX_TREE} nodes) exceeded")
            stack.extend([cell] * len(after))


def _load(data: bytes, start: int, info: CheckpointInfo, count: int, container: bool) -> tuple[list, int]:
    """Load up to `count` consecutive pickles from data[start:]: pre-pass, then CPython's unpickler."""
    roots = []
    buf = io.BytesIO(data)
    buf.seek(start)
    for _ in range(count):
        pos = buf.tell()
        if pos >= len(data):
            break
        shape = _prepass(data, pos)
        if shape.status == "over":
            info.is_pickle = True
            for nm in shape.names:
                _record(info, nm)
            info.unverify(f"{shape.why}: not parsed; globals listed from the raw bytes")
            break
        seen_before = info.globals_seen
        try:
            roots.append(_SafeUnpickler(buf, info).load())
            info.is_pickle = True
            if shape.status != "stop" or buf.tell() != shape.end:
                info.unverify(f"structure check disagreed with the parser ({shape.why or 'end offset'})")
                for nm in shape.names:
                    _record(info, nm)
                break
        except MemoryError:
            info.unverify("memory exhausted while reading the pickle")
            break
        except RecursionError:
            info.unverify("nesting too deep to check")
            break
        except Exception as exc:  # noqa: BLE001
            msg = f"{type(exc).__name__}: {str(exc)[:120]}"
            if info.globals_seen > seen_before:
                # our stand-ins may differ from the real objects: torch.load might go on (re-check R1)
                info.is_pickle = True
                for nm in shape.names:
                    _record(info, nm)
                info.unverify(f"parse stopped after a global lookup ({msg}): rest could not be checked")
            else:
                header = data[pos:pos + 1] == b"\x80"
                if container or header or roots:
                    info.is_pickle = True
                    info.malformed = True
                    info.warnings.append(f"malformed pickle (torch.load would fail): {msg}")
            break
    return roots, buf.tell()


def _read_zip(path: Path, info: CheckpointInfo, tensors: bool = True) -> None:
    with zipfile.ZipFile(path) as z:
        entries = z.infolist()                 # includes duplicate names
        pkls = [e for e in entries if e.filename.lower().endswith(".pkl")]
        if not pkls:
            info.warnings.append("zip archive without .pkl members: not a torch checkpoint")
            if info.format == "unknown":
                info.format = "zip (no pickle)"
            return
        info.is_pickle = True
        names = [e.filename for e in entries]
        script = any("/code/" in n or n.lower().endswith("constants.pkl") for n in names)
        info.format = "torchscript" if script else "pytorch zip"
        prefix = names[0].split("/")[0] if "/" in names[0] else ""
        info.archive = prefix
        bo = [e for e in entries if e.filename == f"{prefix}/byteorder"]
        if bo and not bo[0].flag_bits & 0x1:
            info.byteorder = z.read(bo[0]).decode("latin-1") if bo[0].file_size <= 16 else "<over 16 bytes>"
        main = next((e for e in pkls if e.filename == f"{prefix}/data.pkl"), None) or \
            next((e for e in pkls if e.filename.lower().endswith("data.pkl")), None)
        for e in pkls:                          # every pickle member is checked for globals
            data = _bounded_member(z, e, info)
            if data is None:
                continue
            _prescan_ext(data, info)
            roots, _ = _load(data, 0, info, 1, container=True)
            if tensors and e is main and roots:
                _flatten(roots[0], info)


def _read_tar(path: Path, info: CheckpointInfo) -> None:
    """Pre-2018 torch checkpoints. Members are read for information, but storages/tensors interleave
    pickles with raw bytes, so the file is always unverified (fail closed)."""
    info.format = "pytorch legacy tar"
    info.is_pickle = True
    info.unverify("legacy tar checkpoint: storage members interleave pickles and raw bytes; not fully checkable")
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if m.issym() or m.islnk():
                info.warnings.append(f"tar member {m.name} is a link: not followed")
                continue
            if not m.isfile():
                continue
            if m.size > MAX_PICKLE_BYTES:
                info.warnings.append(f"tar member {m.name}: size limit exceeded")
                continue
            f = t.extractfile(m)
            data = f.read(MAX_PICKLE_BYTES) if f else b""
            _prescan_ext(data, info)
            roots, _ = _load(data, 0, info, 1, container=True)
            if m.name == "pickle" and roots:
                _flatten(roots[0], info)


def _read_stream(path: Path, info: CheckpointInfo) -> None:
    """A pickle stream (protocol 0-5, header optional). A legacy torch.save stream is five pickles;
    anything else is a plain pickle, whose first pickle torch.load would run."""
    with open(path, "rb") as f:
        head = f.read(MAX_PICKLE_BYTES + 1)
    truncated_by_us = len(head) > MAX_PICKLE_BYTES
    head = head[:MAX_PICKLE_BYTES]
    if head[:1] not in OPCODE_BYTES:
        info.format = "not a pickle"
        info.warnings.append("not a pickle: not inspected")
        return
    _prescan_ext(head, info)
    first, pos = _load(head, 0, info, 1, container=False)
    lookups_in_first = info.globals_seen > 0
    if not info.is_pickle:
        info.format = "not a pickle"
        if not info.warnings:
            info.warnings.append("not a pickle: not inspected")
        return
    if first and first[0] == LEGACY_MAGIC:
        info.format = "pytorch legacy"
        rest, _ = _load(head, pos, info, 4, container=True)   # protocol, sys_info, DATA, storage keys
        if len(rest) >= 3:
            _flatten(rest[2], info)
        if truncated_by_us and len(rest) < 4:
            info.unverify(f"size limit ({MAX_PICKLE_BYTES} bytes) reached before all pickles were read")
    else:
        info.format = "plain pickle"
        if first:
            _flatten(first[0], info)
        if lookups_in_first and first and pos < len(head):
            # the first value came through a stand-in, so it might really be the legacy magic and
            # torch.load would read four more pickles (re-check S1): read them, fail closed
            info.unverify("first pickle's value depends on a call and more data follows: "
                          "cannot tell whether torch.load would read further pickles")
            _load(head, pos, info, 4, container=True)
        if truncated_by_us and not first:
            info.unverify(f"size limit ({MAX_PICKLE_BYTES} bytes) reached")
