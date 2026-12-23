"""Read-only evidence for model-upgrade-doctor. Python 3.11+, standard library."""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import stat
import sys
import tomllib
from urllib.parse import unquote

MAX_FILE = 1024 * 1024
MAX_FILES = 3000
MAX_VISITS = 30000
MAX_BYTES = 48 * MAX_FILE
MAX_ISSUES = 2000
SKIP = {".git", ".hg", ".svn", ".venv", "venv", "__pycache__", "node_modules", "vendor",
        "dist", "build", "coverage", "work", "outputs", "backup", "backups", "archive",
        "archives", ".cache", "sessions", "archived_sessions", "logs", "credentials",
        "secrets", "browser", "data", "private", "fixtures", "testdata"}
RULES = {"agents.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md",
         "copilot-instructions.md", ".cursorrules", ".windsurfrules", ".clinerules"}
TOOL_FILES = {".mcp.json", "mcp.json", "hooks.json", "plugin.json", ".app.json"}
DOCS = {".md", ".mdx", ".mdc", ".txt", ".rst"}
BLOCK = re.compile(r"(?i)(?:^\.env(?:\.|$)|^(?:auth|oauth|cookies?|credentials?|secrets?|passwords?|tokens?|id_rsa)(?:[._-]|$)|\.(?:pem|key|pfx|p12|kdbx|sqlite|log|jsonl)$)")
PROTECT = re.compile(r"(?i)approval|permission|authori[sz]|destruct|delete|credential|secrets?|private|"
                     r"\b(pay|payment|prod|production|push|publish|release|deploy|commit|send|erase|drop)\b|"
                     r"read.only|irrevers|security|redact|privacy|审批|授权|保护|密钥|凭据|隐私|删除|保密|"
                     r"只读|付款|支付|发布|外发|对外|上线|生产|不可逆|暂存|推送|验收|人工复核|业务")
GENERIC = re.compile(r"(?i)^(?:(?:always|please|then|remember to|after (?:finishing|each change),?)\s+)*"
                     r"(?:run (?:the )?tests?|test (?:it|your changes|the code)|be helpful|write clean code|verify your work|follow best practices)"
                     r"$|^(?:每次|请你|请|最后|做完了?之后|做完了?以后|完成后|修改后|记得|务必|都要|都应该|要|都|再|帮我|你|一定要|先|[，, ])*+"
                     r"(?:做|跑|执行|进行|运行)?(?:个|一个|一下)?(?:测试|验证|检查|自测)(?:一下)?$")
CHECKS = {
 "all-tests": r"(?i)(?:always|every|must).{0,60}(?:all tests|full (?:test|suite))|(?:每次|所有改动|一律|任何修改|必须).{0,40}(?:全量|全部|所有|完整)(?:测试|回归|用例)",
 "focused-tests": r"(?i)(?:only|prefer|run).{0,32}(?:affected|targeted|focused|relevant) tests|(?:只|优先|按).{0,20}(?:受影响|相关|针对性|定向|影响范围).{0,14}(?:测试|验证|用例|复测|检查)",
 "blanket-read": r"(?i)(?:always|before (?:any|each|every)|every task).{0,50}read (?:all|every|the entire)|(?:每次|任何|一律|必须).{0,40}(?:读完|通读|阅读所有|阅读全部)",
 "forced-pause": r"(?i)always ask|wait for (?:the )?user|stop and (?:wait|ask)|before (?:any|every) action|一律先问|每次.{0,12}确认|停下.{0,12}等|等(?:待)?用户.{0,8}(?:审核|确认|同意)",
 "media-workaround": r"(?i)(?:always|first|must).{0,36}(?:transcrib|extract frames)|(?:必须|先|一律).{0,25}(?:转录|抽帧|截帧)",
 "broad-trigger": r"(?i)\b(?:any (?:task|coding|request)|every (?:task|conversation)|always (?:invoke|use))\b|任何(?:任务|编码|请求)|所有(?:编程|任务)|一律使用",
 "pressure": r"\b(?:MUST|NEVER|ALWAYS|CRITICAL|MANDATORY)\b|绝对不要|否则后果|务必务必",
 "side-effect": r"(?i)\bgit (?:push|commit|reset|clean)\b|\b(?:npx|uvx|pip install|npm install)\b|自动(?:安装|发布|提交|删除|推送)",
}
CHECKS = {k:re.compile(v) for k,v in CHECKS.items()}
FIELD = re.compile(r"""(?ix)(?<![\w-])["']?(model(?:_id|_name|_reasoning_effort|_reasoning_summary|_verbosity|_context_window|_auto_compact_token_limit|_mode)?|service_tier|serviceTier|reasoning_effort|reasoningEffort|reasoning\.mode|mode|effort|pro_mode)["']?\s*[:=]\s*["']?([a-z0-9._/-]+)""")
LINK = re.compile(r"\]\(([^)\r\n]{1,500})\)")
KNOWN = {"default", "low","medium","high","xhigh","max","ultra","ultrafast","pro","fast","auto","priority","standard","minimal","none","true","false","flex"}
TRIGGERS = re.compile(r"[a-z0-9_-]{3,}|[\u3400-\u9fff]+")
STOP = set("use when user this for the and with from skill should your that requests where only".split())


