"""Multi-layer Polyglot & Multi-File Sandbox for contestant bots, multi-file hybrid bundles,
and AI-authored arena referees (including stateful native C++ physics/simulation engines).

Supported submission formats:
- python_single_file: AST-audited single-file Python (`python -I`, stripped env, rlimits)
- cpp_single_file: Security-audited C++17/20 compiled once via clang++/g++ with sha256 binary cache
- polyglot_bot: Accepts either Python or C++ in the same arena over the same stdio protocol
- json_config: Single JSON blueprint / parameter file
- file_bundle: Multi-file package {"files": {relpath: content}} — supports pure configs,
  multi-file C++ optimization projects, AND hybrid configs + executable bot (`bundle_schema.bot_entry`)!

Provides `SafeEngineRunner` (`ENGINE_API`) injected into custom `ArenaReferee` namespaces so
referees can:
1. Run one-shot `native_engine` binaries (`run_native`) with `output_files` & `output_binary_files`.
2. Open persistent stateful `native_engine` sessions (`open_native_session`) for zero-overhead tick stepping.
3. Run platform-brokered `native_engine` + sandboxed multi-seat bot matches (`run_native_with_bots`)
   or directly manage per-seat sandboxed bot handles (`start_seat_bot`).
4. Compile and benchmark a contestant's multi-file C++ `file_bundle` (`compile_and_run_bundle`).
5. Read read-only assets/workloads/templates from `ArenaVersion.package_files`.
"""
import ast
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path
from threading import Thread
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings

from engine.pipe_reader import TimedPipeReader, TimedPipeWriter

SAFE_BOT_IMPORTS = {
    "abc",
    "array",
    "bisect",
    "collections",
    "copy",
    "dataclasses",
    "decimal",
    "enum",
    "fractions",
    "functools",
    "hashlib",
    "heapq",
    "itertools",
    "json",
    "math",
    "operator",
    "random",
    "re",
    "statistics",
    "string",
    "struct",
    "sys",
    "time",
    "typing",
    "zlib",
}

FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "open",
    "__import__",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "dir",
    "getattr",
    "setattr",
    "delattr",
    "memoryview",
}

FORBIDDEN_DUNDERS = {
    "__subclasses__",
    "__bases__",
    "__mro__",
    "__globals__",
    "__code__",
    "__builtins__",
    "__import__",
    "__loader__",
    "__spec__",
    "__dict__",
    "__class__",
    "__closure__",
    "__func__",
    "__self__",
}

FORBIDDEN_SYS_ATTRS = {
    "modules",
    "path",
    "meta_path",
    "path_hooks",
    "audit",
    "addaudithook",
    "_getframe",
    "exc_info",
    "settrace",
    "setprofile",
}

CPP_FORBIDDEN_HEADERS = [
    "sys/socket.h",
    "netinet/in.h",
    "arpa/inet.h",
    "netdb.h",
    "dlfcn.h",
    "sys/ptrace.h",
    "unistd.h",
    "spawn.h",
    "windows.h",
    "winsock2.h",
    "sys/wait.h",
    "sys/syscall.h",
    "syscall.h",
]

CPP_FORBIDDEN_CALL_RE = re.compile(
    r"\b(system|popen|pclose|fork|vfork|execv|execve|execvp|execl|execlp|execle|dlopen|dlsym|socket|connect|bind|listen|accept|ptrace|syscall|__asm__|asm)\s*\("
)
CPP_INCLUDE_RE = re.compile(r"^\s*#\s*include\s*[<\"]([^>\"]+)[>\"]", re.MULTILINE)
ALLOWED_CXX_STDS = {"c++11", "c++14", "c++17", "c++20"}
ALLOWED_CXX_OPTS = {"-O0", "-O1", "-O2", "-O3"}
ALLOWED_CXX_EXTRA_FLAGS = {
    "-ffp-contract=off",
    "-fno-fast-math",
    "-fexcess-precision=standard",
    "-frounding-math",
    "-fno-exceptions",
    "-fno-rtti",
    "-pthread",
    "-Wall",
    "-Wextra",
    "-Wno-unused-parameter",
    "-Wno-unused-variable",
    "-Wno-sign-compare",
    "-Wno-missing-field-initializers",
}
CXX_DEFINE_FLAG_RE = re.compile(r"^-D[A-Za-z_][A-Za-z0-9_]*(=[A-Za-z0-9_.+-]+)?$")

# Well-known inactive platform/debug guards safely skipped when auditing Admin-authored third-party C++ engines
_DEAD_ENGINE_GUARD_RE = re.compile(
    r"\b(_WIN32|WIN32|_WIN64|__MINGW32__|JPH_PLATFORM_WINDOWS|JPH_PLATFORM_BLUE|"
    r"JPH_CPU_RISCV|JPH_CPU_WASM|JPH_CPU_PPC|JPH_CPU_LOONGARCH|"
    r"JPH_DUMP_BROADPHASE_TREE|JPH_EXTERNAL_PROFILE|JPH_DEBUG_RENDERER)\b"
)


def find_cxx_compiler() -> Optional[str]:
    configured = getattr(settings, "SANDBOX_CXX", "") or ""
    if configured and shutil.which(configured):
        return configured
    for cand in ("clang++", "g++", "c++"):
        found = shutil.which(cand)
        if found:
            return found
    return None


def validate_cxx_extra_flags(extra_flags: Optional[List[str]]) -> Tuple[List[str], List[str]]:
    """Validate compiler flags against strict whitelist + safe `-D<NAME>[=<VAL>]` defines.
    Returns `(accepted_flags, rejected_flags)` — never silently drops flags!
    """
    accepted: List[str] = []
    rejected: List[str] = []
    for raw in extra_flags or []:
        flag = str(raw).strip()
        if not flag:
            continue
        if flag in ALLOWED_CXX_EXTRA_FLAGS or CXX_DEFINE_FLAG_RE.match(flag):
            accepted.append(flag)
        else:
            rejected.append(flag)
    return accepted, rejected


def is_safe_rel_path(path: str) -> bool:
    if not isinstance(path, str) or not path or len(path) > 200:
        return False
    if "\x00" in path or "\\" in path or path.startswith("/") or path.startswith("~"):
        return False
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return True


def infer_bot_language(code: str, explicit_language: str = "", submission_format: str = "python_single_file") -> str:
    lang = (explicit_language or "").strip().lower()
    if lang in ("c++", "cpp", "cc", "cxx"):
        return "cpp"
    if lang in ("py", "python", "python3"):
        return "python"
    if lang == "json":
        return "json"
    if lang == "bundle":
        return "bundle"

    if submission_format == "cpp_single_file":
        return "cpp"
    if submission_format == "json_config":
        return "json"
    if submission_format == "file_bundle":
        return "bundle"
    if submission_format == "polyglot_bot":
        stripped = (code or "").lstrip()
        if "#include" in stripped or re.search(r"\bint\s+main\s*\(", stripped) or re.search(r"\busing\s+namespace\s+std\b", stripped):
            return "cpp"
        return "python"
    return "python"


def normalize_bundle_payload(code_or_files: Any) -> Tuple[Optional[Dict[str, str]], Optional[str], Optional[str]]:
    """Accept either a JSON string `{"files": {...}}` or a raw dict `{relpath: text}` / `{"files": {...}}`.
    Returns `(files_dict, canonical_json_str, error_msg)`.
    """
    obj = None
    if isinstance(code_or_files, dict):
        obj = code_or_files
    elif isinstance(code_or_files, str):
        if not code_or_files.strip():
            return None, None, "Bundle cannot be empty."
        try:
            obj = json.loads(code_or_files)
        except json.JSONDecodeError as e:
            return None, None, f"Invalid bundle JSON: {e.msg} (line {e.lineno})"
    else:
        return None, None, "Bundle must be a JSON string or files object."

    if not isinstance(obj, dict):
        return None, None, "Bundle root must be a JSON object."

    raw_files = obj.get("files") if isinstance(obj.get("files"), dict) else obj
    if not isinstance(raw_files, dict) or not raw_files:
        return None, None, "Bundle must contain a non-empty 'files' map of {path: content}."

    files: Dict[str, str] = {}
    for k, v in raw_files.items():
        if not is_safe_rel_path(k):
            return None, None, f"Invalid or unsafe relative path in bundle: '{k}'"
        if isinstance(v, (dict, list)):
            files[k] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, str):
            files[k] = v
        else:
            return None, None, f"File '{k}' content must be a string or JSON object."

    canonical = json.dumps({"files": files}, ensure_ascii=False, sort_keys=True)
    return files, canonical, None


