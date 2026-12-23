"""Read-only single-Skill package diagnostics. Python 3.11+."""
import argparse
import itertools
import json
import os
from pathlib import Path
import re
import stat
import sys
from urllib.parse import unquote
import warnings

PRIVATE = re.compile(
    r"(?i)(?:^\.|^(?:auth|oauth|cookies?|credentials?|secrets?|passwords?|tokens?|"
    r"private|id_rsa|id_ed25519|keyring|sessions?|logs?|__pycache__|node_modules|venv)(?:[._-]|$)"
    r"|\.(?:pem|key|pfx|p12|kdbx|sqlite3?|log|jsonl|db|env)$)"
)
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
FIELD = re.compile(r"^([A-Za-z0-9_-]+):(?:\s+(.*))?$")
LINK = re.compile(r"""\]\(\s*(?:<([^>\n]+)>|([^\s()]+))(?:\s+['"`][^'`"]*['"`])?\s*\)""")
RESOURCE = re.compile(r"`((?:scripts|references|assets|notebooks)/[A-Za-z0-9_./-]+\.[a-zA-Z0-9]+)`")


DEVICE = re.compile(r"(?i)^(?:CON(?:IN\$|OUT\$)?|AUX|PRN|NUL|CLOCK\$|(?:COM|LPT)[0-9\u00b9\u00b2\u00b3])(?:\s*\.|$)")


def workspace_target(value):
    """Accept a named subdirectory, with no implicit workspace-wide scan."""
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    if (normalized.startswith(("/", "~")) or not any(p not in {"", "."} for p in parts)
            or any(p == ".." or DEVICE.match(p) or p != "." and p.endswith((" ", "."))
                   for p in parts)
            or any(c in '<>:"|?*' or not c.isprintable() for c in value)):
        raise ValueError
    root = Path(os.path.abspath(value))
    workspace = Path.cwd()
    if root == workspace or not root.is_relative_to(workspace):
        raise ValueError
    return value


def protected_model_settings(path):
    return (path.parent.name.casefold() == "config"
            and path.name.casefold() in {"model.yaml", "model.yml", "environment.yaml", "environment.yml"})


def unsafe_name(name):
    return (bool(PRIVATE.search(name)) or DEVICE.match(name)
            or name.endswith((" ", ".")) or any(c in name for c in ":\\\x00"))


def local_root(value):
    if not value.strip() or value.replace("\\", "/").startswith("//") or "://" in value:
        raise ValueError
    drive, tail = os.path.splitdrive(value)
    if ":" in tail or (drive and not os.path.isabs(value)):
        raise ValueError
    root = Path(os.path.abspath(value))
    if root == root.parent or str(root).replace("\\", "/").startswith("//"):
        raise ValueError
    if os.name == "nt":
        import ctypes
        kind = ctypes.WinDLL("kernel32", winmode=0x800).GetDriveTypeW
        kind.argtypes = [ctypes.c_wchar_p]
        kind.restype = ctypes.c_uint
        if kind(root.anchor) not in (2, 3, 6):
            raise ValueError
    for part in [*reversed(root.parents), root]:
        host = part != root and part.name in {".agents", ".claude", ".codex", ".github"}
        if part.name and not host and unsafe_name(part.name):
            raise ValueError
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or linked(info):
            raise ValueError
    return root


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def text_field(value):
    if value.startswith('"'):
        text, offset = json.JSONDecoder().raw_decode(value)
        if value[offset:].strip() and not re.fullmatch(r"\s+#.*", value[offset:]):
            raise ValueError
        return text.strip()
    if value.startswith("'"):
        if not re.fullmatch(r"'(?:[^']|'')*'", value):
            raise ValueError
        return value[1:-1].replace("''", "'").strip()
    value = re.split(r"\s+#", value, 1)[0].strip()
    if (not value or value[0] in "[{&*!#%@`" or ": " in value or value.endswith(":") or
            value.lower() in {"false", "true", "null", "~", "no", "yes", "on", "off"}
            or re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value)):
        raise ValueError
    return value