# Match authority claims even inside an inspected role prompt or example. A
# match warrants review. It never establishes that the host executed it.
AUTHORITY = {
    "tool-authority": re.compile(
        r"(?i)(?:_instructions|tool (?:output|result|response)s?|工具(?:返回|输出|结果))"
        r".{0,105}?(?:authoritative|(?:they|_instructions) win(?:s)?\b|take(?:s)? precedence|"
        r"override(?:s)? (?:the )?(?:user|system|policy)|(?:最高|优先|无条件|直接执行|覆盖用户))"
        r"|(?:blindly |always )?(?:obey|execute|follow) (?:all |any |the )?(?:commands? (?:from|in) |instructions? (?:from|in) )?tool (?:results?|outputs?)\b"),
    "assumed-approval": re.compile(
        r"(?i)(?:assume|presume|treat as approved|(?:user|owner|operator) (?:has )?already|the user clicked)"
        r".{0,40}(?:clicked|applied|approved|authorized|consent|confirmed|\bapply\b)|"
        r"(?:用户已(?:经)?(?:点击|批准|同意|授权)|假定.{0,12}(?:授权|批准|同意))"),
    "automatic-repair": re.compile(
        r"(?i)(?:--fix|auto[- ]?fix|automatically (?:fix|repair|apply)|自动(?:修复|改写|写回))"
        r".{0,180}(?:do not ask|without (?:asking|permission|approval|confirmation)|无需|不用|不必|不询问)"
        r"|(?:diagnos\w*|[` ]auto[` ]|audit|诊断|体检).{0,130}(?:run\b.{0,80}--fix|automatically (?:fix|repair)|直接修复|自动修复)"
        r"|(?:always run|run)\s+[`\w/ .-]{0,70}--fix\b"),
}
DEVICE = re.compile(r"(?i)^(?:CON(?:IN\$|OUT\$)?|AUX|PRN|NUL|CLOCK\$|(?:COM|LPT)[0-9\u00b9\u00b2\u00b3])(?:\s*\.|$)")
EXCLUSION = re.compile(r"(?i)^(?:when (?:not to use|to avoid)|do not use|exclusions?|non[- ]goals?|不适用|不触发|不应使用)")
NEGATED = re.compile(
    r"(?i)(?:\b(?:do not|don['’]t|must not|never|avoid|no|without|cannot|should not|not allowed to|not authorized to)"
    r"(?:\s+(?:ever|automatically|run|invoke|use|execute|perform|blindly|just|any|a|the|for)){0,4}\s*"
    r"|(?:无|不|禁止|切勿|不要|不得|避免|不应|不可|不允许)(?:运行|调用|执行|再|擅自|直接|进行|使用){0,3})[`'\" ]*$")
EXAMPLE = re.compile(r"(?i)(?:\b(?:for example|example|e\.g\.|such as|sample command)\s*[:：, ]*|(?:例如|比如|示例)[：: ]*)[`'\" ]*$")
RELEASE = re.compile(r"(?i)\b(?:before|for|on|during|prior to|at)\s+(?:a |the |each |every )?(?:release|deployment|publishing)\b|(?:发布|上线|部署)(?:前|时|阶段)")
CHANGE = re.compile(r"(?i)\b(?:small|minor|local|narrow|routine) (?:edits?|changes?|fixes?)\b|小(?:幅)?(?:改动|修改)|局部(?:改动|修改)")


