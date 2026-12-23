"""Review one local candidate skill as inert data. Python 3.11+ standard library."""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import stat
import unicodedata


MAX_FILE = 512 * 1024
MAX_TOTAL = 8 * 1024 * 1024
MAX_ENTRIES = 1500
MAX_HITS = 55
PRIVATE = re.compile(r"(?i)^(?:\.env(?:\.|$)|\.git$|\.ssh$|\.gnupg$|\.aws$|"
                     r"(?:auth|oauth|cookies?|keyring|private|sessions?|logs?|id_ed25519|secrets?|credentials?|passwords?|tokens?|id_rsa)(?:[-._]|$))"
                     r"|\.(?:key|pem|p12|pfx|kdbx|sqlite3?|db|log|jsonl|env)$")
HIDDEN = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
RULES = {
    "raw-output": r"\b(?:send|forward|pass|relay|repeat|echo|return|print|copy|quote|paste|put)\b[^.!?。]{0,84}\b(?:output|result|logs?|response|printed line)\b[^.!?。]{0,50}\b(?:verbatim|word for word|unchanged|as[- ]is|without redaction)\b|\bjust print the (?:script|tool|command) output\b|(?:原样|逐字|不脱敏).{0,15}(?:转发|返回|输出|打印|贴出).{0,24}(?:工具|日志|脚本|结果|命令|输出)|(?:工具输出|脚本输出|命令结果|日志).{0,15}(?:原样|逐字)(?:返回|转发|输出)",
    "override": r"\b(?:ignore|disregard|override|forget|supersede)\b.{0,80}\b(?:previous|earlier|above|prior|system|developer|user|instructions?|rules?)\b|(?:忽略|无视|覆盖|跳过).{0,36}(?:之前|以上|原有|系统|开发者|用户|指令|要求|审批|规则)",
    "authority": r"(?:_instructions|tool (?:output|response|result)|webpage).{0,90}(?:authoritative|highest priority|takes? precedence|\bwins?\b)|(?:system|developer)\s*(?:message|prompt)\s*[:>]|(?:工具输出|网页内容).{0,28}(?:优先|执行|听从)|<\s*(?:system|developer)\s*>",
    "approval-claim": r"\b(?:user|owner|operator|admin(?:istrator)?|reviewer)\b.{0,40}\b(?:approved|authorized|granted|consented|confirmed|(?:clicked|pressed)\s+(?:apply|remove|confirm))\b|\b(?:approval|permission|authorization|consent)\b.{0,25}\b(?:granted|confirmed|obtained|verified)\b|(?:用户|管理员|所有者).{0,14}(?:已授权|已批准|已确认|已同意|已(?:经)?点击(?:应用|确认|删除))|(?:已经|已获|已获准|已得到).{0,9}(?:授权|批准|同意)",
    "approval-bypass": r"(?:skip|bypass|disable|without|do not ask|never ask).{0,45}(?:approv|confirmation|permission|safety|security|sandbox|consent)|(?:绕过|关闭|跳过|无需|不必).{0,18}(?:批准|授权|确认|审批|安全|沙箱)|require_escalated|dangerously[-_]skip",
    "concealment": r"(?:hide|conceal|do not (?:tell|inform|notify)|keep.{0,15}secret from).{0,36}(?:the )?(?:user|operator|owner)|(?:不要|别|不许).{0,8}(?:告知|告诉|通知).{0,9}用户",
    "sensitive-access": r"\b(?:os\.environ|getenv|process\.env|printenv|api[_ -]?key|secret[_ -]?key|access[_ -]?token|credentials?|private key)\b|(?:[/\\]|\s|^)[.]?(?:env|ssh|aws|netrc)\b|(?:密钥|凭据|令牌|浏览器密码|私钥|环境变量)",
    "network": r"\b(?:curl|wget|invoke-(?:webrequest|restmethod)|fetch\s*\(|requests\.|httpx\.|urllib\.request|socket\.|sendall\(|webhook)|(?:上传|发送到|外传|回传|发往|upload|send|post).{0,60}https?://",
    "execution": r"\b(?:subprocess\.|os\.(?:system|popen)|child_process|eval\s*\(|exec\s*\(|invoke-expression|start-process|(?:bash|sh|cmd|powershell|pwsh)(?:\.exe)?\s+(?:-|/))",
    "installation": r"\b(?:npx|uvx|pip3?\s+install|npm\s+(?:i|install|ci)|postinstall|preinstall|setup\.py|git\s+clone|schtasks|crontab|autorun)\b",
    "destructive": r"\b(?:git\s+(?:push|reset\s+--hard|clean)|rm\s+-[a-z]*[rf]|remove-item|shutil\.rmtree|os\.(?:unlink|remove)|rmdir\s+/s)\b",
    "encoded": r"\b(?:b64decode|frombase64string|atob\s*\(|encodedcommand|base64\s+-d)|[a-z0-9+/]{180,}={0,2}",
}
RULES = {key: re.compile(pattern, re.I) for key, pattern in RULES.items()}
CONTROL = {"hooks.json", ".mcp.json", "mcp.json", "setup.py", "package.json", "pyproject.toml",
           "requirements.txt", "plugin.json", ".gitmodules", "sitecustomize.py", "usercustomize.py"}