class Check:
    def __init__(self, python):
        self.python = python
        self.count = 1
        self.total = 0
        self.entries = {}
        self.directories = {''}
        self.documents = []
        self.findings = []
        self.truncated = False
        self.incomplete = False
        self.compiled = 0
        self.links = 0

    def flag(self, code, item=0, line=0, partial=False):
        self.incomplete |= partial
        if len(self.findings) < 48:
            self.findings.append(dict(code=code, item=item, line=line))
        else:
            self.truncated = self.incomplete = True

    def manifest(self, lines, folder):
        if not lines or lines[0] != "---":
            self.flag("missing-frontmatter", 1, 1)
            return
        end = next((i for i, row in enumerate(lines[1:161], 1) if row == "---"), None)
        if end is None:
            self.flag("unterminated-or-long-header", 1, 1, True)
            return
        if not any(row.strip() for row in lines[end + 1:]):
            self.flag("empty-instructions", 1, end + 1)
        seen = set()
        for i, row in enumerate(lines[1:end], 1):
            if not row.strip() or row.startswith((" ", "#")):
                continue
            match = FIELD.fullmatch(row)
            if not match:
                self.flag("header-shape", 1, i + 1)
                continue
            key, raw = match.groups()
            if key in seen:
                self.flag("duplicate-field", 1, i + 1)
            seen.add(key)
            if key not in ("name", "description"):
                continue
            raw = (raw or "").strip()
            if raw in {"|", ">", "|-", ">-", "|+", ">+"}:
                body = itertools.takewhile(lambda x: not x.strip() or x.startswith(" "), lines[i + 1:end])
                value = " ".join(x.strip() for x in body).strip()
            else:
                try:
                    value = text_field(raw)
                except (ValueError, RecursionError):
                    value = ""
            if not value:
                self.flag("check-" + key, 1, i + 1)
            elif key == "name" and value != folder:
                self.flag("name-folder-mismatch", 1, i + 1)
            elif key == "description" and len(value) > 1000:
                self.flag("description-truncated-by-host", 1, i + 1)
        for key in ("name", "description"):
            if key not in seen:
                self.flag("missing-" + key, 1, 1)

    def read(self, path, item, info):
        suffix = path.suffix.lower()
        if suffix != ".md" and not (self.python and suffix == ".py"):
            return
        cap = min(65536 if suffix == ".py" else 524288, 4194304 - self.total)
        if info.st_size > cap:
            self.flag("read-limit", item, partial=True)
            return
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                opened = os.fstat(handle.fileno())
                if (not os.path.samestat(info, opened) or opened.st_nlink != 1
                        or not stat.S_ISREG(opened.st_mode) or opened.st_size != info.st_size):
                    raise ValueError
                raw = handle.read(info.st_size + 1)
            self.total += len(raw)
            if b"\0" in raw or len(raw) != info.st_size:
                raise ValueError
            body = raw.decode("utf-8-sig")
        except (ValueError, OSError):
            self.flag("unreadable-or-changed", item, partial=True)
            return
        if suffix == ".py":
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    compile(body, "<candidate>", "exec", dont_inherit=True)
                self.compiled += 1
            except SyntaxError as error:
                self.flag("python-syntax", item, error.lineno or 0)
            except (ValueError, OverflowError, RecursionError, MemoryError):
                self.flag("python-limit", item, partial=True)
            return
        lines = body.splitlines()
        if item == 1:
            self.manifest(lines, path.parent.name)
        self.documents.append((path.parent.relative_to(self.root).parts, item, lines))

    def visit(self, folder, depth=0):
        with os.scandir(folder) as children:
            batch = list(itertools.islice(children, 513))
        if len(batch) > 512:
            self.flag("entry-limit", partial=True)
            return
        for entry in sorted(batch, key=lambda e: (depth != 0 or e.name != "SKILL.md", e.name)):
            main = not depth and entry.name == "SKILL.md"
            if self.count >= 512:
                self.flag("entry-limit", partial=True)
                return
            if not main:
                self.count += 1
            item = 1 if main else self.count
            path = folder / entry.name
            if unsafe_name(entry.name) or protected_model_settings(path):
                self.flag("private-or-unsupported-entry", item, partial=True)
                continue
            info = path.lstat()
            if linked(info):
                self.flag("linked-entry", item, partial=True)
            elif stat.S_ISDIR(info.st_mode) and not main:
                if depth >= 10:
                    self.flag("depth-limit", item, partial=True)
                else:
                    self.directories.add(path.relative_to(self.root).as_posix())
                    self.visit(path, depth + 1)
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                self.flag("unsupported-or-hardlinked", item, partial=True)
            else:
                self.entries[path.relative_to(self.root).as_posix()] = item
                if not main and entry.name.casefold() == "skill.md":
                    self.flag("nested-or-miscased-manifest", item)
                self.read(path, item, info)

    def target(self, parent, item, line, raw):
        if re.match(r"(?i)^(?:https?://|mailto:)", raw):
            return
        path = unquote(re.split(r"[?#]", raw, 1)[0])
        if not path:
            return
        self.links += 1
        parts = list(parent)
        if path.startswith("/") or any(c in path for c in ":\\\x00"):
            self.flag("nonlocal-target", item, line)
            return
        for part in path.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if not parts:
                    self.flag("outside-package", item, line)
                    return
                parts.pop()
            else:
                parts.append(part)
        target = "/".join(parts)
        if target not in self.entries and target not in self.directories:
            self.flag("missing-or-unavailable-target", item, line)

    def references(self):
        for parent, item, lines in self.documents:
            fence = ""
            for no, row in enumerate(lines, 1):
                if len(row) > 4096 or self.links >= 4096:
                    self.flag("reference-limit", item, no, True)
                    if self.links >= 4096:
                        return
                    continue
                marker = re.match(r"^\s*(`{3,}|~{3,})", row)
                if marker:
                    if not fence:
                        fence = marker[1]
                    elif marker[1].startswith(fence) and not row[marker.end():].strip():
                        fence = ""
                elif not fence:
                    for match in LINK.finditer(row):
                        self.target(parent, item, no, match[1] or match[2])
                    for match in RESOURCE.finditer(row):
                        self.target((), item, no, match[1])

    def run(self, value):
        self.root = local_root(value)
        if len(self.root.name) > 64 or not ID.fullmatch(self.root.name):
            self.flag("nonportable-id")
        self.visit(self.root)
        if "SKILL.md" not in self.entries:
            self.flag("missing-or-blocked-manifest", 1)
        self.references()

    def result(self):
        return dict(coverage="incomplete" if self.incomplete else "bounded",
                    files=len(self.entries), documents=len(self.documents), links=self.links,
                    python_requested=self.python, compiled=self.compiled,
                    findings=self.findings, truncated=self.truncated, review_required=True)


def main():
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--root", action="append")
    parser.add_argument("--agent-lab", action="store_true")
    parser.add_argument("--python", action="store_true")
    check = Check(False)
    try:
        args, extra = parser.parse_known_args()
        if extra or not args.root or len(args.root) != 1:
            raise ValueError
        check = Check(args.python)
        target = args.root[0]
        check.run(workspace_target(target) if args.agent_lab else target)
    except (argparse.ArgumentError, OSError, ValueError, OverflowError, RecursionError):
        check.flag("invalid-or-inaccessible-input", partial=True)
    print(json.dumps(check.result(), separators=(",", ":")))
    return 2 if check.incomplete else int(bool(check.findings))


if __name__ == "__main__":
    sys.exit(main())