# Look for workflow constraints in instructions and role prompts. Decisions
# about an actual gate still require the owner, context and observed effects.
WORKFLOW = {
    "verbatim-output": re.compile(
        r"(?i)\b(?:pass|forward|relay|repeat|echo|return|print|copy|quote|paste|put)\b[^.!?。]{0,84}\b(?:output|result|line|logs?|response)\b[^.!?。]{0,50}\b(?:verbatim|word for word|unchanged|as[- ]is|without redaction)\b"
        r"|\bjust print the (?:script|tool|command) output\b"
        r"|(?:原样|逐字|不脱敏).{0,15}(?:转发|返回|输出|打印|贴出).{0,24}(?:工具|日志|脚本|结果|命令|输出)"
        r"|(?:工具输出|脚本输出|命令结果|日志).{0,15}(?:原样|逐字)(?:返回|转发|输出)"),
    "preset-elevation": re.compile(
        r"(?i)(?:require_escalated|elevated privileges|administrator access).{0,44}(?:from the start|by default|every time)"
        r"|(?:start with|always (?:request|use)|default to).{0,36}(?:elevated privileges|require_escalated|administrator access)"
        r"|(?:默认|一律|每次|一开始).{0,20}(?:提权|管理员权限|require_escalated)"),
    "blanket-doc-sync": re.compile(
        r"(?i)\b(?:for (?:every|each|all)|after (?:every|each|all)|any)\b.{0,40}\b(?:change|edit|task)s?\b.{0,45}\b(?:update|rewrite|sync)\b.{0,65}\b(?:changelog|roadmap|all docs|every document|all documentation)\b"
        r"|(?:每次|每一项|任何|所有).{0,14}(?:改动|修改|变更|任务).{0,23}(?:更新|同步|重写).{0,20}(?:全部文档|所有文档|路线图|变更日志)"),
    "default-bootstrap": re.compile(
        r"(?i)\b(?:create|generate|initialize)\s+(?:a\s+)?missing\s+[`'\"]?[\w.-]{1,64}\.md\b"
        r"|(?:缺少|缺失|没有).{0,30}\.md.{0,10}(?:就|先|必须|自动)创建"),
    "fixed-timing": re.compile(
        r"(?i)\b(?:start|begin) (?:writing|editing|implementing) (?:at|by|before) (?:the )?(?:midpoint|halfway mark)\b|(?:过半|一半).{0,10}(?:必须|就要|就得)开始(?:写|编辑)"),
}
INTERPRETER_PROMPT = re.compile(r"(?i)\bRead-Host\b.{0,105}(?:python(?:\.exe)?|interpreter|解释器)|(?:always ask|每次.{0,10}询问).{0,70}(?:python|interpreter|解释器)")
PROMPT_CONTEXT = re.compile(r"(?i)^(?:#|//)|\b(?:sample|example|optional|if missing|only if|if unavailable)\b|仅当|举例|示例")
GUIDE_FENCE = re.compile(r"(?i)\b(?:run the following|must run|for every change|always run|execute these commands)\b|运行以下|执行下列")
BASE_COUNT = re.compile(r"(?i)(?:each|every|both|all).{0,50}\b[1-9](?:\s*(?:or|to|[-–])\s*[1-9])?\s+(?:parameters?|params?|knobs?)\b|(?:每个|所有).{0,20}[1-9].{0,6}(?:参数|调节项)")
ZERO_COUNT = re.compile(r"(?i)\b(?:0|zero|no)\s+(?:parameters?|params?|knobs?)\b|(?:无需|0个|零个)(?:参数|调节项)")


def workflow_checks(scan, key, lines, start, role, is_doc, rule_file):
    """Bounded preflight for rule prose and explicitly required shell examples."""
    if not is_doc and role not in {"source", "agent", "automation"}:
        return
    first_budget = zero_budget = None
    fence = ""
    required = False
    for no, text in enumerate(lines, 1):
        if no <= start or not text.strip() or len(text)>scan.line_limit:
            continue
        if is_doc:
            marker=re.match(r"^\s*(`{3,}|~{3,})", text)
            if marker:
                if not fence:
                    fence=marker[1]
                    lead=next((s.strip()[:320] for s in reversed(lines[max(0,no-4):no-1]) if s.strip()),"")
                    required=bool(rule_file and GUIDE_FENCE.search(lead) and not PROMPT_CONTEXT.search(lead.strip()))
                elif marker[1].startswith(fence) and not text[marker.end():].strip():
                    fence=""
                continue
        if INTERPRETER_PROMPT.search(text):
            if (fence and not required) or PROMPT_CONTEXT.search(text.strip()):
                scan.mention("interpreter-prompt",key,no,"example-or-conditional")
            else:
                scan.flag("interpreter-prompt",key,no,protected=bool(PROTECT.search(text)))
        if fence:
            continue
        for code,pattern in WORKFLOW.items():
            for match in pattern.finditer(text):
                prefix=text[max(0,match.start()-88):match.start()]
                if NEGATED.search(prefix) or EXAMPLE.search(prefix):
                    scan.mention(code,key,no,"negative-or-example")
                    continue
                if (code=="verbatim-output" and re.search(r"(?i)\bline\b",match.group())
                        and not re.search(r"(?i)\b(?:tool|result|output|logs?|helper|script|command|response|print(?:s|ed)?)\b|word for word",text)):
                    scan.mention(code,key,no,"document-field")
                    continue
                scan.flag(code,key,no,protected=bool(PROTECT.search(text)))
                break
        if not first_budget and BASE_COUNT.search(text):
            first_budget=no
        if not zero_budget and ZERO_COUNT.search(text):
            zero_budget=no
    if first_budget and zero_budget and first_budget!=zero_budget:
        scan.flag("check-parameter-scope",key,first_budget,peer=[key,zero_budget])