def resolve_bundle_bot_entry(
    files: Dict[str, str],
    bundle_schema: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve an executable bot entry inside a `file_bundle` according to `manifest.bundle_schema.bot_entry`.
    Returns `(entry_path, language)` or `(None, None)`.
    """
    schema = bundle_schema or {}
    raw_entry = schema.get("bot_entry") or schema.get("bot_entries")
    if not raw_entry:
        return None, None
    candidates = [raw_entry] if isinstance(raw_entry, str) else (list(raw_entry) if isinstance(raw_entry, list) else [])
    for cand in candidates:
        c = str(cand)
        if c in files and (files[c] or "").strip():
            ext = os.path.splitext(c)[1].lower()
            if ext in (".cpp", ".cc", ".cxx", ".c"):
                return c, "cpp"
            if ext == ".py":
                return c, "python"
    return None, None


def _strip_cpp_comments(code: str) -> str:
    """Remove // and /* */ comments while preserving line count and string contents."""
    out = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), code, flags=re.DOTALL)
    out = re.sub(r"//.*?$", "", out, flags=re.MULTILINE)
    return out


def _strip_inactive_platform_ifdefs(code: str) -> str:
    """For Admin-authored third-party C++ engines (e.g. JoltPhysics), skip dead Windows/RISC-V/debug
    `#ifdef` branches when auditing on a POSIX host so dead branches never cause false-positive rejections.
    """
    if os.name == "nt":
        return code
    out_lines: List[str] = []
    # Stack entries: [skip_this_branch: bool, parent_skipping: bool]
    stack: List[List[bool]] = []
    for line in code.splitlines():
        s = line.strip()
        if s.startswith("#"):
            m_if = re.match(r"^#\s*(ifdef|ifndef|if)\b(.*)$", s)
            m_elif = re.match(r"^#\s*elif\b(.*)$", s)
            m_else = re.match(r"^#\s*else\b", s)
            m_end = re.match(r"^#\s*endif\b", s)
            parent_skip = stack[-1][0] if stack else False
            if m_if:
                kw, expr = m_if.group(1), m_if.group(2).strip()
                is_dead = False
                if kw == "ifdef" and _DEAD_ENGINE_GUARD_RE.search(expr):
                    is_dead = True
                elif kw == "if" and (expr == "0" or (_DEAD_ENGINE_GUARD_RE.search(expr) and "!" not in expr)):
                    is_dead = True
                stack.append([parent_skip or is_dead, parent_skip])
                out_lines.append("")
                continue
            elif m_elif and stack:
                expr = m_elif.group(1).strip()
                parent_skip = stack[-1][1]
                is_dead = bool(expr == "0" or (_DEAD_ENGINE_GUARD_RE.search(expr) and "!" not in expr))
                stack[-1][0] = parent_skip or is_dead
                out_lines.append("")
                continue
            elif m_else and stack:
                parent_skip = stack[-1][1]
                # Flip deadness only if this branch itself was skipped while parent wasn't
                stack[-1][0] = parent_skip
                out_lines.append("")
                continue
            elif m_end and stack:
                stack.pop()
                out_lines.append("")
                continue
        if stack and stack[-1][0]:
            out_lines.append("")
        else:
            out_lines.append(line)
    return "\n".join(out_lines)


def validate_python_code(
    code: str,
    *,
    max_bytes: int = 65536,
    allow_extra_imports: Optional[set] = None,
) -> Tuple[bool, List[str]]:
    """Static size + syntax + AST security validation for single-file Python code."""
    errors: List[str] = []
    if not isinstance(code, str) or not code.strip():
        return False, ["Code cannot be empty."]

    raw = code.encode("utf-8")
    if len(raw) > max_bytes:
        return False, [f"Code size {len(raw)} bytes exceeds limit {max_bytes} bytes."]

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, [f"Python syntax error at line {e.lineno}: {e.msg}"]

    allowed_imports = set(SAFE_BOT_IMPORTS)
    if allow_extra_imports:
        allowed_imports |= allow_extra_imports

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in allowed_imports:
                    errors.append(f"Line {node.lineno}: import '{alias.name}' is not allowed in sandbox.")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if node.level > 0 or mod not in allowed_imports:
                errors.append(f"Line {node.lineno}: import from '{node.module}' is not allowed in sandbox.")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                errors.append(f"Line {node.lineno}: builtin '{node.func.id}()' is forbidden in sandbox.")
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_DUNDERS:
                errors.append(f"Line {node.lineno}: access to '{node.attr}' is forbidden in sandbox.")
            if isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr in FORBIDDEN_SYS_ATTRS:
                errors.append(f"Line {node.lineno}: access to 'sys.{node.attr}' is forbidden in sandbox.")
        elif isinstance(node, ast.Name):
            if node.id in ("__builtins__", "__import__", "__loader__", "__spec__"):
                errors.append(f"Line {node.lineno}: reference to '{node.id}' is forbidden in sandbox.")

    return len(errors) == 0, errors


def validate_cpp_code(
    code: str,
    *,
    max_bytes: int = 131072,
    allow_file_io: bool = False,
    is_native_engine: bool = False,
) -> Tuple[bool, List[str]]:
    """Static size + header/syscall security audit for C/C++ submissions and native engines."""
    errors: List[str] = []
    if not isinstance(code, str) or not code.strip():
        return False, ["C++ code cannot be empty."]

    raw = code.encode("utf-8")
    if len(raw) > max_bytes:
        return False, [f"C++ code size {len(raw)} bytes exceeds limit {max_bytes} bytes."]

    # Strip comments first so Doxygen docs never trigger false positives
    cleaned = _strip_cpp_comments(code)
    if is_native_engine:
        cleaned = _strip_inactive_platform_ifdefs(cleaned)

    blocked_headers = list(CPP_FORBIDDEN_HEADERS)
    if not allow_file_io:
        blocked_headers.extend(["filesystem", "fstream", "fcntl.h", "dirent.h"])

    for match in CPP_INCLUDE_RE.finditer(cleaned):
        inc_raw = match.group(1).strip()
        inc = inc_raw.lower()
        if ".." in inc or inc.startswith("/"):
            errors.append(f"Unsafe #include path '{inc_raw}' is forbidden.")
            continue
        if inc in blocked_headers:
            errors.append(f"Header <{inc_raw}> is forbidden in sandbox.")

    for m in CPP_FORBIDDEN_CALL_RE.finditer(cleaned):
        errors.append(f"Forbidden C/C++ call '{m.group(1)}()' in sandbox.")

    return len(errors) == 0, errors[:12]


def validate_json_config(code: str, *, max_bytes: int = 65536) -> Tuple[bool, List[str]]:
    if not isinstance(code, str) or not code.strip():
        return False, ["Config cannot be empty."]
    raw = code.encode("utf-8")
    if len(raw) > max_bytes:
        return False, [f"Config size {len(raw)} bytes exceeds limit {max_bytes} bytes."]
    try:
        json.loads(code)
    except json.JSONDecodeError as e:
        return False, [f"Invalid JSON config: {e.msg} (line {e.lineno}, col {e.colno})"]
    return True, []


def validate_file_bundle(
    code_or_files: Any,
    *,
    max_bytes: int = 524288,
    bundle_schema: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str], Optional[str]]:
    """Validate a multi-file submission bundle (`{"files": {relpath: content}}`).
    Supports pure configs, multi-file C++ benchmarks, AND hybrid configs + `bot_entry` scripts/C++ bots.
    Returns `(ok, errors, canonical_json_str)`.
    """
    files, canonical, err = normalize_bundle_payload(code_or_files)
    if err or files is None or canonical is None:
        return False, [err or "Invalid file bundle"], None

    schema = bundle_schema or {}
    max_files = max(1, min(256, int(schema.get("max_files", 64))))
    if len(files) > max_files:
        return False, [f"Bundle contains {len(files)} files (max {max_files})."], None

    total_bytes = len(canonical.encode("utf-8"))
    if total_bytes > max_bytes:
        return False, [f"Bundle size {total_bytes} bytes exceeds limit {max_bytes} bytes."], None

    errors: List[str] = []
    for req in schema.get("required_files") or []:
        if req not in files:
            errors.append(f"Missing required bundle file '{req}'.")

    # Optional executable bot entry validation
    if (schema.get("bot_entry") or schema.get("bot_entries")) and not bool(schema.get("bot_optional", True)):
        ent_path, _ = resolve_bundle_bot_entry(files, schema)
        if not ent_path:
            errors.append(f"Missing required executable bot_entry ({schema.get('bot_entry') or schema.get('bot_entries')}).")

    # Collect local Python module names in bundle so multi-file Python bots can import siblings safely
    local_py_mods = {
        os.path.splitext(os.path.basename(p))[0]
        for p in files.keys()
        if os.path.splitext(p)[1].lower() == ".py"
    }

    allow_file_io = bool(schema.get("allow_file_io", False))
    for path, content in files.items():
        ext = os.path.splitext(path)[1].lower()
        if ext == ".json":
            ok, errs = validate_json_config(content, max_bytes=max_bytes)
            if not ok:
                errors.extend([f"{path}: {e}" for e in errs])
        elif ext in (".cpp", ".cc", ".cxx", ".c", ".hpp", ".h", ".inl"):
            ok, errs = validate_cpp_code(content, max_bytes=max_bytes, allow_file_io=allow_file_io)
            if not ok:
                errors.extend([f"{path}: {e}" for e in errs])
        elif ext == ".py":
            ok, errs = validate_python_code(content, max_bytes=max_bytes, allow_extra_imports=local_py_mods)
            if not ok:
                errors.extend([f"{path}: {e}" for e in errs])

    return len(errors) == 0, errors[:25], canonical


