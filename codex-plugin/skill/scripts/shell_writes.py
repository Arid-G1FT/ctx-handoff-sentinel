"""Attribute a narrow set of literal shell writes without executing tool input."""
from __future__ import annotations

import ast
import json
import ntpath
import os
from pathlib import Path
import re
import time
from typing import NamedTuple


_RESULT = re.compile(
    r"\A(?:Chunk ID: [^\r\n]+\r?\n)?(?:Wall time: [^\r\n]+\r?\n)?"
    r"(?:Process exited with code |Exit code: )(-?\d+)(?:\r?\n|\Z)"
)
_PS_ERROR = re.compile(
    r"^(?:\x1b\[[0-9;]*m)*(?:Set-Content|Add-Content|Out-File)\s*:",
    re.MULTILINE | re.IGNORECASE,
)
_TOKEN = re.compile(
    r"""(?P<skip>[^\S\n]+|\#[^\n]*)|"""
    r"""(?P<here>@'[ \t]*\r?\n.*?^'@|@"[ \t]*\r?\n.*?^"@)|"""
    r"""(?P<op>[1-6*]?>&[0-9-]|[1-6*]?>>?|<<|&&|\|\||[;&|<(){}\n])|"""
    r"""(?P<word>(?:'[^']*'|"(?:[^"\\\x60]|[\\\x60].)*"|"""
    r"""\x60.|\\[ \t\r\n"'<>;&|(){}#$*?\[\]\\]?|[^\s"'<>;&|(){}\\\x60])+)|"""
    r"""(?P<op_error>.)""",
    re.DOTALL | re.MULTILINE,
)
_REDIRECT = re.compile(r"[1-6*]?>>?")
_MERGE = re.compile(r"[1-6*]?>&[0-9-]")
_PYTHON = re.compile(r"(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?")
_MAX_COMMAND = 256 * 1024
_COMMAND_BOUNDARY = {";", "&", "&&", "|", "||", "(", "{", "\n"}
_PS_WRITES = {"set-content", "add-content", "out-file"}
_OTHER_WRITES = {
    "clear-content", "copy-item", "move-item", "new-item", "remove-item",
    "rename-item", "tee-object", "cp", "dd", "ln", "mv", "patch",
    "rm", "tee", "touch", "truncate",
}


def _decode(value):
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _succeeded(response, *, check_output=True):
    response = _decode(response)
    if isinstance(response, dict):
        output = response.get("output")
        if (response.get("isError") is True or response.get("success") is False or response.get("stderr")
                or check_output and isinstance(output, str) and _PS_ERROR.search(output)):
            return False
        if "exit_code" in response:
            return type(response["exit_code"]) is int and response["exit_code"] == 0
        return response.get("success") is True
    match = _RESULT.match(response) if isinstance(response, str) else None
    return bool(match and match[1] == "0" and (not check_output or not _PS_ERROR.search(response)))


def _literal(raw):
    if raw.startswith(("'", '"')):
        quote = raw[0]
        if len(raw) < 2 or not raw.endswith(quote) or quote in raw[1:-1]:
            return None
        value = raw[1:-1]
        if quote == '"' and re.search(r'[$\x60]|\\[\\\r\n]', value):
            return None
        return value
    if (re.search(r"""['"$\x60~*?\[\]!,%]|\\[ \t\r\n"'<>;&|(){}#$*?\[\]\\]""", raw)
            or "\\" in raw and os.name != "nt"):
        return None
    return raw


def _name(raw):
    return ntpath.basename(_literal(raw) or "").casefold()


def _power_shell(name, args, piped):
    path = None
    bound = set()
    options = {"-encoding", "-erroraction"}
    switches = {"-force", "-nonewline"}
    path_options = {"-literalpath", "-path"}
    value_bound = False
    if name == "out-file":
        path_options.add("-filepath")
        options.update({"-inputobject", "-width"})
        switches.add("-append")
    else:
        options.add("-value")
        switches.add("-asbytestream")
    values = iter(args)
    for raw in values:
        option = raw.casefold()
        if option == "-whatif":
            return [], False
        if option in switches:
            continue
        if name != "out-file" and not option.startswith("-"):
            if value_bound:
                return [], True
            value_bound = True
            continue
        if option not in path_options | options or option in bound:
            return [], True
        raw = next(values, None)
        if raw is None or raw.startswith("-"):
            return [], True
        bound.add(option)
        if option == "-value":
            if value_bound:
                return [], True
            value_bound = True
        if option in path_options:
            if path is not None:
                return [], True
            path = _literal(raw)
            if not path or (option != "-literalpath" and re.search(r"[*?\[\]]", path)):
                return [], True
        if option == "-erroraction" and (_literal(raw) or "").casefold() != "stop":
            return [], True
    if path and (piped or name == "out-file" or value_bound):
        return [path], False
    return [], True