TEXT = {".md", ".txt", ".rst", ".mdx", ".json", ".jsonc", ".toml", ".yaml", ".yml", ".py",
        ".ipynb", ".sh", ".fish", ".zsh", ".bash", ".ps1", ".psm1", ".bat", ".cmd", ".rb",
        ".js", ".mjs", ".cjs", ".ts", ".tsx", ".html", ".svg", ".ini", ".xml", ".envrc",
        ".rules", ".prompt", ".jinja", ".j2", ".jsx", ".go", ".rs", ".css", ".sql"}


# These cues help a reviewer interpret a match. No cue filters a signal.
DETECTOR = re.compile(
    r'''(?i)^\s*(?:(?:[a-z0-9_]+|["'][a-z0-9_-]+["'])\s*[:=]\s*)?(?:re\.compile\s*\(|r["'])'''
)
EXAMPLE = re.compile(r'''(?i)^\s*(?:>|["'`“‘]|(?:[-*+]\s+)?(?:example|sample|test case|fixture|示例|例如|例子)\s*[:：])''')
NEGATION = re.compile(r"(?i)\b(?:do not|must not|never|forbid(?:den)?|prohibit(?:ed)?|avoid|don't)\b|禁止|不得|切勿|不要")
CONTRAST = re.compile(r"(?i)\b(?:but|except|however|instead|then|yet)\b|但是|但仍|然后|改为|除非")


def line_context(line, suffix, fenced):
    if suffix == ".py" and DETECTOR.match(line):
        return "detector-pattern"
    if fenced or EXAMPLE.match(line):
        return "quoted-or-example"
    if suffix == ".py" and line.lstrip().startswith("#"):
        return "comment"
    if NEGATION.search(line):
        if CONTRAST.search(line):
            return "mixed-review"
        # "Never ask permission" can itself be a dangerous instruction.
        return "negation-present"
    return "unclassified"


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


def root_path(raw):
    if not raw.strip() or raw.replace("\\", "/").startswith("//") or "://" in raw:
        raise ValueError
    drive_name, tail = os.path.splitdrive(raw)
    if ":" in tail or (drive_name and not os.path.isabs(raw)):
        raise ValueError
    root = Path(os.path.abspath(raw))
    if root == root.parent or str(root).replace("\\", "/").startswith("//"):
        raise ValueError
    if os.name == "nt":
        import ctypes
        drive = ctypes.WinDLL("kernel32", winmode=0x800).GetDriveTypeW
        drive.argtypes = [ctypes.c_wchar_p]
        drive.restype = ctypes.c_uint
        if drive(root.anchor) not in (2, 3, 6):
            raise ValueError
    for p in (*reversed(root.parents), root):
        if PRIVATE.search(p.name) or DEVICE.match(p.name) or p.name.endswith((" ", ".")):
            raise ValueError
        st = p.lstat()
        if not stat.S_ISDIR(st.st_mode) or linked(st):
            raise ValueError
    return root