def validate_submission_artifact(
    code_or_files: Any,
    *,
    manifest: Optional[Dict[str, Any]] = None,
    language: str = "",
) -> Tuple[bool, List[str], str, str]:
    """Unified validator for ANY arena's `submission_format`.

    Returns: `(ok, errors, normalized_code_str, resolved_language)`
    """
    manifest = manifest or {}
    sub_fmt = manifest.get("submission_format", "python_single_file")
    limits = manifest.get("limits") or {}
    default_max = 524288 if sub_fmt == "file_bundle" else (131072 if sub_fmt in ("cpp_single_file", "polyglot_bot") else 65536)
    max_b = int(limits.get("max_code_bytes", default_max))

    if sub_fmt == "file_bundle":
        ok, errs, canonical = validate_file_bundle(
            code_or_files,
            max_bytes=max_b,
            bundle_schema=manifest.get("bundle_schema") or {},
        )
        return ok, errs, (canonical or ""), "bundle"

    code = code_or_files if isinstance(code_or_files, str) else ""
    lang = infer_bot_language(code, explicit_language=language, submission_format=sub_fmt)

    if sub_fmt == "json_config":
        ok, errs = validate_json_config(code, max_bytes=max_b)
        return ok, errs, code, "json"

    if sub_fmt == "cpp_single_file":
        ok, errs = validate_cpp_code(code, max_bytes=max_b)
        return ok, errs, code, "cpp"

    if sub_fmt == "polyglot_bot":
        accepted = manifest.get("accepted_languages") or ["python", "cpp"]
        if lang not in accepted:
            return False, [f"Language '{lang}' is not enabled for this arena (allowed: {accepted})."], code, lang
        if lang == "cpp":
            ok, errs = validate_cpp_code(code, max_bytes=max_b)
            return ok, errs, code, "cpp"
        ok, errs = validate_python_code(code, max_bytes=max_b)
        return ok, errs, code, "python"

    # Default: python_single_file
    ok, errs = validate_python_code(code, max_bytes=max_b)
    return ok, errs, code, "python"


def compile_cpp_sources(
    files: Dict[str, str],
    *,
    compile_sources: Optional[List[str]] = None,
    include_dirs: Optional[List[str]] = None,
    std: str = "c++17",
    opt: str = "-O2",
    extra_flags: Optional[List[str]] = None,
    cache_dir: Optional[Path] = None,
    output_name: Optional[str] = None,
    timeout_sec: int = 30,
) -> Tuple[bool, str, str]:
    """Compile C/C++ source files into a cached native executable.

    Key safety & correctness guarantees:
    - Strict flag validation: NEVER silently drops unsupported flags; returns a clear error instead.
    - Clean include paths: NEVER recursively adds `-I` for every leaf header subdirectory
      (which would shadow stdlib headers like `<math.h>` on case-insensitive filesystems!).
      Uses explicit `include_dirs` if declared, else package root + parent dirs of `compile_sources`.
    - Atomic rename into `cache_dir` keyed by sha256 so multi-threaded matches incur ZERO recompilation.
    Returns `(ok, binary_path, error_message)`.
    """
    cxx = find_cxx_compiler()
    if not cxx:
        return False, "", "No C++ compiler (clang++/g++) found on host."

    eff_std = std if std in ALLOWED_CXX_STDS else "c++17"
    eff_opt = opt if opt in ALLOWED_CXX_OPTS else "-O2"
    eff_extra, rejected_flags = validate_cxx_extra_flags(extra_flags)
    if rejected_flags:
        return (
            False,
            "",
            f"Unsupported or forbidden C++ compiler flag(s) in extra_flags: {rejected_flags}. "
            f"Allowed flags: {sorted(ALLOWED_CXX_EXTRA_FLAGS)} or -D<NAME>[=<VALUE>].",
        )

    for rel in files.keys():
        if not is_safe_rel_path(rel):
            return False, "", f"Unsafe source path '{rel}'."

    if compile_sources:
        srcs = [s for s in compile_sources if s in files]
    else:
        srcs = sorted(p for p in files.keys() if os.path.splitext(p)[1].lower() in (".cpp", ".cc", ".cxx", ".c"))
    if not srcs:
        return False, "", "No C/C++ source files (.cpp/.cc/.c) specified for compilation."

    # Validate explicit include_dirs if provided
    rel_includes: List[str] = []
    if include_dirs is not None:
        for inc in include_dirs:
            inc_s = str(inc).strip().rstrip("/")
            if inc_s in ("", "."):
                rel_includes.append(".")
            elif is_safe_rel_path(inc_s):
                rel_includes.append(inc_s)
            else:
                return False, "", f"Unsafe include_dir path '{inc}'."
    else:
        # Safe default: package root + immediate parent dirs of compile_sources only (never leaf subdirs!)
        inc_set = {"."}
        for s in srcs:
            parent = os.path.dirname(s)
            if parent:
                inc_set.add(parent)
        rel_includes = sorted(inc_set)

    h = hashlib.sha256()
    h.update(f"{cxx}|{eff_std}|{eff_opt}|{' '.join(eff_extra)}|{','.join(rel_includes)}|{','.join(srcs)}".encode("utf-8"))
    for k in sorted(files.keys()):
        h.update(b"\x00")
        h.update(k.encode("utf-8"))
        h.update(b"\x00")
        h.update(files[k].encode("utf-8"))
    digest = h.hexdigest()[:32]

    target_dir = Path(cache_dir or getattr(settings, "COMPILED_BOTS_DIR", Path(settings.MEDIA_ROOT) / "compiled_bots"))
    target_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and output_name:
        # Windows locks a running executable. Compile a changed engine to a
        # different path while any matches using the previous binary finish.
        stem, suffix = os.path.splitext(output_name)
        output_name = f"{stem}_{digest}{suffix}"
    bin_path = target_dir / (output_name or f"bot_{digest}.bin")
    if bin_path.exists() and os.access(bin_path, os.X_OK):
        return True, str(bin_path), ""

    tmpdir = tempfile.mkdtemp(prefix="vaa_cxx_")
    try:
        for rel, content in files.items():
            abs_f = Path(tmpdir) / rel
            abs_f.parent.mkdir(parents=True, exist_ok=True)
            abs_f.write_text(content, encoding="utf-8")

        tmp_out = Path(tmpdir) / "compiled.bin"
        cmd = [cxx, f"-std={eff_std}", eff_opt, *eff_extra, "-pipe"]
        compile_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "TMPDIR": tmpdir}
        if os.name == "nt":
            cmd.append("-static")
            compile_env.update(SystemRoot=os.environ["SystemRoot"], TMP=tmpdir, TEMP=tmpdir)
        for inc in rel_includes:
            inc_abs = tmpdir if inc == "." else str(Path(tmpdir) / inc)
            cmd.extend(["-I", inc_abs])
        cmd.extend([str(Path(tmpdir) / s) for s in srcs])
        cmd.extend(["-o", str(tmp_out), "-lm"])

        proc = subprocess.run(
            cmd,
            cwd=tmpdir,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=compile_env,
        )
        if proc.returncode != 0:
            err_tail = "\n".join((proc.stderr or proc.stdout or "Compilation failed").splitlines()[-25:])
            return False, "", f"C++ compilation error:\n{err_tail}"

        # Atomic install into cache_dir so concurrent threads never read partial binary
        staged = target_dir / f".tmp_{digest}_{os.getpid()}_{time.time_ns()}.bin"
        shutil.copy2(tmp_out, staged)
        os.chmod(staged, 0o755)
        try:
            os.replace(staged, bin_path)
        except PermissionError:
            if os.name != "nt" or not bin_path.is_file():
                raise
        finally:
            staged.unlink(missing_ok=True)
        return True, str(bin_path), ""
    except subprocess.TimeoutExpired:
        return False, "", f"C++ compilation timed out after {timeout_sec}s."
    except Exception as e:
        return False, "", f"C++ compilation error: {e}"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def compile_arena_native_engine(version) -> Tuple[bool, str, str]:
    """Compile an ArenaVersion's declared `manifest.native_engine` from `version.package_files`.

    Audits ALL C++ engine files in one pass (reporting all violations together instead of failing
    on the first file) and strips comments + dead non-host platform `#ifdef` branches.
    Returns `(ok, abs_binary_path, error_message)`.
    """
    manifest = version.manifest or {}
    ne = manifest.get("native_engine")
    if not ne or not isinstance(ne, dict):
        return True, "", ""

    pkg_files = version.package_files or {}
    sources = ne.get("sources") or []
    if not isinstance(sources, list) or not sources:
        return False, "", "manifest.native_engine.sources must be a non-empty list of source paths in package_files."

    missing = [s for s in sources if s not in pkg_files]
    if missing:
        return False, "", f"native_engine sources missing from package_files: {missing}"

    # Audit ALL engine C++ files and aggregate every violation in one pass
    all_audit_errs: List[str] = []
    for rel in sorted(pkg_files.keys()):
        content = pkg_files[rel]
        if not isinstance(content, str):
            continue
        ext = os.path.splitext(rel)[1].lower()
        if ext in (".cpp", ".cc", ".cxx", ".c", ".hpp", ".h", ".inl"):
            ok, errs = validate_cpp_code(
                content,
                max_bytes=2 * 1024 * 1024,
                allow_file_io=True,
                is_native_engine=True,
            )
            if not ok:
                for e in errs:
                    all_audit_errs.append(f"{rel}: {e}")
    if all_audit_errs:
        summary = "\n".join(all_audit_errs[:40])
        if len(all_audit_errs) > 40:
            summary += f"\n... and {len(all_audit_errs) - 40} more audit error(s)"
        return False, "", f"native_engine security audit failed ({len(all_audit_errs)} issue(s)):\n{summary}"

    eng_dir = Path(getattr(settings, "ARENA_ENGINES_DIR", Path(settings.MEDIA_ROOT) / "arena_engines")) / f"v{version.pk}"
    out_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(ne.get("output_name") or "engine.bin"))[:48]
    raw_extra = ne.get("extra_flags") or ne.get("cxxflags") or []
    raw_inc = ne.get("include_dirs")
    compile_timeout = max(10, min(120, int(ne.get("compile_timeout_sec", 90))))
    return compile_cpp_sources(
        {k: v for k, v in pkg_files.items() if isinstance(v, str)},
        compile_sources=sources,
        include_dirs=raw_inc if isinstance(raw_inc, list) else None,
        std=str(ne.get("std") or "c++17"),
        opt=str(ne.get("opt") or "-O2"),
        extra_flags=raw_extra if isinstance(raw_extra, list) else [],
        cache_dir=eng_dir,
        output_name=out_name,
        timeout_sec=compile_timeout,
    )