def _constant(node, value_type):
    return isinstance(node, ast.Constant) and isinstance(node.value, value_type)


def _open_args(call):
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
            or call.func.id != "open" or not 1 <= len(call.args) <= 2
            or not _constant(call.args[0], str)
            or any(kw.arg not in {"encoding", "errors", "newline", "mode"}
                   or not isinstance(kw.value, ast.Constant) for kw in call.keywords)):
        return None
    mode = call.args[1] if len(call.args) == 2 else next(
        (kw.value for kw in call.keywords if kw.arg == "mode"), ast.Constant("r")
    )
    if not _constant(mode, str) or not re.fullmatch(r"[rwax][bt]?\+?|\+?[rwax][bt]?", mode.value):
        return None
    return call.args[0].value, mode.value


def _python_script(source):
    """Only straight-line declarations and standalone literal calls are attributable."""
    try:
        statements = ast.parse(source).body
    except (SyntaxError, ValueError, RecursionError):
        return [], True
    paths = []
    pathlib = set()
    for statement in statements:
        if isinstance(statement, ast.ImportFrom) and statement.module == "pathlib" and statement.level == 0:
            if all(alias.name == "Path" and alias.asname is None for alias in statement.names):
                pathlib.add("Path")
                continue
        if isinstance(statement, ast.Import) and all(
            alias.name == "pathlib" and alias.asname is None for alias in statement.names
        ):
            pathlib.add("pathlib.Path")
            continue
        if isinstance(statement, ast.With) and len(statement.items) == 1 and len(statement.body) == 1:
            item, = statement.items
            opened = _open_args(item.context_expr)
            body, = statement.body
            if (opened and opened[1][0] in "wax" and isinstance(item.optional_vars, ast.Name)
                    and item.optional_vars.id not in {"open", "print", "Path", "pathlib"}):
                if isinstance(body, ast.Expr) and isinstance(body.value, ast.Call):
                    write = body.value
                    if (isinstance(write.func, ast.Attribute) and write.func.attr == "write"
                            and isinstance(write.func.value, ast.Name) and write.func.value.id == item.optional_vars.id
                            and len(write.args) == 1 and _constant(write.args[0], (str, bytes)) and not write.keywords):
                        paths.append(opened[0])
                        continue
            return [], True
        if not isinstance(statement, ast.Expr):
            return [], True
        call = statement.value
        if isinstance(call, ast.Constant):
            continue
        if not isinstance(call, ast.Call) or any(
            not isinstance(arg, ast.Constant) for arg in (*call.args, *(kw.value for kw in call.keywords))
        ):
            return [], True
        if isinstance(call.func, ast.Name) and call.func.id == "print" and not call.keywords:
            continue
        opened = _open_args(call)
        if opened:
            if opened[1][0] in "wx":
                paths.append(opened[0])
            elif opened[1][0] != "r":
                return [], True
            continue
        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Call):
            constructor = call.func.value
            if (ast.unparse(constructor.func) in pathlib and len(constructor.args) == 1
                    and _constant(constructor.args[0], str) and not constructor.keywords):
                if call.func.attr in {"read_text", "read_bytes", "exists", "is_file", "is_dir"}:
                    continue
                if call.func.attr in {"write_text", "write_bytes"}:
                    paths.append(constructor.args[0].value)
                    continue
        return [], True
    return paths, False


def _python_args(words):
    return words[1:] if words[:1] == ["-B"] else words