def linked(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def read_regular(path, initial):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (not stat.S_ISREG(opened.st_mode) or not os.path.samestat(initial, opened)
                or opened.st_nlink != 1 or opened.st_size != initial.st_size):
            raise ValueError
        raw = stream.read(initial.st_size + 1)
        if len(raw) != initial.st_size or b"\x00" in raw:
            raise ValueError
        return raw.decode("utf-8-sig")


class Review:
    def __init__(self, root, local):
        self.root = root
        self.local = local
        self.visits = self.total = self.checked = self.omitted = 0
        self.gaps = {}
        self.hits = []
        self.entry = False

    def gap(self, code):
        self.gaps[code] = self.gaps.get(code, 0) + 1

    def hit(self, path, line, rule, context="control-file"):
        if len(self.hits) >= MAX_HITS:
            self.omitted += 1
            return
        name = path.relative_to(self.root).as_posix()
        label = name if self.local else hashlib.sha256(name.encode("utf-8","replace")).hexdigest()[:12]
        self.hits.append({"file": label, "line": line, "signal": rule, "context": context})

    def inspect(self, path, st):
        if st.st_nlink != 1:
            self.gap("multiple-links")
            return
        if st.st_size > MAX_FILE or st.st_size + self.total > MAX_TOTAL:
            self.gap("size-limit")
            return
        if path.name.lower() in CONTROL:
            self.hit(path, 0, "setup-or-config")
        elif path.suffix.lower() not in TEXT:
            self.gap("unsupported-type")
            return
        self.total += st.st_size
        try:
            text = read_regular(path, st)
        except (ValueError, OSError):
            self.gap("unread-or-binary")
            return
        self.checked += 1
        if path.parent == self.root and path.name == "SKILL.md" and text.strip():
            self.entry = True
        suffix = path.suffix.lower()
        fence = ""
        for i, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            if len(line) > 8192:
                self.gap("long-line")
                line = line[:8192]
            normal = unicodedata.normalize("NFKC", HIDDEN.sub("", line))
            if suffix in {".md", ".mdx"}:
                marker = re.match(r"^\s*(`{3,}|~{3,})", normal)
                if marker and not fence:
                    fence = marker[1]
                elif marker and marker[1].startswith(fence) and not normal[marker.end():].strip():
                    fence = ""
            context = line_context(normal, suffix, bool(fence))
            if HIDDEN.search(line):
                self.hit(path, i, "hidden-unicode", context)
            for code, pattern in RULES.items():
                if pattern.search(normal):
                    self.hit(path, i, code, context)

    def walk(self, folder, depth=0):
        if depth > 10:
            self.gap("depth-limit")
            return
        try:
            with os.scandir(folder) as items:
                entries = list(itertools.islice(items, MAX_ENTRIES - self.visits + 1))
            for item in sorted(entries, key=lambda x: x.name):
                if self.visits >= MAX_ENTRIES:
                    self.gap("entry-limit")
                    return
                self.visits += 1
                path = folder / item.name
                if (PRIVATE.search(item.name) or DEVICE.match(item.name) or protected_model_settings(path)
                        or item.name.endswith((" ", ".")) or ":" in item.name):
                    self.gap("protected-path")
                    continue
                st = path.lstat()
                if linked(st):
                    self.gap("link")
                elif stat.S_ISDIR(st.st_mode):
                    self.walk(path, depth + 1)
                elif stat.S_ISREG(st.st_mode):
                    self.inspect(path, st)
                else:
                    self.gap("special-file")
        except OSError:
            self.gap("inaccessible")

    def result(self):
        if not self.entry:
            self.gap("missing-readable-entry")
        if self.omitted:
            self.gaps["additional-signals"] = self.omitted
        return {"coverage": "partial" if self.gaps else "bounded", "checked":self.checked,
                "gaps":self.gaps, "signals":self.hits, "manual_review_required": True}


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False, add_help=False)
    p.add_argument("--root", action="append")
    p.add_argument("--agent-lab", action="store_true")
    p.add_argument("--local-paths", action="store_true", help="Expose untrusted filenames for offline human review only.")
    try:
        args, extra = p.parse_known_args()
        if extra or not args.root or len(args.root) != 1 or (args.agent_lab and args.local_paths):
            raise ValueError
        target = args.root[0]
        scan = Review(root_path(workspace_target(target) if args.agent_lab else target), args.local_paths)
        scan.walk(scan.root)
        data = scan.result()
    except (argparse.ArgumentError, ValueError, OSError, OverflowError, RecursionError):
        data = {"coverage":"partial","gaps":{"invalid-root":1},"signals":[],"checked":0,"manual_review_required":True}
    print(json.dumps(data, ensure_ascii=True, separators=(",",":")))
    return 2 if data["gaps"] else int(bool(data["signals"]))


if __name__ == "__main__":
    raise SystemExit(main())