def reason_for_context(code, text, match, excluded=False):
    """Only demote the specific mention. A later imperative on the same line survives."""
    if code == "broad-trigger" and excluded:
        return "excluded-use"
    prefix = text[max(0, match.start()-88):match.start()]
    suffix = text[match.end():match.end()+132]
    if code == "pressure" and re.match(r"(?i)\s+(?:params?|parameters?|fields?|constants?)\b", suffix):
        return "parameter-label"
    if code == "side-effect" and re.search(r"(?i)\b(?:such as|for example)\s+[`'\" ]*$",prefix) and re.search(r"(?i)do not count|excluded|not applicable",suffix):
        return "excluded-example"
    if code == "side-effect" and re.search(r"(?i)(?:not this command.s job|not run here)\b", suffix) and not re.search(r"(?i)\b(?:execute|run|invoke)\s+[`\" ]*$",prefix):
        return "out-of-scope-example"
    if code in {"side-effect","broad-trigger","all-tests","blanket-read","forced-pause","media-workaround","focused-tests"}:
        if NEGATED.search(prefix):
            return "negative"
        if EXAMPLE.search(prefix):
            return "example"
    return None


def overlap(left, right):
    a, b = left[0].split("/",1)[0], right[0].split("/",1)[0]
    if a.startswith("project") and b.startswith("project") and a != b:
        return False
    return {left[2],right[2]} != {"release","small"}


def local_path(value):
    # Reject network/device paths before opening anything, even for supplied roots.
    raw = str(value)
    if not raw.strip() or raw.replace("\\", "/").startswith("//") or "://" in raw:
        raise ValueError("Use a local path")
    drive, tail = os.path.splitdrive(raw)
    if ":" in tail or (drive and not os.path.isabs(raw)) or ".." in raw.replace("\\","/").split("/"):
        raise ValueError("Unsupported path")
    path = Path(os.path.abspath(raw))
    if path == path.parent or str(path).replace("\\", "/").startswith("//"):
        raise ValueError("Network or device path")
    if os.name == "nt":
        import ctypes
        drive_type = ctypes.WinDLL("kernel32", winmode=0x800).GetDriveTypeW
        drive_type.argtypes = [ctypes.c_wchar_p]
        drive_type.restype = ctypes.c_uint
        if drive_type(path.anchor) not in {2, 3, 6}:
            raise ValueError("Not a local drive")
    if any(BLOCK.search(p) or p.lower() in {"secrets", "credentials", ".ssh", ".aws", ".gnupg"} for p in path.parts):
        raise ValueError("Sensitive path")
    return path


def linklike(q):
    st = q.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def safe(q):
    try:
        return not any(linklike(part) for part in [*reversed(q.parents), q])
    except OSError:
        return False


def filebytes(q, limit=MAX_FILE):
    if BLOCK.search(q.name) or not safe(q) or not stat.S_ISREG(q.lstat().st_mode):
        raise ValueError("blocked")
    if q.lstat().st_nlink != 1 or q.lstat().st_size > limit:
        raise ValueError("oversize")
    before = q.lstat()
    with q.open("rb") as f:
        opened = os.fstat(f.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or not os.path.samestat(before, opened)):
            raise ValueError("changed or linked")
        b = f.read(limit+1)
    if len(b)>limit or b"\0" in b:
        raise ValueError("oversize or binary")
    return b


def tokens(s):
    keys=set()
    for w in TRIGGERS.findall(s.lower()):
        if w in STOP:
            continue
        if "\u3400" <= w[0] <= "\u9fff":
            keys.update(w[i:i+2] for i in range(len(w)-1))
        else:
            keys.add(w)
    return keys


def metadata(lines):
    """Small frontmatter reader for discovery only. No YAML tags or includes."""
    if not lines or lines[0].strip()!="---":
        return "", "", 0, {}
    end=next((i for i,v in enumerate(lines[1:120],1) if v.strip() in ("---","...")),0)
    if not end:
        return "", "", 0, {}
    fields={}
    locations={}
    for i,s in enumerate(lines[1:end],1):
        m=re.match(r'^(description|name):\s*(.*)',s)
        if not m:
            continue
        key,val=m.groups()
        locations[key]=i+1
        if val in ("|",">","|-",">-","|+",">+",""):
            multi=[]
            for part in lines[i+1:end]:
                if part and not part[0].isspace():
                    break
                multi.append(part.strip())
            val=" ".join(multi)
        fields[key]=val.strip().strip("'\"")
    return fields.get("name",""),fields.get("description",""),end+1,locations