def _apply_posix_rlimits(cpu_sec: int = 15, nofile: int = 64):
    if os.name != "posix":
        return None

    def _fn():
        try:
            import resource as _res

            _res.setrlimit(_res.RLIMIT_CPU, (cpu_sec, cpu_sec))
            _res.setrlimit(_res.RLIMIT_NOFILE, (nofile, nofile))
        except Exception:
            pass

    return _fn


_BOOTSTRAP_SCRIPT = textwrap.dedent(
    """
    import builtins as _b
    import os as _os
    import sys as _sys

    try:
        import resource as _res
        _res.setrlimit(_res.RLIMIT_CPU, ({cpu_sec}, {cpu_sec}))
        _res.setrlimit(_res.RLIMIT_NOFILE, (48, 48))
    except Exception:
        pass

    _ALLOWED = {allowed_imports!r}
    _LOCAL_MODS = {local_mods!r}
    _BOT_DIR = _os.path.dirname(_os.path.abspath(_sys.argv[1]))
    if _LOCAL_MODS and _BOT_DIR not in _sys.path:
        _sys.path.insert(0, _BOT_DIR)

    _orig_import = _b.__import__

    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".")[0]
        if level != 0 or (root not in _ALLOWED and root not in _LOCAL_MODS):
            raise ImportError(f"Sandbox blocked import: {{name}}")
        return _orig_import(name, globals, locals, fromlist, level)

    _safe_builtins = {{}}
    for _k in dir(_b):
        if _k in ("open", "eval", "exec", "compile", "breakpoint", "__import__", "memoryview", "help", "copyright", "credits", "license"):
            continue
        _safe_builtins[_k] = getattr(_b, _k)
    _safe_builtins["__import__"] = _safe_import

    _code_path = _sys.argv[1]
    with _b.open(_code_path, "r", encoding="utf-8") as _f:
        _src = _f.read()

    _globals = {{"__name__": "__main__", "__builtins__": _safe_builtins}}
    _b.exec(_b.compile(_src, "bot.py", "exec"), _globals)
    """
).strip()