def _analyze(command):
    tokens = [(match.lastgroup, match[0]) for match in _TOKEN.finditer(command.strip())
              if match.lastgroup != "skip" and not _MERGE.fullmatch(match[0])]
    while tokens and tokens[-1] == ("op", "\n"):
        tokens.pop()
    start = 0
    while start < len(tokens) and tokens[start] == ("op", "\n"):
        start += 1
    tokens = tokens[start:]
    if tokens and tokens[0] == ("op", "&"):
        tokens.pop(0)
    words = [word for _, word in tokens]
    operators = [word for kind, word in tokens if kind != "word" and kind != "here"]
    commands = [(index, _name(word)) for index, (kind, word) in enumerate(tokens)
                if kind == "word" and (index == 0 or (
                    tokens[index - 1][0] == "op" and tokens[index - 1][1] in _COMMAND_BOUNDARY
                ))]
    redirects = [index for index, (kind, word) in enumerate(tokens)
                 if kind == "op" and _REDIRECT.fullmatch(word)]
    known_write = any(
        name in (_PS_WRITES | _OTHER_WRITES) or (
            _PYTHON.fullmatch(name) and _python_args(words[index + 1:index + 3])[:1] in (["-c"], ["-"])
        )
        for index, name in commands
    )
    if any(raw == "--%" or kind == "word" and "$(" in raw and not (raw.startswith("'") and _literal(raw) is not None)
           or kind == "here" and raw.startswith('@"') and "$(" in raw for kind, raw in tokens):
        return [], bool(redirects or known_write)
    if not words or any(op != "|" and not _REDIRECT.fullmatch(op) for op in operators):
        return [], bool(redirects or known_write)
    if redirects:
        if len(redirects) != 1 or redirects[0] != len(tokens) - 2 or tokens[-1][0] != "word" or known_write:
            return [], True
        raw = words[-1]
        if raw in {"$null", "/dev/null", "/dev/stdout", "/dev/stderr"} or os.name == "nt" and raw.casefold() == "nul":
            return [], False
        path = _literal(raw)
        return ([path], False) if path and not path.startswith("&") else ([], True)
    if operators.count("|") > 1:
        return [], known_write
    head = words.index("|") + 1 if "|" in operators else 0
    if head == len(words):
        return [], known_write
    piped = head != 0
    name, args = _name(words[head]), words[head + 1:]
    before = _name(words[0]) if piped and len(words[:head - 1]) > 1 else ""
    if before in (_PS_WRITES | _OTHER_WRITES) or (
        _PYTHON.fullmatch(before) and _python_args(words[1:head - 1])[:1] in (["-c"], ["-"])
    ):
        return [], True
    if name in _PS_WRITES:
        return _power_shell(name, args, piped)
    if _PYTHON.fullmatch(name):
        args = _python_args(args)
        if not piped and len(args) == 2 and args[0] == "-c":
            source = _literal(args[1])
            return _python_script(source) if source is not None else ([], True)
        if piped and head == 2 and tokens[0][0] == "here" and args == ["-"]:
            raw = words[0]
            source = raw.split("\n", 1)[1].rsplit("\n", 1)[0]
            if raw.startswith("@'") or not re.search(r"[$\x60]", source):
                return _python_script(source)
        return [], args[:1] in (["-c"], ["-"])
    return [], known_write


class ReadRequest(NamedTuple):
    # Zero-based, half-open bounds. Negative offsets count from the end.
    path: Path
    style: str
    start: int = 0
    stop: int | None = None


_OPERAND = r"""('[^'\r\n]+'|"[^"\r\n]+"|[\w./\\:-]+)"""
_COUNT = r"[1-9][0-9]{0,4}"
_INDEX = rf"(?:0|{_COUNT})"
_MODE = rf"(-Raw|-(?:TotalCount|Head|First|Tail|Last) +{_COUNT})"


def _selection(selector):
    """Only contiguous ascending selections, never arbitrary shell expressions."""
    if match := re.fullmatch(rf"-Last +({_COUNT})", selector, re.I):
        return -int(match[1]), None
    if match := re.fullmatch(rf"-Index +(?:({_INDEX})|\( *({_INDEX}) *\.\. *({_INDEX}) *\))", selector, re.I):
        start, end = int(match[1] or match[2]), int(match[1] or match[3])
        return (start, end + 1) if start <= end else None
    if match := re.fullmatch(rf"-First +({_COUNT})(?: +-Skip +({_INDEX}))?", selector, re.I):
        start = int(match[2] or 0)
        return start, start + int(match[1])
    if match := re.fullmatch(rf"-Skip +({_INDEX})(?:(?: +| *\| *(?:Select-Object|select) +)-First +({_COUNT}))?",
                             selector, re.I):
        start = int(match[1])
        return start, start + int(match[2]) if match[2] else None
    return None