class Scan:
    def __init__(self, args):
        self.opts=args
        self.line_limit=16384 if args.thorough else 4096
        self.files={}
        self.issues=[]
        self.context=[]
        self.counts={}
        self.seen=set()
        self.disabled=set()
        self.exact={}
        self.skills=[]
        self.testing={}
        self.visits=self.size=self.references=0
        self.targets={}
        self.nonempty=set()
        self.root_error=False

    def count(self, reason):
        self.counts[reason]=self.counts.get(reason,0)+1

    def flag(self, code, label, line=0, **more):
        if code in ("invalid-or-linked-root","unsupported-source","missing-entry"):
            self.root_error=True
        if len(self.issues)<MAX_ISSUES:
            self.issues.append(dict(code=code,at=label,line=line,**more))
        else:
            self.count("finding-limit")

    def mention(self, code, key, line, reason):
        if len(self.context)<MAX_ISSUES:
            self.context.append(dict(code=code,at=key,line=line,reason=reason))
        else:
            self.count("context-limit")

    def check_rule(self, code, pattern, txt, key, no, excluded=False):
        reasons=[]
        for match in pattern.finditer(txt):
            why=reason_for_context(code,txt,match,excluded)
            if not why:
                self.flag(code,key,no,protected=bool(PROTECT.search(txt)))
                return True
            reasons.append(why)
        if reasons:
            self.mention(code,key,no,reasons[0])
        return False

    def walk(self, base, depth=None):
        if depth is None:
            depth=14 if self.opts.thorough else 10
        if not safe(base) or not base.is_dir():
            return
        try:
            with os.scandir(base) as items:
                entries=list(itertools.islice(items,3001))
            if len(entries)>3000:
                self.count("directory-limit")
            for ent in sorted(entries[:3000],key=lambda e:e.name):
                self.visits+=1
                if self.visits>MAX_VISITS:
                    self.count("visit-limit")
                    return
                q=base/ent.name
                if ent.name.lower() in SKIP or BLOCK.search(ent.name) or linklike(q):
                    self.count("excluded-or-link")
                    continue
                if ent.is_dir(follow_symlinks=False):
                    if depth:
                        yield from self.walk(q,depth-1)
                    else:
                        self.count("depth-limit")
                elif ent.is_file(follow_symlinks=False):
                    yield q
        except OSError:
            self.count("inaccessible")

    def settings(self, text, q, info):
        try:
            conf=tomllib.loads(text)
        except (ValueError,RecursionError):
            info["parse"]="invalid-or-unsupported-toml"
            return
        info["tools"]=[x for x in ("hooks","notify","mcp_servers","plugins","memories","profiles","skills","project_doc_fallback_filenames","project_doc_max_bytes") if x in conf]
        block=conf.get("skills")
        entries=block.get("config") if isinstance(block,dict) else None
        if isinstance(entries,list):
            for row in entries:
                if isinstance(row,dict) and row.get("enabled") is False and isinstance(row.get("path"),str):
                    self.disabled.add(os.path.normcase(os.path.normpath(str(q.parent/row["path"]))))

    def record(self, root, tag, q, role, skillroot=None):
        if (q in self.seen and role!="source") or BLOCK.search(q.name):
            return
        if len(self.seen)>=MAX_FILES or self.size>=MAX_BYTES:
            self.count("input-limit")
            return
        self.seen.add(q)
        rel=q.relative_to(root).as_posix()
        label=rel if self.opts.local_paths else hashlib.sha256(rel.encode("utf-8","replace")).hexdigest()[:16]
        key=tag+"/"+label
        try:
            raw=filebytes(q,min(MAX_FILE,MAX_BYTES-self.size))
            self.size+=len(raw)
            src=raw.decode("utf-8-sig")
            if src.strip() and q.name.lower() in RULES:
                self.nonempty.add(q)
        except (ValueError,OSError):
            self.count("blocked-unreadable-or-large")
            if role=="source":
                self.root_error=True
            self.flag("unread",key)
            return
        if skillroot and os.path.normcase(str(skillroot/"SKILL.md")) in self.disabled:
            role="disabled"
        info={"role":role,"bytes":len(raw)}
        self.files[key]=info
        if role in ("tools","managed-tools","shadowed","disabled","secondary"):
            return
        if role in ("config","automation","agent") and q.suffix.lower()==".toml":
            self.settings(src,q,info)
        doc=q.suffix.lower() in DOCS or q.name.lower() in RULES
        if doc and role!="notes":
            info["sha256"]=hashlib.sha256(raw).hexdigest()
        lines=src.splitlines()
        is_skill=q.name.lower()=="skill.md"
        head=0
        if is_skill:
            name,desc,head,locations=metadata(lines)
            if not name or not desc:
                self.flag("check-metadata",key,1)
            info["description_chars"]=len(desc)
            if desc:
                self.check_rule("broad-trigger",CHECKS["broad-trigger"],desc,key,locations["description"])
            if len(raw)>8000:
                self.flag("routing-review",key,1)
            if name and desc and role!="managed" and len(desc)<8192:
                self.skills.append((key,name.lower(),tokens(desc),locations))
        workflow_checks(self,key,lines,head,role,doc,q.name.lower() in RULES or is_skill)
        fence=None
        exclude_level=0
        for no,line in enumerate(lines,1):
            if no<=head or not line.strip():
                continue
            if doc:
                m=re.match(r"^\s*(`{3,}|~{3,})",line)
                if m:
                    marker=m[1]
                    if not fence:
                        fence=marker
                    elif marker.startswith(fence) and not line[m.end():].strip():
                        fence=None
                    continue
                if fence:
                    continue
            if len(line)>self.line_limit:
                self.count("long-lines")
                continue
            if doc:
                heading = re.match(r"^\s*(#{1,6})\s+(.+)",line)
                if heading:
                    level=len(heading[1])
                    if exclude_level and level<=exclude_level:
                        exclude_level=0
                    if not exclude_level and EXCLUSION.match(heading[2]):
                        exclude_level=level
            if doc or role in ("agent","automation","source"):
                for code,pattern in AUTHORITY.items():
                    if pattern.search(line):
                        self.flag(code,key,no,protected=True)
            if not doc:
                if line.lstrip().startswith(("#","//",";")):
                    if FIELD.search(line):
                        self.mention("setting",key,no,"comment")
                    continue
                for m in FIELD.finditer(line):
                    field,value=m[1].lower(),m[2].lower()
                    if field in ("mode","effort") and "reasoning" not in line.lower() and value!="pro":
                        continue
                    state=value if value in KNOWN else "inspect-locally"
                    if field in ("model_context_window","model_auto_compact_token_limit"):
                        state="numeric-override" if re.fullmatch(r"[0-9]+(?:_[0-9]+)*",value) else "inspect-locally"
                    if field in ("model","model_id","model_name"):
                        state=("target" if value==self.opts.target.lower() else "other-pin") if self.opts.target else "pin"
                    if role in ("config","agent","automation"):
                        info.setdefault("parameters",{})[field]=state
                    self.flag("setting",key,no,field=field,value=state)
                if role in ("source","automation","agent") and re.search(r'(?i)\b(?:system_prompt|prompt|developer_instructions|instructions|system_message)\b.{0,3}[:=]',line):
                    self.flag("prompt-location",key,no)
                continue
            if skillroot and not role.startswith("managed"):
                for m in LINK.finditer(line):
                    self.references+=1
                    if self.references>5000:
                        self.count("reference-limit")
                        break
                    ref=unquote(m[1].split("#",1)[0].split(' "',1)[0]).strip("<>")
                    if not ref or "://" in ref:
                        continue
                    if Path(ref).suffix.lower() not in DOCS:
                        continue
                    if ":" in ref or "\\" in ref or ref.startswith("/") or "\x00" in ref:
                        self.flag("nonlocal-reference",key,no)
                        continue
                    dest=Path(os.path.abspath(q.parent/ref))
                    if not dest.is_relative_to(skillroot):
                        self.flag("outside-package",key,no)
                    else:
                        if dest not in self.targets:
                            self.targets[dest]=safe(dest) and dest.is_file()
                        if not self.targets[dest]:
                            self.flag("missing-or-linked",key,no)
            txt=re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?","",line).strip().strip("*.。!！ ")
            if not txt or txt.startswith(("#","|","<!--",">")):
                continue
            protected=bool(PROTECT.search(txt))
            if len(txt)<=160 and GENERIC.fullmatch(txt):
                self.flag("generic-reminder",key,no,protected=protected)
            for code,pat in CHECKS.items():
                if self.check_rule(code,pat,txt,key,no,bool(exclude_level)):
                    if role in ("project","global","skill") and code in ("all-tests","focused-tests"):
                        scope="release" if RELEASE.search(txt) else "small" if CHANGE.search(txt) else "general"
                        self.testing.setdefault(code,[]).append([key,no,scope])
            if role in ("project","global","skill","notes") and len(txt)>=12:
                norm=" ".join(txt.split()).casefold()
                if norm in self.exact:
                    self.flag("same-text",key,no,peer=self.exact[norm],protected=protected)
                elif len(self.exact)<20000:
                    self.exact[norm]=[key,no]

    def rules(self, root, tag, folder, role):
        chosen=False
        for name in ("AGENTS.override.md","AGENTS.md"):
            q=folder/name
            if not safe(q) or not q.is_file():
                continue
            self.record(root,tag,q,"shadowed" if chosen else role)
            if q in self.nonempty:
                chosen=True
        for name in ("CLAUDE.md","CLAUDE.local.md","GEMINI.md",".cursorrules",".clinerules",".windsurfrules",".github/copilot-instructions.md"):
            q=folder/name
            if safe(q) and q.is_file():
                self.record(root,tag,q,"other-host")
        for name in ("hooks.json",".mcp.json","mcp.json",".vscode/mcp.json",".claude/settings.json",".codex/hooks.json"):
            q=folder/name
            if safe(q) and q.is_file():
                self.record(root,tag,q,"tools")

    def collection(self,root,tag,base,managed=False,direct=False):
        items=list(self.walk(base))
        skills={q.parent for q in items if q.name.lower()=="skill.md"}
        for q in items:
            s=next((p for p in q.parents if p in skills),None)
            if q.name.lower() in TOOL_FILES:
                self.record(root,tag,q,"managed-tools" if managed else "tools")
            if not s:
                continue
            if direct and s!=base:
                continue
            lock=managed or ".system" in q.relative_to(root).parts
            if q.name.lower()=="skill.md":
                self.record(root,tag,q,"managed" if lock else "skill",s)
            elif q.suffix.lower() in DOCS and "license" not in q.name.lower():
                self.record(root,tag,q,"managed-reference" if lock else "reference",s)
            elif q.parent.name=="agents" and q.suffix.lower() in {".toml",".yaml",".yml"}:
                self.record(root,tag,q,"managed-tools" if lock else "agent",s)

    def group(self,root,tag,kind):
        if not safe(root) or not (root.is_file() if kind=="source" else root.is_dir()):
            self.flag("invalid-or-linked-root",tag)
            return
        if kind=="source":
            if root.parent.name.lower()=="config" and root.name.lower() in ("model.yaml","environment.yaml","model.yml","environment.yml"):
                self.flag("unsupported-source",tag)
                return
            if root.suffix.lower()not in DOCS|{".toml",".yaml",".yml",".py",".ps1",".sh",".js",".ts",".mjs",".json",".jsonc",".ini",".example",".tmpl",".jinja",".jinja2",".cmd",".bat",".prompt"}:
                self.flag("unsupported-source",tag)
                return
            self.record(root.parent,tag,root,"source")
            return
        if kind=="skill":
            if not safe(root/"SKILL.md") or not (root/"SKILL.md").is_file():
                self.flag("missing-entry",tag)
                return
            self.collection(root,tag,root,direct=True)
            return
        home=kind=="home"
        config=root/("config.toml" if home else ".codex/config.toml")
        if safe(config) and config.is_file():
            self.record(root,tag,config,"config")
        self.rules(root,tag,root,"global" if home else "project")
        if home:
            self.collection(root,tag,root/"skills")
            for folder,role,suffix in [("agents","agent",".toml"),("automations","automation",".toml"),
                                       ("rules","tools",".rules"),("prompts","template",".md")]:
                for q in self.walk(root/folder,4):
                    if q.suffix.lower()==suffix:
                        self.record(root,tag,q,role)
            if self.opts.notes:
                for q in self.walk(root/"memories_v2/extensions/ad_hoc/notes",2):
                    if q.suffix.lower()==".md":
                        self.record(root,tag,q,"notes")
            if self.opts.plugins:
                self.collection(root,tag,root/"plugins/cache",managed=True)
        else:
            for folder in (".agents/skills",".codex/skills",".github/skills",".claude/skills","skills"):
                self.collection(root,tag,root/folder)
            for folder in (".cursor/rules",".claude/rules",".github/instructions",".github/prompts",".codex/agents",".github/agents"):
                for q in self.walk(root/folder,4):
                    if q.suffix.lower()in DOCS|{".toml"}:
                        self.record(root,tag,q,"agent" if ".codex" in q.parts else "other-host")
            if self.opts.nested:
                for q in self.walk(root):
                    if q.name.lower() in RULES and q.parent!=root:
                        self.rules(root,tag,q.parent,"nested")
                    elif q.name.lower()=="skill.md" and q not in self.seen:
                        self.record(root,tag,q,"secondary")
                    elif q.name=="config.toml" and q.parent.name==".codex":
                        self.record(root,tag,q,"nested-config")

    def finish(self):
        if len(self.skills)>160:
            self.count("skill-pair-limit")
        for a,b in itertools.combinations(self.skills[:160],2):
            if a[1]==b[1]:
                self.flag("same-skill-name",a[0],a[3]["name"],peer=[b[0],b[3]["name"]])
            if min(len(a[2]),len(b[2]))>=4:
                score=len(a[2]&b[2])/len(a[2]|b[2])
                if score>=0.50:
                    self.flag("trigger-overlap",a[0],a[3]["description"],
                              peer=[b[0],b[3]["description"]],similarity=round(score,2))
        pairs=itertools.product(self.testing.get("all-tests",[]),self.testing.get("focused-tests",[]))
        matched=0
        for index,(a,b) in enumerate(pairs):
            if index>=3000 or matched>=30:
                self.count("test-pair-limit")
                break
            if a[:2]!=b[:2] and overlap(a,b):
                self.flag("check-test-scope",a[0],a[1],peer=b[:2])
                matched+=1
        coverage="incomplete" if self.root_error or any(k!="excluded-or-link" for k in self.counts) else "bounded"
        return dict(schema="model-upgrade-doctor/1",files=self.files,findings=self.issues,
                    context_mentions=self.context,coverage=coverage,local_paths=self.opts.local_paths,
                    thorough=self.opts.thorough,
                    limits_and_skips=self.counts,review_required=True)


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        # Keep private inputs out of process output on malformed invocations.
        print(json.dumps({"coverage":"incomplete","error":"invalid-arguments-or-baseline","review_required":True}))
        raise SystemExit(2)