class BotProcess:
    """Manages one sandboxed Python OR compiled C++ bot child process communicating over stdin/stdout.
    Supports both single-file bots and executable entries inside multi-file `file_bundle` submissions.
    """

    def __init__(
        self,
        code: str,
        *,
        language: str = "python",
        bundle_files: Optional[Dict[str, str]] = None,
        bot_entry: str = "",
        cpp_sdk: Optional[Dict[str, Any]] = None,
        package_files: Optional[Dict[str, str]] = None,
        max_memory_mb: int = 128,
        max_cpu_sec: int = 30,
        step_timeout_ms: int = 150,
        first_step_timeout_ms: int = 1500,
    ):
        self.code = code
        self.language = language or "python"
        self.bundle_files = dict(bundle_files or {})
        self.bot_entry = bot_entry
        self.cpp_sdk = cpp_sdk or {}
        self.package_files = package_files or {}
        self.max_memory_mb = max_memory_mb
        self.max_cpu_sec = max(5, min(120, int(max_cpu_sec or 30)))
        self.step_timeout_ms = step_timeout_ms
        self.first_step_timeout_ms = first_step_timeout_ms
        self.tmpdir: Optional[str] = None
        self.proc: Optional[subprocess.Popen] = None
        self.stdout_reader: Optional[TimedPipeReader] = None
        self.stdin_writer: Optional[TimedPipeWriter] = None
        self.stderr_thread: Optional[Thread] = None
        self.alive = False
        self.buf = b""
        self._stderr_buffer = b""
        self.timeouts = 0
        self.crashed = False
        self.error_reason = ""
        self.step_count = 0

    def start(self) -> bool:
        self.tmpdir = tempfile.mkdtemp(prefix="vaa_bot_")
        clean_env = {
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": "C.UTF-8",
        }
        if os.name == "nt":
            clean_env["SystemRoot"] = os.environ["SystemRoot"]
        preexec = None

        if self.language == "cpp":
            bot_fname = self.bot_entry or str(self.cpp_sdk.get("bot_filename") or "bot.cpp")
            if not is_safe_rel_path(bot_fname):
                bot_fname = "bot.cpp"
            files_map: Dict[str, str] = {}
            if self.bundle_files:
                for rel, content in self.bundle_files.items():
                    if is_safe_rel_path(rel) and os.path.splitext(rel)[1].lower() in (".cpp", ".cc", ".cxx", ".c", ".hpp", ".h", ".inl"):
                        files_map[rel] = content
            if bot_fname not in files_map and self.code:
                files_map[bot_fname] = self.code
            for sdk_path in self.cpp_sdk.get("files") or []:
                if sdk_path in self.package_files and is_safe_rel_path(sdk_path):
                    files_map[sdk_path] = self.package_files[sdk_path]

            if self.cpp_sdk.get("compile_sources"):
                compile_srcs = list(self.cpp_sdk["compile_sources"])
            elif self.bundle_files:
                # Compile entry file plus any additional .cpp/.c sources in the bundle
                extra_srcs = [
                    p for p in sorted(files_map.keys())
                    if p != bot_fname and p not in (self.cpp_sdk.get("files") or [])
                    and os.path.splitext(p)[1].lower() in (".cpp", ".cc", ".cxx", ".c")
                ]
                compile_srcs = [bot_fname] + extra_srcs
            else:
                compile_srcs = [bot_fname]

            raw_extra = self.cpp_sdk.get("extra_flags")
            extra_flags = list(raw_extra) if isinstance(raw_extra, list) else ["-ffp-contract=off"]
            raw_inc = self.cpp_sdk.get("include_dirs")

            ok_c, bin_path, comp_err = compile_cpp_sources(
                files_map,
                compile_sources=compile_srcs,
                include_dirs=raw_inc if isinstance(raw_inc, list) else None,
                std=str(self.cpp_sdk.get("std") or "c++17"),
                opt=str(self.cpp_sdk.get("opt") or "-O2"),
                extra_flags=extra_flags,
            )
            if not ok_c:
                self.crashed = True
                self.error_reason = comp_err
                self.close()
                return False
            cmd = [bin_path]
            preexec = _apply_posix_rlimits(self.max_cpu_sec, 48)
        else:
            local_mods: set = set()
            if self.bundle_files:
                for rel, content in self.bundle_files.items():
                    if is_safe_rel_path(rel) and os.path.splitext(rel)[1].lower() == ".py":
                        dst = Path(self.tmpdir) / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_text(content, encoding="utf-8")
                        local_mods.add(os.path.splitext(os.path.basename(rel))[0])
            entry_rel = self.bot_entry if (self.bot_entry and self.bundle_files and self.bot_entry in self.bundle_files) else "bot.py"
            bot_path = os.path.join(self.tmpdir, entry_rel)
            if not os.path.isfile(bot_path):
                Path(bot_path).parent.mkdir(parents=True, exist_ok=True)
                with open(bot_path, "w", encoding="utf-8") as f:
                    f.write(self.code)
            boot_path = os.path.join(self.tmpdir, "__vaa_boot__.py")
            with open(boot_path, "w", encoding="utf-8") as f:
                f.write(
                    _BOOTSTRAP_SCRIPT.format(
                        allowed_imports=SAFE_BOT_IMPORTS,
                        local_mods=local_mods,
                        cpu_sec=self.max_cpu_sec,
                    )
                )

            backend = getattr(settings, "SANDBOX_BACKEND", "subprocess")
            if backend == "docker":
                image = getattr(settings, "SANDBOX_DOCKER_IMAGE", "python:3.11-alpine")
                cmd = [
                    "docker",
                    "run",
                    "--rm",
                    "-i",
                    "--network=none",
                    "--read-only",
                    f"--memory={self.max_memory_mb}m",
                    "--cpus=0.5",
                    "--pids-limit=16",
                    "-v",
                    f"{self.tmpdir}:/sandbox:ro",
                    image,
                    "python3",
                    "-I",
                    "-u",
                    "/sandbox/__vaa_boot__.py",
                    f"/sandbox/{entry_rel}",
                ]
            else:
                py_bin = getattr(settings, "SANDBOX_PYTHON", "python3")
                cmd = [py_bin, "-I", "-X", "utf8", "-u", boot_path, bot_path]

        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=clean_env,
                cwd=self.tmpdir,
                bufsize=0,
                preexec_fn=preexec,
            )
            assert self.proc.stdin is not None and self.proc.stdout is not None and self.proc.stderr is not None
            self.stdout_reader = TimedPipeReader(self.proc.stdout)
            self.stdin_writer = TimedPipeWriter(self.proc.stdin)
            stderr_thread = Thread(target=self._drain_stderr, args=(self.proc.stderr.fileno(),),
                                        daemon=True, name="bot-stderr")
            stderr_thread.start()
            self.stderr_thread = stderr_thread
            self.alive = True
            return True
        except Exception as e:
            self.crashed = True
            self.error_reason = f"Failed to start bot: {e}"
            self.close()
            return False

    def _drain_stderr(self, fd: int):
        try:
            while chunk := os.read(fd, 4096):
                self._stderr_buffer = (self._stderr_buffer + chunk)[-8192:]
        except OSError:
            pass

    @property
    def stderr_tail(self) -> List[str]:
        return self._stderr_buffer.decode("utf-8", errors="replace").strip().splitlines()[-10:]

    def send(self, payload: str) -> bool:
        if not self.alive or self.stdin_writer is None:
            return False
        timeout = self.first_step_timeout_ms if self.step_count == 0 else self.step_timeout_ms
        try:
            self.stdin_writer.write(payload.encode("utf-8"), timeout / 1000.0)
            return True
        except TimeoutError:
            self.timeouts += 1
            self._mark_crashed("Bot stopped reading stdin")
            self.close()
            return False
        except OSError:
            self._mark_crashed("Bot closed stdin / crashed")
            return False

    def read_line(self, timeout_ms: Optional[int] = None) -> Tuple[Optional[str], bool]:
        """Read one non-empty line within timeout_ms. Returns `(line_or_None, timed_out)`."""
        if not self.alive or self.stdout_reader is None:
            return None, False

        if timeout_ms is None:
            timeout_ms = self.first_step_timeout_ms if self.step_count == 0 else self.step_timeout_ms
        self.step_count += 1

        deadline = time.monotonic() + (timeout_ms / 1000.0)

        while True:
            while b"\n" in self.buf:
                line_bytes, self.buf = self.buf.split(b"\n", 1)
                text = line_bytes.decode("utf-8", errors="replace").strip()
                if text:
                    return text, False

            if len(self.buf) > 131072:
                self._mark_crashed("Stdout line exceeded 128KB without newline")
                return None, False

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.timeouts += 1
                return None, True

            chunk = self.stdout_reader.read(8192, remaining)
            if chunk is None:
                self.timeouts += 1
                return None, True

            if not chunk:
                self._mark_crashed("Bot exited unexpectedly (EOF)")
                return None, False
            self.buf += chunk

    def read_until(
        self,
        end_marker: str = "END",
        timeout_ms: Optional[int] = None,
        max_bytes: int = 131072,
    ) -> Tuple[Optional[str], bool]:
        """Read multi-line response until a line equals `end_marker` (excluded from returned text).
        Returns `(joined_lines_or_None, timed_out)`.
        """
        if not self.alive or self.stdout_reader is None:
            return None, False

        if timeout_ms is None:
            timeout_ms = self.first_step_timeout_ms if self.step_count == 0 else self.step_timeout_ms
        self.step_count += 1

        deadline = time.monotonic() + (timeout_ms / 1000.0)
        collected: List[str] = []
        total_bytes = 0
        marker = str(end_marker)

        while True:
            while b"\n" in self.buf:
                line_bytes, self.buf = self.buf.split(b"\n", 1)
                text = line_bytes.decode("utf-8", errors="replace").rstrip("\r")
                if text.strip() == marker:
                    return "\n".join(collected), False
                total_bytes += len(line_bytes) + 1
                if total_bytes > max_bytes:
                    self._mark_crashed(f"Multi-line response exceeded {max_bytes} bytes before '{marker}'")
                    return None, False
                collected.append(text)

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.timeouts += 1
                return None, True

            chunk = self.stdout_reader.read(8192, remaining)
            if chunk is None:
                self.timeouts += 1
                return None, True

            if not chunk:
                self._mark_crashed("Bot exited unexpectedly (EOF)")
                return None, False
            self.buf += chunk

    def _mark_crashed(self, reason: str):
        self.alive = False
        self.crashed = True
        if self.proc and self.proc.poll() is not None and self.stderr_thread is not None:
            self.stderr_thread.join(timeout=0.05)
        tail = self.stderr_tail
        self.error_reason = f"{reason}: {tail[-1]}" if tail else reason

    def close(self):
        self.alive = False
        if self.stdout_reader is not None:
            try:
                self.stdout_reader.close()
            except Exception:
                pass
            self.stdout_reader = None
        if self.proc:
            try:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=0.3)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                        self.proc.wait(timeout=0.3)
            except Exception:
                pass
            if self.stdin_writer is not None:
                self.stdin_writer.close()
                self.stdin_writer = None
            if self.stderr_thread is not None:
                self.stderr_thread.join(timeout=0.3)
                self.stderr_thread = None
            for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            self.proc = None
        if self.tmpdir:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
            self.tmpdir = None


class BotHandle:
    """Safe, restricted proxy around a sandboxed `BotProcess` exposed to custom `ArenaReferee` code."""

    def __init__(self, seat: int, proc: BotProcess):
        self.seat = seat
        self._proc = proc

    @property
    def alive(self) -> bool:
        return self._proc.alive

    @property
    def crashed(self) -> bool:
        return self._proc.crashed

    @property
    def timeouts(self) -> int:
        return self._proc.timeouts

    @property
    def error_reason(self) -> str:
        return self._proc.error_reason

    def send(self, payload: str) -> bool:
        return self._proc.send(str(payload))

    def read_line(self, timeout_ms: Optional[int] = None) -> Tuple[Optional[str], bool]:
        return self._proc.read_line(timeout_ms=timeout_ms)

    def read_until(
        self,
        end_marker: str = "END",
        timeout_ms: Optional[int] = None,
        max_bytes: int = 131072,
    ) -> Tuple[Optional[str], bool]:
        return self._proc.read_until(end_marker=end_marker, timeout_ms=timeout_ms, max_bytes=max_bytes)

    def close(self) -> None:
        self._proc.close()