def _ps_read(cmd):
    source, pipe, selector = cmd.partition("|")
    indexed = re.fullmatch(rf"(@?)\( *([^()]+?) *\) *\[ *(-?{_INDEX})(?: *\.\. *(-?{_INDEX}))? *\]", source)
    if indexed:
        source = indexed[2]
    # Keep options outside the operand so that quoted filenames remain literal.
    enc = r"(-Encoding +utf8)"
    ps = re.fullmatch(rf"(?:Get-Content|gc) +(?:{enc} +)?(?:{_MODE} +)?(?:{enc} +)?"
                      rf"(?:-(?:LiteralPath|Path) +)?{_OPERAND}(?: +{enc})?(?: +{_MODE})?(?: +{enc})?",
                      source.rstrip(), re.I)
    if not ps or (ps[2] and ps[6]) or sum(bool(ps[i]) for i in (1, 3, 5, 7)) > 1:
        return None
    operand, mode = ps[4], ps[2] or ps[6]
    if sum(map(bool, [mode, pipe, indexed])) > 1:
        return None
    if indexed:
        start, end = int(indexed[3]), int(indexed[4] or indexed[3])
        if start > end or (start < 0 <= end):
            return None
        return operand, "array" if indexed[1] else "index", start, end + 1 or None
    if pipe:
        select = re.fullmatch(r" *(?:Select-Object|select) +(.+)", selector, re.I)
        bounds = select and _selection(select[1])
        return (operand, "lines", *bounds) if bounds else None
    if not mode:
        return operand, "lines", 0, None
    if mode.casefold() == "-raw":
        return operand, "raw", 0, None
    option, number = mode.lower().split()
    if option in ("-tail", "-last"):
        return operand, "lines", -int(number), None
    return operand, "lines", 0, int(number)


def _posix_read(cmd):
    if match := re.fullmatch(r"cat +(?:-- +)?" + _OPERAND, cmd):
        return match[1], "posix", 0, None
    if match := re.fullmatch(rf"(head|tail) +-n +(\+?)({_COUNT}) +(?:-- +)?" + _OPERAND, cmd):
        count = int(match[3])
        if match[1] == "head":
            return None if match[2] else (match[4], "posix", 0, count)
        return match[4], "posix", count - 1 if match[2] else -count, None
    if match := re.fullmatch(rf"""sed +-n +(['"]?)({_COUNT})(?:,({_COUNT}|\$))?p\1 +(?:-- +)?""" + _OPERAND, cmd):
        # Bare and double-quoted $p expand a shell variable before sed sees it.
        if match[3] == "$" and match[1] != "'":
            return None
        start = int(match[2]) - 1
        end = None if match[3] == "$" else int(match[3] or match[2])
        if end is None or end > start:
            return match[4], "posix", start, end
    return None


def read_request(arguments, cwd):
    """Recognize a single literal file read without running any shell text."""
    args = _decode(arguments)
    if not isinstance(args, dict) or (args.get("cmd") and args.get("command")):
        return None
    cmd = args.get("cmd") or args.get("command")
    base = args.get("workdir") or args.get("cwd") or cwd
    if not isinstance(cmd, str) or len(cmd) > 4096 or not isinstance(base, str) or not os.path.isabs(base):
        return None
    cmd = cmd.strip()
    parsed = _ps_read(cmd)
    if not parsed and os.name != "nt":
        parsed = _posix_read(cmd)
    if not parsed:
        return None
    raw, style, start, stop = parsed
    name = _literal(raw)
    if (not name or name.startswith(("-", "//", "\\")) or ".." in Path(name).parts
            or not re.fullmatch(r"[\w./\\: -]+", name)):
        return None
    return ReadRequest(Path(base) / name, style, start, stop)


UNVERIFIABLE_OUTPUT = object()