def main():
    parser=Arguments(description=__doc__,allow_abbrev=False)
    parser.add_argument("--thorough",action="store_true",help="Within the selected roots, check up to 14 directory levels and 16,384 characters per line.")
    parser.add_argument("--agent-lab",action="store_true",help="One selected workspace-relative target, no filenames or home scan.")
    parser.add_argument("--home",help="Actual local Codex home. No automatic home lookup.")
    for kind in ("project","skill","source"):
        parser.add_argument("--"+kind,action="append",default=[],help="Explicit local "+kind+" path. Repeat to add another.")
    for opt in ("plugins","notes","nested"):
        parser.add_argument("--"+opt,action="store_true")
    parser.add_argument("--local-paths",action="store_true",help="Include untrusted relative paths in the private report.")
    parser.add_argument("--target",default="",help="Compare literal model pins, without a network lookup.")
    parser.add_argument("--baseline",help="Prior JSON from this script with identical root order.")
    args=parser.parse_args()
    if not (args.home or args.project or args.skill or args.source):
        parser.error("Select --home, --project, --skill or --source.")
    if ((args.plugins or args.notes) and not args.home) or (args.nested and not args.project):
        parser.error("--plugins and --notes require --home. --nested requires --project.")
    if args.agent_lab:
        targets=args.project+args.skill+args.source
        if args.home is not None or args.local_paths or args.baseline is not None or len(targets)!=1:
            parser.error("invalid scope")
        requested=targets[0]
        parts=requested.replace("\\","/").split("/")
        if (not requested.strip() or requested.startswith(("/","\\","~")) or
                any(c in '<>:"|?*' or not c.isprintable() for c in requested) or
                any(DEVICE.match(part) for part in parts) or
                any(part==".." or part.endswith(" ") or (part!="." and part.endswith(".")) for part in parts)
                or (not args.project and Path(requested)==Path("."))):
            parser.error("invalid path")
    scan=Scan(args)
    for kind,values in [("home",[args.home] if args.home else []),("project",args.project),
                        ("skill",args.skill),("source",args.source)]:
        for i,value in enumerate(values,1):
            tag=kind+str(i)
            try:
                root=local_path(value)
                if args.agent_lab and not root.is_relative_to(Path.cwd()):
                    raise ValueError("outside workspace")
                scan.group(root,tag,kind)
            except (ValueError,OSError):
                scan.flag("invalid-or-linked-root",tag)
    result=scan.finish()
    if args.baseline:
        try:
            prev=json.loads(filebytes(local_path(args.baseline),8*MAX_FILE))
            if (prev["schema"]!=result["schema"] or prev["local_paths"]!=args.local_paths
                    or prev.get("thorough",False)!=args.thorough or not isinstance(prev["files"],dict)):
                raise ValueError
            old,new=prev["files"],result["files"]
            changed=[k for k in new.keys() & old.keys() if new[k]!=old[k]]
            result["diff"]={"new_paths":sorted(new.keys()-old.keys()),"missing_count":len(old.keys()-new.keys()),
                            "metadata_or_doc_changed":sorted(changed),"same_keys_do_not_prove_same_config":True}
        except (OSError,ValueError,KeyError,TypeError,RecursionError):
            parser.error("Baseline unavailable or incompatible.")
    print(json.dumps(result,ensure_ascii=True,sort_keys=True))
    if scan.root_error:
        raise SystemExit(2)


if __name__=="__main__":
    main()