class NativeSession:
    """Persistent stateful session for an arena's compiled `native_engine` binary.
    Keeps physics/simulation worlds alive in RAM across all match ticks with sub-millisecond pipe I/O.
    """

    def __init__(
        self,
        binary_path: str,
        *,
        args: Optional[List[str]] = None,
        extra_files: Optional[Dict[str, str]] = None,
        timeout_sec: float = 60.0,
    ):
        self._binary_path = binary_path
        self._args = [str(a)[:160] for a in (args or [])[:24]]
        self._extra_files = dict(extra_files or {})
        self._timeout_sec = max(1.0, min(float(timeout_sec), 180.0))
        self._tmpdir: Optional[str] = None
        self._proc: Optional[subprocess.Popen] = None
        self._stdout_reader: Optional[TimedPipeReader] = None
        self._buf = b""
        self._t0 = 0.0
        self.alive = False
        self.returncode: Optional[int] = None
        self.stderr_text = ""

    def start(self) -> bool:
        self._tmpdir = tempfile.mkdtemp(prefix="vaa_nsess_")
        self._t0 = time.monotonic()
        try:
            for rel, content in self._extra_files.items():
                if is_safe_rel_path(rel):
                    p = Path(self._tmpdir) / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(str(content), encoding="utf-8")
            self._proc = subprocess.Popen(
                [self._binary_path] + self._args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self._tmpdir,
                env={"LANG": "C.UTF-8"},
                bufsize=0,
                preexec_fn=_apply_posix_rlimits(int(self._timeout_sec) + 5, 64),
            )
            assert self._proc.stdout is not None
            self._stdout_reader = TimedPipeReader(self._proc.stdout)
            self.alive = True
            return True
        except Exception as e:
            self.stderr_text = str(e)
            self.close()
            return False

    def send(self, text: str) -> bool:
        if not self.alive or not self._proc or not self._proc.stdin:
            return False
        try:
            self._proc.stdin.write(str(text).encode("utf-8"))
            self._proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            self.alive = False
            return False

    def close_stdin(self) -> None:
        if self._proc and self._proc.stdin:
            try:
                self._proc.stdin.close()
            except Exception:
                pass

    def _read_raw_line(self, timeout_ms: int = 5000) -> Tuple[Optional[str], bool]:
        """Read next raw line (preserving empty lines, stripping trailing \\r\\n). Returns `(line_or_None, timed_out)`."""
        if self._stdout_reader is None:
            return None, False

        deadline = time.monotonic() + max(0.01, timeout_ms / 1000.0)

        while True:
            if b"\n" in self._buf:
                line_bytes, self._buf = self._buf.split(b"\n", 1)
                return line_bytes.decode("utf-8", errors="replace").rstrip("\r"), False

            if len(self._buf) > 4 * 1024 * 1024:
                self.alive = False
                return None, False

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, True

            chunk = self._stdout_reader.read(16384, remaining)
            if chunk is None:
                return None, True
            if not chunk:
                self.alive = False
                if self._buf:
                    tail = self._buf.decode("utf-8", errors="replace").rstrip("\r")
                    self._buf = b""
                    return tail, False
                return None, False
            self._buf += chunk

    def read_line(self, timeout_ms: int = 5000) -> Tuple[Optional[str], bool]:
        return self._read_raw_line(timeout_ms=timeout_ms)

    def read_until(
        self,
        end_marker: str = "END",
        timeout_ms: int = 5000,
        max_bytes: int = 4 * 1024 * 1024,
    ) -> Tuple[Optional[str], bool]:
        lines: List[str] = []
        total = 0
        deadline = time.monotonic() + max(0.01, timeout_ms / 1000.0)
        marker = str(end_marker)
        while True:
            rem_ms = max(1, int((deadline - time.monotonic()) * 1000.0))
            ln, timed_out = self._read_raw_line(timeout_ms=rem_ms)
            if timed_out:
                return None, True
            if ln is None:
                return ("\n".join(lines) if lines else None), False
            if ln.strip() == marker:
                return "\n".join(lines), False
            total += len(ln) + 1
            if total > max_bytes:
                return None, False
            lines.append(ln)

    def wait(self, timeout_sec: float = 10.0) -> Dict[str, Any]:
        if self._proc:
            try:
                self.returncode = self._proc.wait(timeout=max(0.1, min(float(timeout_sec), 60.0)))
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self.returncode = self._proc.wait(timeout=1.0)
            self.alive = False
            if self._proc.stderr:
                try:
                    self.stderr_text = self._proc.stderr.read().decode("utf-8", errors="replace")[:262144]
                except Exception:
                    pass
        return {
            "ok": self.returncode == 0,
            "returncode": self.returncode if self.returncode is not None else -1,
            "stderr": self.stderr_text,
            "elapsed_ms": round((time.monotonic() - self._t0) * 1000.0, 2) if self._t0 else 0.0,
        }

    def read_output_file(self, rel_path: str, *, binary_b64: bool = False) -> Optional[str]:
        if not self._tmpdir or not is_safe_rel_path(rel_path):
            return None
        fp = Path(self._tmpdir) / rel_path
        if not fp.is_file():
            return None
        if binary_b64:
            raw = fp.read_bytes()[: 12 * 1024 * 1024]
            return base64.b64encode(raw).decode("ascii")
        return fp.read_text(encoding="utf-8", errors="replace")[: 8 * 1024 * 1024]

    def close(self) -> None:
        self.alive = False
        if self._stdout_reader is not None:
            try:
                self._stdout_reader.close()
            except Exception:
                pass
            self._stdout_reader = None
        if self._proc:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except Exception:
                pass
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(timeout=0.4)
                    except subprocess.TimeoutExpired:
                        self._proc.kill()
                        self._proc.wait(timeout=0.4)
                self.returncode = self._proc.returncode
                if self._proc.stderr and not self.stderr_text:
                    self.stderr_text = self._proc.stderr.read().decode("utf-8", errors="replace")[:262144]
            except Exception:
                pass
            for pipe in (self._proc.stdout, self._proc.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            self._proc = None
        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None


class SafeEngineRunner:
    """Controlled helper injected as `ENGINE_API` into custom `ArenaReferee` namespaces.

    Allows an arena referee to:
    1. Run its pre-compiled `native_engine` binary one-shot (`run_native`) or persistently (`open_native_session`).
    2. Run platform-brokered `native_engine` + sandboxed multi-seat bots (`run_native_with_bots`)
       or directly drive per-seat sandboxed bot handles (`start_seat_bot`).
    3. Compile and benchmark a contestant's multi-file C++ `file_bundle` (`compile_and_run_bundle`).
    4. Read read-only assets/workloads/templates from `ArenaVersion.package_files`.
    Never exposes arbitrary host shell execution or filesystem access.
    """

    def __init__(
        self,
        *,
        native_engine_path: str = "",
        package_files: Optional[Dict[str, str]] = None,
        manifest: Optional[Dict[str, Any]] = None,
        participants: Optional[List[Dict[str, Any]]] = None,
    ):
        self._native_engine_path = native_engine_path
        self._package_files = dict(package_files or {})
        self._manifest = dict(manifest or {})
        self._participants = list(participants or [])
        self._active_sessions: List[NativeSession] = []
        self._seat_bots: Dict[int, BotProcess] = {}
        self._seat_bot_errors: Dict[int, Dict[str, Any]] = {}

    def get_package_file(self, rel_path: str) -> Optional[str]:
        return self._package_files.get(rel_path)

    def list_package_files(self) -> List[str]:
        return sorted(self._package_files.keys())

    def _build_seat_bot_process(
        self,
        seat: int,
        *,
        step_timeout_ms: Optional[int] = None,
        first_step_timeout_ms: Optional[int] = None,
        max_cpu_sec: Optional[int] = None,
    ) -> Tuple[Optional[BotProcess], str]:
        if seat < 0 or seat >= len(self._participants):
            return None, f"Invalid seat {seat}"
        p = self._participants[seat]
        sub_fmt = self._manifest.get("submission_format", "python_single_file")
        limits = self._manifest.get("limits") or {}
        eff_step_ms = int(step_timeout_ms if step_timeout_ms is not None else limits.get("step_timeout_ms", 150))
        eff_first_ms = int(first_step_timeout_ms if first_step_timeout_ms is not None else limits.get("first_step_timeout_ms", 1500))
        eff_mem = int(limits.get("max_memory_mb", 128))
        eff_cpu = int(max_cpu_sec if max_cpu_sec is not None else limits.get("max_cpu_sec", 30))

        if sub_fmt == "file_bundle":
            files, _, err = normalize_bundle_payload(p.get("code", ""))
            if err or not files:
                return None, err or "Invalid bundle"
            schema = self._manifest.get("bundle_schema") or {}
            entry_path, lang = resolve_bundle_bot_entry(files, schema)
            if not entry_path or not lang:
                # Optional bot omitted cleanly (not an error!)
                return None, ""
            bp = BotProcess(
                files.get(entry_path, ""),
                language=lang,
                bundle_files=files,
                bot_entry=entry_path,
                cpp_sdk=self._manifest.get("cpp_sdk") or {},
                package_files=self._package_files,
                max_memory_mb=eff_mem,
                max_cpu_sec=eff_cpu,
                step_timeout_ms=eff_step_ms,
                first_step_timeout_ms=eff_first_ms,
            )
            return bp, ""

        ok, errs, norm_code, lang = validate_submission_artifact(
            p.get("code", ""),
            manifest=self._manifest,
            language=p.get("language") or "",
        )
        if not ok:
            return None, "; ".join(errs)
        if lang not in ("python", "cpp"):
            return None, ""
        bp = BotProcess(
            norm_code,
            language=lang,
            cpp_sdk=self._manifest.get("cpp_sdk") or {},
            package_files=self._package_files,
            max_memory_mb=eff_mem,
            max_cpu_sec=eff_cpu,
            step_timeout_ms=eff_step_ms,
            first_step_timeout_ms=eff_first_ms,
        )
        return bp, ""

    def start_seat_bot(
        self,
        seat: int,
        *,
        step_timeout_ms: Optional[int] = None,
        first_step_timeout_ms: Optional[int] = None,
        max_cpu_sec: Optional[int] = None,
    ) -> Optional[BotHandle]:
        """Start (or return already running) sandboxed BotHandle for `seat`.
        Returns `None` if `seat` intentionally has no executable bot (e.g. optional `bot_entry` omitted).
        If compilation or startup fails, records the diagnostic error and returns a crashed BotHandle.
        """
        seat = int(seat)
        existing = self._seat_bots.get(seat)
        if existing is not None:
            return BotHandle(seat, existing)

        bp, err = self._build_seat_bot_process(
            seat,
            step_timeout_ms=step_timeout_ms,
            first_step_timeout_ms=first_step_timeout_ms,
            max_cpu_sec=max_cpu_sec,
        )
        if bp is None:
            if err:
                self._seat_bot_errors[seat] = {"crashed": True, "error": err, "timeouts": 0, "stderr": []}
            return None
        if not bp.start():
            self._seat_bot_errors[seat] = {
                "crashed": True,
                "error": bp.error_reason,
                "timeouts": bp.timeouts,
                "stderr": list(bp.stderr_tail),
            }
        self._seat_bots[seat] = bp
        return BotHandle(seat, bp)

    def seat_has_bot(self, seat: int) -> bool:
        seat = int(seat)
        if seat < 0 or seat >= len(self._participants):
            return False
        sub_fmt = self._manifest.get("submission_format", "python_single_file")
        if sub_fmt == "file_bundle":
            files, _, _ = normalize_bundle_payload(self._participants[seat].get("code", ""))
            if not files:
                return False
            entry_path, _ = resolve_bundle_bot_entry(files, self._manifest.get("bundle_schema") or {})
            return bool(entry_path)
        return sub_fmt in ("python_single_file", "cpp_single_file", "polyglot_bot")

    def collect_bot_diagnostics(self) -> Dict[int, Dict[str, Any]]:
        out: Dict[int, Dict[str, Any]] = {k: dict(v) for k, v in self._seat_bot_errors.items()}
        for seat, bp in self._seat_bots.items():
            prev = out.get(seat) or {}
            out[seat] = {
                "crashed": bool(bp.crashed or prev.get("crashed")),
                "error": bp.error_reason or prev.get("error", ""),
                "timeouts": max(bp.timeouts, int(prev.get("timeouts", 0))),
                "stderr": list(bp.stderr_tail or prev.get("stderr") or []),
            }
        return out

    def open_native_session(
        self,
        *,
        args: Optional[List[str]] = None,
        extra_files: Optional[Dict[str, str]] = None,
        timeout_sec: float = 60.0,
    ) -> Optional[NativeSession]:
        """Launch a persistent stateful session of this arena's compiled `native_engine`."""
        if not self._native_engine_path or not os.path.isfile(self._native_engine_path):
            return None
        sess = NativeSession(
            self._native_engine_path,
            args=args,
            extra_files=extra_files,
            timeout_sec=timeout_sec,
        )
        if not sess.start():
            return None
        self._active_sessions.append(sess)
        return sess

    def run_native(
        self,
        stdin_text: str = "",
        *,
        args: Optional[List[str]] = None,
        extra_files: Optional[Dict[str, str]] = None,
        output_files: Optional[List[str]] = None,
        output_binary_files: Optional[List[str]] = None,
        timeout_sec: float = 15.0,
    ) -> Dict[str, Any]:
        if not self._native_engine_path or not os.path.isfile(self._native_engine_path):
            return {
                "ok": False,
                "error": "No compiled native_engine binary available for this arena.",
                "stdout": "",
                "stderr": "",
                "output_files": {},
                "output_binary_files": {},
                "returncode": -1,
                "elapsed_ms": 0,
            }
        return self._exec_binary(
            self._native_engine_path,
            stdin_text=stdin_text,
            args=args,
            extra_files=extra_files,
            output_files=output_files,
            output_binary_files=output_binary_files,
            timeout_sec=timeout_sec,
        )

    def run_native_with_bots(
        self,
        *,
        args: Optional[List[str]] = None,
        extra_files: Optional[Dict[str, str]] = None,
        output_files: Optional[List[str]] = None,
        output_binary_files: Optional[List[str]] = None,
        seat_bots: Optional[List[int]] = None,
        bot_end_marker: Optional[str] = None,
        bot_step_timeout_ms: Optional[int] = None,
        bot_first_step_timeout_ms: Optional[int] = None,
        max_bot_timeouts: int = 20,
        timeout_sec: float = 60.0,
    ) -> Dict[str, Any]:
        """Run the arena's `native_engine` while the platform broker safely manages 1..N sandboxed
        contestant BotProcesses over a clean framed stdio protocol:

        Engine -> Broker commands on stdout:
          - `@@BOT_SEND <seat> <nlines>` followed by `<nlines>` lines (one-way send to bot)
          - `@@BOT_REQ <seat> <nlines>` followed by `<nlines>` lines -> Broker replies on engine stdin:
              `@@BOT_RES <seat> <OK|TIMEOUT|DEAD> <reply_nlines>\\n<reply lines>\\n`
          - `@@BOT_REQ_ALL <count>` followed by `<count>` blocks of `<seat> <nlines>\\n<lines...>`
            (broadcasts to all seats first so bots compute in parallel, then replies with `<count>` `@@BOT_RES` blocks!)
          - Any other stdout line is collected normally in `result["stdout"]`.
        """
        if not self._native_engine_path or not os.path.isfile(self._native_engine_path):
            return {
                "ok": False,
                "error": "No compiled native_engine binary available for this arena.",
                "stdout": "",
                "stderr": "",
                "output_files": {},
                "output_binary_files": {},
                "bot_diagnostics": {},
                "returncode": -1,
                "elapsed_ms": 0,
            }

        t0 = time.monotonic()
        eff_timeout = max(1.0, min(float(timeout_sec), 180.0))
        deadline = t0 + eff_timeout
        target_seats = list(range(len(self._participants))) if seat_bots is None else [int(s) for s in seat_bots]

        # Start all requested seat bots up front (in isolated sandboxes!)
        bots: Dict[int, Optional[BotHandle]] = {}
        for s in target_seats:
            bots[s] = self.start_seat_bot(
                s,
                step_timeout_ms=bot_step_timeout_ms,
                first_step_timeout_ms=bot_first_step_timeout_ms,
            )

        sess = NativeSession(
            self._native_engine_path,
            args=args,
            extra_files=extra_files,
            timeout_sec=eff_timeout,
        )
        if not sess.start():
            return {
                "ok": False,
                "error": f"Failed to start native engine: {sess.stderr_text}",
                "stdout": "",
                "stderr": sess.stderr_text,
                "output_files": {},
                "output_binary_files": {},
                "bot_diagnostics": self.collect_bot_diagnostics(),
                "returncode": -1,
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
            }

        stdout_lines: List[str] = []
        stdout_bytes = 0
        timed_out_engine = False

        def _read_n_engine_lines(n: int) -> Optional[List[str]]:
            buf: List[str] = []
            for _ in range(n):
                rem_ms = max(1, int((deadline - time.monotonic()) * 1000.0))
                ln, to = sess.read_line(timeout_ms=rem_ms)
                if to or ln is None:
                    return None
                buf.append(ln)
            return buf

        def _read_bot_reply(s: int) -> Tuple[str, List[str]]:
            bh = bots.get(s)
            if bh is None or not bh.alive:
                return "DEAD", []
            if bot_end_marker:
                rep, to = bh.read_until(end_marker=bot_end_marker)
            else:
                rep, to = bh.read_line()
            if to:
                if bh.timeouts >= max_bot_timeouts:
                    bh.close()
                return "TIMEOUT", []
            if rep is None:
                return "DEAD", []
            if rep == "":
                return "OK", []
            return "OK", rep.split("\n")

        def _send_res_to_engine(s: int, status_tok: str, rep_lines: List[str]) -> bool:
            header = f"@@BOT_RES {s} {status_tok} {len(rep_lines)}\n"
            body = ("\n".join(rep_lines) + "\n") if rep_lines else ""
            return sess.send(header + body)

        try:
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    timed_out_engine = True
                    break
                ln, to = sess.read_line(timeout_ms=max(1, int(rem * 1000.0)))
                if to:
                    timed_out_engine = True
                    break
                if ln is None:
                    break

                if ln.startswith("@@BOT_SEND "):
                    parts = ln.split()
                    if len(parts) >= 3:
                        s_id, nlines = int(parts[1]), int(parts[2])
                        payload_lines = _read_n_engine_lines(nlines)
                        if payload_lines is None:
                            timed_out_engine = True
                            break
                        bh = bots.get(s_id)
                        if bh is not None and bh.alive:
                            bh.send("\n".join(payload_lines) + "\n")
                    continue

                if ln.startswith("@@BOT_REQ "):
                    parts = ln.split()
                    if len(parts) >= 3:
                        s_id, nlines = int(parts[1]), int(parts[2])
                        payload_lines = _read_n_engine_lines(nlines)
                        if payload_lines is None:
                            timed_out_engine = True
                            break
                        bh = bots.get(s_id)
                        if bh is None or not bh.alive:
                            _send_res_to_engine(s_id, "DEAD", [])
                        else:
                            if bh.send("\n".join(payload_lines) + "\n"):
                                st_tok, rep_lines = _read_bot_reply(s_id)
                                _send_res_to_engine(s_id, st_tok, rep_lines)
                            else:
                                _send_res_to_engine(s_id, "DEAD", [])
                    continue

                if ln.startswith("@@BOT_REQ_ALL "):
                    parts = ln.split()
                    count = int(parts[1]) if len(parts) >= 2 else 0
                    req_order: List[Tuple[int, bool]] = []
                    aborted = False
                    # Phase 1: push observations to ALL requested bots first (true multi-core parallelism!)
                    for _ in range(count):
                        hdr = _read_n_engine_lines(1)
                        if not hdr:
                            aborted = True
                            break
                        hp = hdr[0].split()
                        s_id, nlines = int(hp[0]), int(hp[1])
                        payload_lines = _read_n_engine_lines(nlines)
                        if payload_lines is None:
                            aborted = True
                            break
                        bh = bots.get(s_id)
                        sent_ok = bool(bh is not None and bh.alive and bh.send("\n".join(payload_lines) + "\n"))
                        req_order.append((s_id, sent_ok))
                    if aborted:
                        timed_out_engine = True
                        break
                    # Phase 2: collect each bot's reply and stream responses back to engine
                    for s_id, sent_ok in req_order:
                        if not sent_ok:
                            _send_res_to_engine(s_id, "DEAD", [])
                        else:
                            st_tok, rep_lines = _read_bot_reply(s_id)
                            _send_res_to_engine(s_id, st_tok, rep_lines)
                    continue

                if stdout_bytes < 4 * 1024 * 1024:
                    stdout_lines.append(ln)
                    stdout_bytes += len(ln) + 1

            wres = sess.wait(timeout_sec=2.0) if not timed_out_engine else {"ok": False, "returncode": -1, "stderr": sess.stderr_text}
            read_outputs: Dict[str, str] = {}
            for rel in (output_files or [])[:16]:
                val = sess.read_output_file(rel, binary_b64=False)
                if val is not None:
                    read_outputs[rel] = val
            read_bin_outputs: Dict[str, str] = {}
            for rel in (output_binary_files or [])[:16]:
                val = sess.read_output_file(rel, binary_b64=True)
                if val is not None:
                    read_bin_outputs[rel] = val

            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            ok_final = (not timed_out_engine) and bool(wres.get("ok"))
            return {
                "ok": ok_final,
                "stdout": "\n".join(stdout_lines),
                "stderr": wres.get("stderr", ""),
                "output_files": read_outputs,
                "output_binary_files": read_bin_outputs,
                "bot_diagnostics": self.collect_bot_diagnostics(),
                "returncode": int(wres.get("returncode", -1)),
                "elapsed_ms": elapsed_ms,
                "error": (
                    f"Engine execution timed out after {eff_timeout}s"
                    if timed_out_engine
                    else ("" if ok_final else f"Engine exited with code {wres.get('returncode', -1)}")
                ),
            }
        finally:
            sess.close()
            # Close bots started for this run cleanly so subsequent runs start fresh
            for s in target_seats:
                bp = self._seat_bots.pop(s, None)
                if bp is not None:
                    # Preserve diagnostics before closing!
                    self._seat_bot_errors[s] = {
                        "crashed": bool(bp.crashed or (self._seat_bot_errors.get(s) or {}).get("crashed")),
                        "error": bp.error_reason or (self._seat_bot_errors.get(s) or {}).get("error", ""),
                        "timeouts": max(bp.timeouts, int((self._seat_bot_errors.get(s) or {}).get("timeouts", 0))),
                        "stderr": list(bp.stderr_tail or (self._seat_bot_errors.get(s) or {}).get("stderr") or []),
                    }
                    bp.close()

    def compile_and_run_bundle(
        self,
        bundle_or_files: Any = None,
        *,
        bundle: Any = None,
        compile_sources: Optional[List[str]] = None,
        include_dirs: Optional[List[str]] = None,
        stdin_text: str = "",
        args: Optional[List[str]] = None,
        extra_files: Optional[Dict[str, str]] = None,
        output_files: Optional[List[str]] = None,
        output_binary_files: Optional[List[str]] = None,
        std: str = "c++17",
        opt: str = "-O2",
        extra_flags: Optional[List[str]] = None,
        timeout_sec: float = 15.0,
    ) -> Dict[str, Any]:
        payload = bundle_or_files if bundle_or_files is not None else bundle
        limits = self._manifest.get("limits") or {}
        max_b = max(524288, min(2 * 1024 * 1024, int(limits.get("max_code_bytes", 524288))))
        schema = dict(self._manifest.get("bundle_schema") or {})
        schema.setdefault("max_files", 128)
        ok_b, errs_b, _ = validate_file_bundle(payload, max_bytes=max_b, bundle_schema=schema)
        if not ok_b:
            return {
                "ok": False,
                "compile_error": "; ".join(errs_b),
                "stdout": "",
                "stderr": "",
                "output_files": {},
                "output_binary_files": {},
                "returncode": -1,
                "elapsed_ms": 0,
            }
        files, _, _ = normalize_bundle_payload(payload)
        assert files is not None
        ok_c, bin_path, comp_err = compile_cpp_sources(
            files,
            compile_sources=compile_sources,
            include_dirs=include_dirs,
            std=std,
            opt=opt,
            extra_flags=extra_flags,
            timeout_sec=30,
        )
        if not ok_c:
            return {
                "ok": False,
                "compile_error": comp_err,
                "stdout": "",
                "stderr": "",
                "output_files": {},
                "output_binary_files": {},
                "returncode": -1,
                "elapsed_ms": 0,
            }
        res = self._exec_binary(
            bin_path,
            stdin_text=stdin_text,
            args=args,
            extra_files=extra_files,
            output_files=output_files,
            output_binary_files=output_binary_files,
            timeout_sec=timeout_sec,
        )
        res["compile_error"] = ""
        return res

    def _exec_binary(
        self,
        binary_path: str,
        *,
        stdin_text: str = "",
        args: Optional[List[str]] = None,
        extra_files: Optional[Dict[str, str]] = None,
        output_files: Optional[List[str]] = None,
        output_binary_files: Optional[List[str]] = None,
        timeout_sec: float = 15.0,
    ) -> Dict[str, Any]:
        safe_args = [str(a)[:160] for a in (args or [])[:24]]
        eff_timeout = max(0.2, min(float(timeout_sec), 60.0))
        tmpdir = tempfile.mkdtemp(prefix="vaa_nat_")
        t0 = time.monotonic()
        try:
            for rel, content in (extra_files or {}).items():
                if is_safe_rel_path(rel):
                    p = Path(tmpdir) / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(str(content), encoding="utf-8")
            proc = subprocess.run(
                [binary_path] + safe_args,
                input=stdin_text,
                capture_output=True,
                text=True,
                cwd=tmpdir,
                timeout=eff_timeout,
                env={"LANG": "C.UTF-8"},
                preexec_fn=_apply_posix_rlimits(int(eff_timeout) + 3, 64),
            )
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            read_outputs: Dict[str, str] = {}
            for rel in (output_files or [])[:16]:
                if is_safe_rel_path(rel):
                    fp = Path(tmpdir) / rel
                    if fp.is_file():
                        read_outputs[rel] = fp.read_text(encoding="utf-8", errors="replace")[: 8 * 1024 * 1024]
            read_bin_outputs: Dict[str, str] = {}
            for rel in (output_binary_files or [])[:16]:
                if is_safe_rel_path(rel):
                    fp = Path(tmpdir) / rel
                    if fp.is_file():
                        raw = fp.read_bytes()[: 12 * 1024 * 1024]
                        read_bin_outputs[rel] = base64.b64encode(raw).decode("ascii")
            return {
                "ok": proc.returncode == 0,
                "stdout": proc.stdout[: 4 * 1024 * 1024],
                "stderr": proc.stderr[: 262144],
                "output_files": read_outputs,
                "output_binary_files": read_bin_outputs,
                "returncode": proc.returncode,
                "elapsed_ms": elapsed_ms,
                "error": "" if proc.returncode == 0 else f"Process exited with code {proc.returncode}",
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "stdout": "",
                "stderr": "",
                "output_files": {},
                "output_binary_files": {},
                "returncode": -1,
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
                "error": f"Execution timed out after {eff_timeout}s",
            }
        except Exception as e:
            return {
                "ok": False,
                "stdout": "",
                "stderr": "",
                "output_files": {},
                "output_binary_files": {},
                "returncode": -1,
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
                "error": str(e),
            }
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def cleanup(self) -> None:
        for sess in self._active_sessions:
            try:
                sess.close()
            except Exception:
                pass
        self._active_sessions.clear()
        for bp in self._seat_bots.values():
            try:
                bp.close()
            except Exception:
                pass
        self._seat_bots.clear()