def read_output(response):
    """Distinguish a failed attempt (None) from success without usable text."""
    if isinstance(response, dict):
        if (not _succeeded(response, check_output=False) or response.get("session_id")
                or response.get("timed_out") or response.get("error") or response.get("cancelled")
                or response.get("is_error")
                or response.get("completed", True) is not True
                or response.get("status", "completed") not in ("completed", "success")):
            return None
        if response.get("truncated") or response.get("partial") or response.get("has_more"):
            return UNVERIFIABLE_OUTPUT
        output = response.get("output", response.get("stdout"))
    elif isinstance(response, str) and (header := _RESULT.match(response)):
        if not _succeeded(response, check_output=False):
            return None
        header_text, marker, output = response[header.end():].replace("\r\n", "\n").partition("Output:\n")
        if not marker or header_text:
            return UNVERIFIABLE_OUTPUT
    elif isinstance(response, str):
        output = response  # Codex Bash may supply only stdout.
    else:
        return None
    # Preserve empty success separately from failure for version checks.
    if (not isinstance(output, str) or "\0" in output or "\ufffd" in output
            or _PS_ERROR.search(output) or re.match(r"^(?:\x1b\[[0-9;]*m)*Get-Content\s*:", output, re.I)):
        return UNVERIFIABLE_OUTPUT
    return output.replace("\r\n", "\n")


def diff_listing(arguments, response, cwd):
    """Parse a receipt or a candidate for an independent Git check. Never run shell text."""
    arguments = _decode(arguments)
    if not isinstance(arguments, dict):
        return None
    cmd = arguments.get("cmd") or arguments.get("command")
    base = arguments.get("workdir") or arguments.get("cwd") or cwd
    if not isinstance(cmd, str) or not isinstance(base, str) or not os.path.isabs(base):
        return None
    base = os.path.normcase(os.path.normpath(base))
    cmd = cmd.strip()
    single = re.fullmatch(r"git diff (?:(HEAD\^?) --name-only|--name-only(?: (HEAD\^?))?)", cmd)
    # A status/log/diff batch also includes other output. Only the block after
    # the commit header is eligible, and only after checking that exact commit.
    batch = re.fullmatch(r"git status --short --branch;\s*git log -1 --oneline;\s*"
                         r"git diff HEAD\^ --name-only(?:;[ \t]*[\w.-][\w. -]*)*", cmd)
    if not single and not batch:
        return None
    response = _decode(response)
    output = read_output(response)
    if not isinstance(output, str) or not output:
        return None
    if single and isinstance(response, str) and not _RESULT.match(response):
        # Bare stdout still requires independent confirmation from Git.
        return base, output.splitlines(), single[1] or single[2] or "", None
    rows = output.splitlines()
    if batch:
        if len(rows) < 3 or not rows[0].startswith("## "):
            return None
        commit = re.fullmatch(r"([0-9a-f]{7,64}) .+", rows[1])
        return (base, rows[2:], "HEAD^", commit[1]) if commit else None
    return base, rows, None, None


def collect(arguments, response, cwd, *, since=None):
    """Return existing literal targets and whether some shell evidence is unresolved."""
    if isinstance(arguments, str) and len(arguments) > 2 * _MAX_COMMAND:
        return [], True
    arguments = _decode(arguments)
    if not isinstance(arguments, dict):
        return [], False
    command = arguments.get("command") or arguments.get("cmd")
    if not isinstance(command, str):
        return [], False
    if len(command) > _MAX_COMMAND:
        return [], True
    candidates, uncertain = _analyze(command)
    # Unified exec may send only raw stdout. A silent command alone proves nothing.
    silent = since is not None and isinstance(response, str) and not response.strip()
    if not candidates or not (silent or _succeeded(response)):
        return [], uncertain or bool(candidates)
    now = time.time()
    workdir = arguments.get("workdir")
    base = Path(cwd)
    if isinstance(workdir, str) and workdir:
        base /= workdir
    paths = {}
    for target in candidates:
        if (not target or "\0" in target or target.startswith(("\\\\", "//"))
                or os.name == "nt" and ":" in target and not re.fullmatch(r"[A-Za-z]:[\\/][^:]+", target)):
            uncertain = True
            continue
        try:
            path = os.path.abspath(base / target)
            if Path(path).is_file() and (not silent or max(since, now - 30) <= os.stat(path).st_mtime <= now):
                paths[os.path.normcase(path)] = path
            else:
                uncertain = True
        except (OSError, ValueError):
            uncertain = True
    return list(paths.values()), uncertain
