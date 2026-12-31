"""BUILD-011D-R2 one-shot hosted Linux qualification; no production authority.
Derived validators from accepted R1-C5; never print raw command output.
Only invoke via reviewed first-creation GitHub Actions workflow.
"""
import base64
import csv
import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

MAIN = "59da96dc107ea1014cbc88190e994cc7cc4ab7ff"

TREE = "80913e42bb47ad0c518533fdad54d678d8101edb"

PARENT = "daf442d2398d045e962ee8a9f1f9d38d76e00e77"

SIGNED = "a53ccb9eee67ce5aeed354a1aafa219dc0c0ae3c"

TAG = "v0.1.0.dev1"

TAG_OBJECT = "e2b4d2fdbbcb496e42725acd039ee61568c283ee"

PREVIEW = "842bad9dda3b9963fea3d5de0a6ff9674598b9fc"

PREVIEW_TREE = "62b74bd3736069fb89195bff9e32310d945ca006"

LOCK = "1d09eb68dbfb4ecb2d30b2c3e5977deb5fa471cfc5158491d04ae08fd26019bc"

VERSION = "0.1.0.dev1"

WHEEL = "retryledger-0.1.0.dev1-py3-none-any.whl"

SDIST = "retryledger-0.1.0.dev1.tar.gz"

DI = "retryledger-0.1.0.dev1.dist-info/"

RELEASE = {
    WHEEL: ("66c1d4458fd14bfb38206cb37ec9f1f0a16b157128ace0a2eb5d88ba2acd0790", 68389),
    SDIST: ("30998800dd706f5b26b11d3f96728c7e06f865edbb1e80ee605883c61ea6cb66", 121469),
}

EVENTS = ["REGISTERED", "CLAIM_ACQUIRED", "EXECUTION_STARTED", "EXECUTION_UNKNOWN",
          "CLAIM_ACQUIRED", "RECONCILIATION_STARTED", "RECONCILIATION_COMPLETED"]

DEMO = dict(initial="UNKNOWN", recovered="CONFIRMED", writes=1, lookups=1, events=EVENTS)

MISSING_TYPER = "Typer unavailable. Omit --typer or install the cli extra.\n"

MAX_ARCHIVE = 32 * 1024 * 1024

class Stop(Exception):
    def __init__(self, code, status="FAIL"):
        super().__init__(code)
        self.code, self.status = code, status

def require(condition, code, status="FAIL"):
    if not condition:
        raise Stop(code, status)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def filehash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def gitblob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()

def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()

def safe_name(name):
    p = PurePosixPath(name)
    parts = name.split("/")
    require(bool(name) and not name.startswith("/") and "\\" not in name and
            all(x not in ("", ".", "..") and not x.endswith((" ", ".")) and
                not re.search(r'[<>:"|?*\x00-\x1f]', x) and
                not re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])", x.split(".")[0])
                for x in parts) and p.as_posix() == name, "UNSAFE_ARCHIVE_PATH")
    return name

def safe_zip(path):
    require(path.stat().st_size <= MAX_ARCHIVE, "ZIP_SIZE_LIMIT")
    result, seen = {}, set()
    with zipfile.ZipFile(path) as z:
        require(sum(i.file_size for i in z.infolist()) <= MAX_ARCHIVE, "ZIP_EXPANDED_SIZE_LIMIT")
        for i in z.infolist():
            name = safe_name(i.filename.rstrip("/") if i.is_dir() else i.filename)
            require(name.casefold() not in seen, "DUPLICATE_ZIP_MEMBER")
            seen.add(name.casefold())
            mode = stat.S_IFMT(i.external_attr >> 16)
            require(mode in (0, stat.S_IFREG, stat.S_IFDIR) and not i.flag_bits & 1,
                    "ZIP_SPECIAL_OR_ENCRYPTED_MEMBER")
            if not i.is_dir():
                result[name] = z.read(i)
    return result

def write_map(data, root):
    root.mkdir()
    for name, value in data.items():
        p = root / safe_name(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("xb") as fp:
            fp.write(value)

def source_map(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}

def metadata(raw):
    return BytesParser(policy=policy.default).parsebytes(raw)

def req_normal(r):
    # PEP 508 in these exact, verified project records: whitespace/quote order
    # and comma-separated simple version specifiers are non-significant.
    r = re.sub(r"\s+", "", str(r)).replace('"', "'")
    core, sep, mark = r.partition(";")
    m = re.fullmatch(r"([A-Za-z0-9_.-]+)(.*)", core)
    require(m is not None, "METADATA_REQUIREMENT_SYNTAX")
    return canonical(m[1]) + ",".join(sorted(m[2].split(","))) + (sep + mark if sep else "")

def check_metadata(raw, src):
    m = metadata(raw)
    spec = tomllib.loads(src["pyproject.toml"].decode())["project"]
    require(m["Name"] == "retryledger" and m["Version"] == VERSION and
            req_normal("python"+str(m["Requires-Python"])) == req_normal("python"+spec["requires-python"]) and
            m["Summary"] == spec["description"] and m["License-Expression"] == "Apache-2.0",
            "PACKAGE_METADATA_IDENTITY")
    require(set(m.get_all("License-File", [])) == {"LICENSE", "NOTICE"} and
            set(m.get_all("Classifier", [])) == set(spec["classifiers"]) and
            set(m.get_all("Provides-Extra", [])) == {"cli"} and
            {x.replace(", ", ",", 1) for x in m.get_all("Project-URL", [])} ==
            {f"{k},{v}" for k, v in spec["urls"].items()}, "PACKAGE_METADATA_FIELDS")
    expected = list(spec["dependencies"]) + [r + "; extra == 'cli'" for r in spec["optional-dependencies"]["cli"]]
    require({req_normal(r) for r in m.get_all("Requires-Dist", [])} ==
            {req_normal(r) for r in expected}, "PACKAGE_DEPENDENCY_METADATA")
    require(raw.replace(b"\r\n", b"\n").partition(b"\n\n")[2].rstrip(b"\n") ==
            src["README.md"].replace(b"\r\n", b"\n").rstrip(b"\n"),
            "PACKAGE_README_MISMATCH")
    return m

def check_wheel(path, src):
    z = safe_zip(path)
    modules = {n.removeprefix("src/"): v for n, v in src.items() if n.startswith("src/retryledger/")}
    extras = {DI + "METADATA", DI + "WHEEL", DI + "RECORD",
              DI + "licenses/LICENSE", DI + "licenses/NOTICE"}
    require(set(z) == set(modules) | extras, "WHEEL_PAYLOAD_SCOPE")
    require(all(z[n] == v for n, v in modules.items()), "WHEEL_SOURCE_BYTES")
    require(all(z[DI + "licenses/" + n] == src[n] for n in ("LICENSE", "NOTICE")),
            "WHEEL_LICENSE_BYTES")
    check_metadata(z[DI + "METADATA"], src)
    w = metadata(z[DI + "WHEEL"])
    require(w["Root-Is-Purelib"] == "true" and w.get_all("Tag") == ["py3-none-any"],
            "WHEEL_TAG")
    rows = list(csv.reader(io.StringIO(z[DI + "RECORD"].decode("utf-8"))))
    require(all(len(row) == 3 for row in rows) and len(rows) == len(z) and
            {row[0] for row in rows} == set(z), "WHEEL_RECORD_SCOPE")
    for n, digest, size in rows:
        if n == DI + "RECORD":
            require(not digest and not size, "WHEEL_RECORD_SELF")
        else:
            encoded = base64.urlsafe_b64encode(hashlib.sha256(z[n]).digest()).decode().rstrip("=")
            require(digest == "sha256=" + encoded and size == str(len(z[n])), "WHEEL_RECORD_DIGEST")
    return z

def valid_https(url, hosts):
    u = urllib.parse.urlsplit(url)
    require(u.scheme == "https" and u.hostname in hosts and not u.username and
            not u.password and u.port in (None, 443) and not u.query and not u.fragment,
            "UNTRUSTED_HTTPS_URL")
    return u

class Redirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        valid_https(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url, hosts, limit=MAX_ARCHIVE):
    valid_https(url, hosts)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirect(hosts))
    req = urllib.request.Request(url, headers={"User-Agent": "RetryLedger-011D-R2-qualification"})
    try:
        with opener.open(req, timeout=40) as r:
            valid_https(r.geturl(), hosts)
            data = r.read(limit + 1)
            require(len(data) <= limit, "HTTP_RESPONSE_LIMIT")
            return data, r.status
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Stop("OFFICIAL_HTTPS_UNAVAILABLE", "BLOCKED") from exc

def validate_pypi(j, preview):
    info = j["info"]
    project = tomllib.loads(preview["pyproject.toml"].decode())["project"]
    require(info["name"].lower() == "retryledger" and info["version"] == VERSION and
            req_normal("python"+info["requires_python"]) == req_normal("python"+project["requires-python"]) and not info.get("yanked"),
            "PYPI_PROJECT_IDENTITY")
    require(info["description"].replace("\r\n", "\n").rstrip("\n") ==
            preview["README.md"].decode().replace("\r\n", "\n").rstrip("\n"), "PYPI_DESCRIPTION_IDENTITY")
    require(set(info["classifiers"]) == set(project["classifiers"]) and info["project_urls"] == project["urls"],
            "PYPI_PROJECT_METADATA")
    reqs = project["dependencies"] + [r + "; extra == 'cli'" for r in project["optional-dependencies"]["cli"]]
    require({req_normal(r) for r in info["requires_dist"]} == {req_normal(r) for r in reqs},
            "PYPI_REQUIREMENTS")
    files = {f["filename"]: f for f in j["urls"]}
    require(len(j["urls"]) == len(files) == 2 and set(files) == set(RELEASE), "PYPI_RELEASE_FILE_SET")
    for name, (digest, size) in RELEASE.items():
        f = files[name]
        u = valid_https(f["url"], {"files.pythonhosted.org"})
        require(u.path.endswith("/" + name) and f["digests"]["sha256"] == digest and
                f["size"] == size and f["yanked"] is False and
                f["packagetype"] == ("bdist_wheel" if name == WHEEL else "sdist"),
                "PYPI_ARTIFACT_MISMATCH")
    return files

def check_report(report, files):
    require(report["version"] == "1", "PIP_REPORT_SCHEMA")
    result = {}
    for item in report["install"]:
        m = item["metadata"]
        name = canonical(m["name"])
        require(name not in result and not item.get("is_direct") and
                not item.get("is_yanked"), "PIP_REPORT_ORIGIN")
        d = item["download_info"]
        url = d["url"]
        u = valid_https(url, {"files.pythonhosted.org"})
        digest = d["archive_info"]["hashes"]["sha256"]
        require(u.path.endswith(".whl") and re.fullmatch(r"[a-f0-9]{64}", digest),
                "PIP_REPORT_WHEEL_HASH")
        require(bool(re.fullmatch(r"[a-z0-9.-]+", name)) and
                bool(re.fullmatch(r"[A-Za-z0-9.+!_-]+", m["version"])), "PIP_REPORT_NAME_VERSION")
        if name == "retryledger":
            require(item["requested"] is True and m["version"] == VERSION and
                    url == files[WHEEL]["url"] and digest == RELEASE[WHEEL][0],
                    "PIP_REPORT_PREVIEW_MISMATCH")
        else:
            require(item["requested"] is False, "PIP_REPORT_UNEXPECTED_REQUEST")
        result[name] = {"version": m["version"], "sha256": digest, "origin": "files.pythonhosted.org"}
    require("retryledger" in result and "httpx" in result and "pydantic" in result and
            "typer" not in result, "PIP_REPORT_DEPENDENCIES")
    return result

def check_demo(value):
    require(value == DEMO, "DEMO_CONTRACT")

RUNTIME = r"""
import json, sqlite3, sys, platform, site
from pathlib import Path
assert sys.flags.optimize == 0 and sys.prefix != sys.base_prefix
assert not site.ENABLE_USER_SITE
assert sys.implementation.name == "cpython" and sys.platform == "linux"
assert sys.version_info[:3] == (3, 14, 11)
assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve()
if sys.argv[2] != "-":
    assert Path(sys.base_prefix).resolve() == Path(sys.argv[2]).resolve()
with sqlite3.connect(":memory:") as d:
    v, src = d.execute("select sqlite_version(), sqlite_source_id()").fetchone()
assert v == sqlite3.sqlite_version and src
print(json.dumps(dict(python=platform.python_version(),sqlite=v,source_id=src,
                      threadsafety=sqlite3.threadsafety,os=platform.system())))
"""

ORIGIN = r"""
import importlib.metadata as md, importlib.util, json, site, sys, sqlite3
from pathlib import Path
import retryledger, httpx, pydantic
from retryledger.sdk import Client
from retryledger.config.settings import Settings
from retryledger.domain.lifecycle import State
from retryledger.infrastructure.storage._database import _require_wal_fix
assert not site.ENABLE_USER_SITE and sys.flags.optimize == 0
prefix, expected, lane, extra = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], sys.argv[4]
assert Path(sys.prefix).resolve() == prefix and sys.prefix != sys.base_prefix
assert Path(retryledger.__file__).resolve() == expected / "retryledger" / "__init__.py"
for m in (httpx,pydantic):
    assert Path(m.__file__).resolve().is_relative_to(prefix)
assert md.version("retryledger") == "0.1.0.dev1"
d = md.distribution("retryledger")
assert Path(d.locate_file("")).resolve().is_relative_to(prefix)
if lane != "source":
    assert not any(x and Path(x).resolve().is_relative_to(Path(sys.argv[5]).resolve()) for x in sys.path)
assert (importlib.util.find_spec("typer") is not None) == (extra == "yes")
_require_wal_fix()
if lane == "preview":
    assert all(not hasattr(retryledger,n) for n in ("Client","Settings","State","Effect","OperationResult","RetryLedgerError","explain"))
    assert importlib.util.find_spec("retryledger.testing") is None
else:
    import retryledger as rl
    from retryledger import providers, errors, testing
    from importlib import import_module
    groups = [
        (rl, {"sdk":["Client"],"domain.operation":["OperationResult"],"config.settings":["Settings"],
              "domain.lifecycle":["State","Effect"],"domain.errors":["RetryLedgerError"],"_guidance":["explain"]}),
        (providers, {"infrastructure.providers._transport":["Bearer"],"infrastructure.providers.generic":["GenericHTTP"],
                     "infrastructure.providers.hubspot":["HubSpotContacts"]}),
        (errors, {"application.execution":["OutcomeUncommitted"],"application.recovery":["ReconciliationError","RecoveryUncommitted"],
                  "domain.errors":["OperationConflict","OperationError","RetryLedgerError","ValidationError"],
                  "infrastructure.providers._transport":["ProviderError"],
                  "ports.storage":["StaleSnapshot","StorageError","StorageIntegrityError","StorageUnavailable"]})]
    for facade, mapping in groups:
        for module, names in mapping.items():
            for name in names:
                assert name in facade.__all__ and getattr(facade,name) is getattr(import_module("retryledger."+module),name)
    with testing.lost_contact_response() as demo:
        payload = {"properties":{"email":"ada@example.invalid"}}
        first = demo.client.execute("signup-1",payload)
        client = demo.reopen()
        recovered = client.reconcile(first.operation_id)
        assert first.state is State.UNKNOWN and recovered.state is State.CONFIRMED
        assert client.execute("signup-1",payload) == recovered and (demo.writes,demo.lookups)==(1,1)
        assert "cannot justify a resend" in rl.explain(first)
        assert "established completion" in rl.explain(recovered)
assert (expected/"retryledger"/"py.typed").is_file() == (lane != "preview")
if lane == "source":
    from urllib.parse import urlsplit
    from urllib.request import url2pathname
    direct=json.loads(d.read_text("direct_url.json"))
    u=urlsplit(direct["url"])
    assert u.scheme=="file" and not u.netloc and direct["dir_info"]["editable"] is True
    assert Path(url2pathname(u.path)).resolve()==expected.parent
else:
    assert d.read_text("direct_url.json") is None or lane != "preview"
    assert importlib.util.find_spec("retryledger.offline_agent_workflow") is None
print(json.dumps({"origin_verified":True,"legacy_imports":True,"modern_surface":lane!="preview","typer":extra=="yes"}))
"""

HOOK = r"""
import atexit, json, os, sys
from pathlib import Path
_hits = []
def _deny(event, args):
    if event.startswith("socket.") or event in ("subprocess.Popen","os.system","os.startfile"):
        _hits.append(event)
        raise RuntimeError("011D Python audit guard denied external action")
sys.addaudithook(_deny)
@atexit.register
def _report():
    Path(os.environ["RL011D_R2_MARKER"]+"."+str(os.getpid())).write_text(json.dumps(_hits),encoding="utf-8")
"""

METADATA_HOOK = HOOK.replace(
    'def _deny(event, args):\n',
    'def _deny(event, args):\n    if event == "socket.gethostname":\n'
    '        _hits.append("allowed:socket.gethostname")\n        return\n',
    1,
)

METADATA_CONTROL = r"""
import socket, sys
assert socket.gethostname()  # No hostname value is printed or stored.
try:
    socket.getaddrinfo("example.invalid",80)
except RuntimeError:
    pass
else:
    raise AssertionError("DNS guard missing")
for event in ("socket.connect","subprocess.Popen"):
    try:
        sys.audit(event)  # Synthetic event: no actual connection or child process.
    except RuntimeError:
        pass
    else:
        raise AssertionError("guard missing: "+event)
"""

REPO = "AdraYesus/retryledger"
BRANCH = "refs/heads/qual/build011d-r2-linux"
ADDITIONS = {
    ".github/workflows/build-011d-r2-linux.yml",
    "tools/qualification/build011d_r2_linux.py",
}
C5_REPORTED_SHA256 = "38a8d0135dfcad0f7654b77b75319125d414ad88b51c69bc623c0c34fa255ea1"
RUNTIME_NAMES = set("httpx pydantic anyio idna typing-extensions certifi httpcore h11 annotated-types pydantic-core typing-inspection".split())
BUILD_NAMES = set("hatchling packaging pathspec pluggy tomlkit trove-classifiers".split())
HOSTS = {"files.pythonhosted.org"}
CLEAN_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR")
INVENTORY = """
import importlib.metadata as m,json
print(json.dumps([[d.metadata['Name'],d.version] for d in m.distributions()]))
"""
SELECT = """
import json,sys
from pip._vendor.packaging.tags import sys_tags
from pip._vendor.packaging.utils import parse_wheel_filename
rank={t:i for i,t in enumerate(sys_tags())}
result={}
for n,(version,names) in json.load(sys.stdin).items():
    matches=[]
    for filename in names:
        name,v,build,tags=parse_wheel_filename(filename)
        assert name==n and str(v)==version
        best=min((rank[t] for t in tags if t in rank),default=None)
        if best is not None: matches.append((best,filename))
    assert matches, 'No compatible locked wheel'
    matches.sort()
    assert len(matches)==1 or matches[0][0]<matches[1][0], 'Ambiguous best locked wheel'
    result[n]=matches[0][1]
print(json.dumps(result))
"""
STRICT_CONTROL = """
import socket,sys
for event, call in (
    ("socket.getaddrinfo", lambda: socket.getaddrinfo("example.invalid",80)),
    ("socket.connect", lambda: sys.audit("socket.connect")),
    ("subprocess.Popen", lambda: sys.audit("subprocess.Popen")),
    ("socket.gethostname", socket.gethostname),
):
    try: call()
    except RuntimeError: pass
    else: raise AssertionError("guard did not deny")
"""
STRICT_EVENTS = ["socket.getaddrinfo","socket.connect","subprocess.Popen","socket.gethostname"]


def lock_closures(data):
    require(sha(data)==LOCK,"SIGNED_LOCK_HASH")
    records=tomllib.loads(data.decode())["package"]
    indexed={p["name"]:p for p in records}
    require(len(records)==len(indexed)==89,"LOCK_PACKAGE_SCOPE")
    def closure(roots, expected):
        seen=set()
        pending=list(roots)
        while pending:
            name=pending.pop()
            if name in seen: continue
            require(name in indexed and name in expected,"LOCK_CLOSURE_SCOPE")
            p=indexed[name]
            require(p["source"]=={"registry":"https://pypi.org/simple"} and p["wheels"],
                    "LOCK_REGISTRY_OR_WHEEL")
            seen.add(name)
            for dep in p.get("dependencies",[]):
                require(set(dep)=={"name"},"LOCK_DEPENDENCY_EDGE")
                pending.append(dep["name"])
        require(seen==expected,"LOCK_CLOSURE_MISMATCH")
        return {n:indexed[n] for n in sorted(seen)}
    project=indexed["retryledger"]
    require(project["version"]==VERSION and project["dependencies"]==[{"name":"httpx"},{"name":"pydantic"}],
            "LOCK_PROJECT_DEPENDENCIES")
    return closure(["httpx","pydantic"],RUNTIME_NAMES),closure(["hatchling"],BUILD_NAMES)


def wheel_records(packages):
    result={}
    for name,p in packages.items():
        files={}
        for w in p["wheels"]:
            u=valid_https(w["url"],HOSTS)
            filename=safe_name(u.path.rsplit("/",1)[-1])
            require(u.path.startswith("/packages/") and filename.endswith(".whl") and
                    filename not in files and re.fullmatch(r"sha256:[a-f0-9]{64}",w["hash"]) and
                    type(w["size"]) is int and 0<w["size"]<=MAX_ARCHIVE,"LOCK_WHEEL_RECORD")
            files[filename]=w
        result[name]=files
    return result


def api(path):
    data,_=fetch("https://api.github.com/repos/"+REPO+"/"+path,{"api.github.com"},2*1024*1024)
    return json.loads(data)


def signed(obj):
    v=obj["verification"]
    require(v["verified"] is True and v["reason"]=="valid","GITHUB_SIGNATURE_NOT_VERIFIED")
    return True


def event_identity(env, event, head):
    require(env.get("GITHUB_ACTIONS")=="true" and env.get("GITHUB_REPOSITORY")==REPO and
            env.get("GITHUB_REF")==BRANCH and env.get("GITHUB_EVENT_NAME")=="push" and
            env.get("GITHUB_RUN_ATTEMPT")=="1" and env.get("GITHUB_SHA")==head and
            event.get("created") is True and event.get("deleted") is False and
            event.get("forced") is False and event.get("ref")==BRANCH and
            event.get("before")=="0"*40 and event.get("after")==head and
            event.get("repository",{}).get("full_name")==REPO,"ONE_SHOT_EVENT")


class Qualifier:
    def __init__(self, work):
        self.work=work
        self.repo=Path.cwd().resolve()
        self.env={k:os.environ[k] for k in CLEAN_ENV_KEYS if k in os.environ}
        home=work/"home"
        home.mkdir()
        self.env.update(HOME=str(home),XDG_CONFIG_HOME=str(home),XDG_CACHE_HOME=str(home),
                        PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1",PIP_CONFIG_FILE=os.devnull,
                        PIP_NO_INPUT="1",PIP_DISABLE_PIP_VERSION_CHECK="1",PIP_KEYRING_PROVIDER="disabled",
                        PIP_NO_CACHE_DIR="1",PIP_RETRIES="0",PIP_TIMEOUT="30",PIP_ONLY_BINARY=":all:",
                        PIP_NO_INDEX="1",UV_OFFLINE="1",GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
        self.stage="D01"
        self.report={
            "schema":"retryledger-011d-r2-v1","timestamp":datetime.now(timezone.utc).isoformat(),
            "main":MAIN,"main_tree":TREE,"preview":PREVIEW,"preview_tree":PREVIEW_TREE,
            "preview_tag_object":TAG_OBJECT,"lock_sha256":LOCK,
            "windows_c5_reported_sha256":C5_REPORTED_SHA256,
            "windows_c5_independent_file_verification":False,
            "windows_disposition_retained":"PASS_WITH_MANAGED_WORKAROUND",
            "controls":{n:"NOT RUN" for n in ("D01","D02","D07_PUBLIC","D07_CANDIDATE","D07","D08","D09")},
            "observations":{},"steps":[],"rg_011":"OPEN","production":"HOLD",
            "release_authorized":False,
        }
        self.head=None
        self.artifacts={}
        self.archives={}
        self.runner_hash=filehash(Path(__file__).resolve())

    def run(self,label,args,cwd=None,env=None,expected=0,blocked=False,input=None):
        print("Checking "+label,flush=True)
        try:
            p=subprocess.run([str(x) for x in args],cwd=cwd or self.work,env=env or self.env,
                             input=input,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180,check=False)
        except (OSError,subprocess.TimeoutExpired) as exc:
            raise Stop("COMMAND_UNAVAILABLE_"+label,"BLOCKED") from exc
        step={"label":label,"exit":p.returncode}
        if p.returncode!=expected:
            error=(p.stdout+p.stderr).lower()
            patterns={"no_compatible_distribution":b"no matching distribution found",
                      "dependency_resolution":b"resolutionimpossible",
                      "network_or_tls":b"certificate verify failed",
                      "audit_denial":b"audit guard denied external action",
                      "assertion":b"assertionerror",
                      "missing_module":b"modulenotfounderror"}
            step["diagnostic_classes"]=[k for k,v in patterns.items() if v in error]
        self.report["steps"].append(step)
        require(p.returncode==expected,"COMMAND_EXIT_"+label,"BLOCKED" if blocked else "FAIL")
        require(len(p.stdout)<=MAX_ARCHIVE and len(p.stderr)<=MAX_ARCHIVE,"COMMAND_OUTPUT_LIMIT")
        return p

    def git(self,*args):
        return self.run("git_"+args[0],["git",*args],cwd=self.repo).stdout

    def gitstr(self,*args):
        return self.git(*args).decode().strip()

    def baseline(self,initial):
        require(self.gitstr("rev-parse","--show-toplevel")==str(self.repo),"GIT_ROOT")
        require(self.gitstr("remote","get-url","origin") in
                ("https://github.com/"+REPO,"https://github.com/"+REPO+".git"),"GIT_ORIGIN")
        head=self.gitstr("rev-parse","HEAD")
        event_identity(os.environ,json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()),head)
        require(self.gitstr("status","--porcelain","--untracked-files=all")=="","CHECKOUT_DIRTY")
        require(self.gitstr("show","-s","--format=%P",head)==MAIN,"QUALIFICATION_PARENT")
        changed=self.gitstr("diff","--name-status",MAIN,head).splitlines()
        require(len(changed)==2 and set(changed)=={"A\t"+x for x in ADDITIONS},"QUALIFICATION_CHANGE_SCOPE")
        require(self.gitstr("rev-parse",MAIN+"^{tree}")==TREE and
                self.gitstr("show","-s","--format=%P",MAIN)==PARENT+" "+SIGNED and
                self.gitstr("rev-parse","refs/tags/"+TAG)==TAG_OBJECT and
                self.gitstr("cat-file","-t",TAG_OBJECT)=="tag" and
                self.gitstr("rev-parse",TAG+"^{commit}")==PREVIEW and
                self.gitstr("rev-parse",PREVIEW+"^{tree}")==PREVIEW_TREE,"SIGNED_BASELINE_IDENTITY")
        require(api("git/ref/heads/main")["object"]["sha"]==MAIN and
                api("git/ref/tags/"+TAG)["object"]["sha"]==TAG_OBJECT and
                api("git/ref/heads/"+BRANCH.removeprefix("refs/heads/"))["object"]["sha"]==head,
                "REMOTE_REF_MOVED")
        issue=api("issues/6")
        require(issue["number"]==6 and issue["state"]=="open","RG011_GATE_CHANGED","BLOCKED")
        if initial:
            for h in (MAIN,SIGNED,PREVIEW,head):
                obj=api("commits/"+h)
                require(obj["sha"]==h,"GITHUB_COMMIT_IDENTITY")
                signed(obj["commit"])
            obj=api("git/tags/"+TAG_OBJECT)
            require(obj["sha"]==TAG_OBJECT and obj["tag"]==TAG and
                    obj["object"]["sha"]==PREVIEW and obj["object"]["type"]=="commit",
                    "GITHUB_TAG_IDENTITY")
            signed(obj)
            self.head=head
            self.report["observations"].update(qualification_commit=head,
                signatures="GitHub REST verification: valid (not independent local GPG/SSH verify)",
                changed_files=sorted(ADDITIONS),runner_sha256=self.runner_hash,
                workflow_sha256=filehash(self.repo/".github/workflows/build-011d-r2-linux.yml"))
        else:
            require(head==self.head and filehash(Path(__file__).resolve())==self.runner_hash,"RUNNER_CHANGED")

    def archive(self,label,commit):
        path=self.work/(label+".zip")
        path.write_bytes(self.git("archive","--format=zip",commit))
        data=safe_zip(path)
        records={}
        for row in self.git("ls-tree","-rz",commit).split(b"\0"):
            if not row: continue
            header,name=row.split(b"\t",1)
            mode,kind,digest=header.decode().split()
            require(mode in ("100644","100755") and kind=="blob","GIT_TREE_MEMBER")
            n=safe_name(name.decode())
            require(n not in records,"GIT_TREE_DUPLICATE")
            records[n]=digest
        require(set(data)==set(records) and all(gitblob(b)==records[n] for n,b in data.items()),
                "SIGNED_ARCHIVE_BYTES")
        self.artifacts[path]=filehash(path)
        self.report["observations"][label+"_tracked_files"]=len(data)
        return data

    def py(self,v):
        return v/"bin/python"

    def runtime(self,label,v):
        p=self.run(label,[self.py(v),"-I","-B","-c",RUNTIME,v,sys.base_prefix])
        r=json.loads(p.stdout)
        version=tuple(int(x) for x in r["sqlite"].split("."))
        self.report["observations"][label]=r
        require(r["threadsafety"]==3 and (version>=(3,51,3) or version in ((3,44,6),(3,50,7))),
                "UNSUPPORTED_LINKED_SQLITE","BLOCKED")
        require(r["python"]=="3.14.11" and r["os"]=="Linux","INCORRECT_RUNTIME")

    def venv(self,label,v,guide=False):
        interpreter=shutil.which("python3.14",path=self.env["PATH"]) if guide else sys.executable
        require(interpreter and Path(interpreter).resolve()==Path(sys.executable).resolve(),"MANAGED_LAUNCHER_IDENTITY","BLOCKED")
        self.run(label+"_venv",[interpreter,"-m","venv",v if not guide else ".venv"],cwd=v.parent,blocked=True)
        self.runtime(label+"_runtime",v)
        return v

    def site(self,v):
        p=self.run("site_path",[self.py(v),"-I","-B","-c","import sysconfig;print(sysconfig.get_path('purelib'))"])
        path=Path(p.stdout.decode().strip()).resolve()
        require(path.is_relative_to(v.resolve()),"VENV_SITE_ORIGIN")
        return path

    def installed_bytes(self,v,wheel):
        site=self.site(v)
        found={p.relative_to(site).as_posix() for p in (site/"retryledger").rglob("*") if p.is_file() and p.suffix!=".pyc"}
        want={n for n in wheel if n.startswith("retryledger/")}
        require(found==want and all((site/n).read_bytes()==wheel[n] for n in want),"INSTALLED_MODULE_BYTES")
        for n in wheel:
            if n.startswith(DI) and not n.endswith("/RECORD"):
                require((site/n).read_bytes()==wheel[n],"INSTALLED_METADATA_BYTES")
        return site

    def guarded(self,label,v,args,cwd,expected_events=(),metadata_only=False,expected=0):
        site=self.site(v)
        hook=site/"sitecustomize.py"
        require(not hook.exists(),"UNEXPECTED_SITECUSTOMIZE")
        marker=self.work/(label+".audit")
        temp=self.work/(label+".temp")
        temp.mkdir()
        env=dict(self.env,RL011D_R2_MARKER=str(marker),TMPDIR=str(temp),TMP=str(temp),TEMP=str(temp))
        try:
            hook.write_text(METADATA_HOOK if metadata_only else HOOK,encoding="utf-8")
            p=self.run(label,[self.py(v),"-I","-B",*args],cwd=cwd,env=env,expected=expected)
            markers=list(marker.parent.glob(marker.name+".*"))
            require(len(markers)==1 and markers[0].is_file(),"AUDIT_HOOK_NOT_OBSERVED")
            events=json.loads(markers[0].read_text())
            if metadata_only:
                require(all(e=="allowed:socket.gethostname" for e in events),"METADATA_EXTERNAL_ACTION")
            else:
                require(events==list(expected_events),"UNEXPECTED_PYTHON_EXTERNAL_ACTION")
            require(not any(temp.iterdir()),"DEMO_TEMP_RESOURCES_RETAINED")
            self.report["observations"][label+"_audit"]={"active":True,"events":events,"temp_empty":True}
            return p
        finally:
            hook.unlink(missing_ok=True)

    def inventory(self,v,expected):
        p=self.run("installed_inventory",[self.py(v),"-I","-B","-c",INVENTORY])
        items=json.loads(p.stdout)
        observed={canonical(n):v for n,v in items}
        require(len(observed)==len(items) and "pip" in observed and
                all(re.fullmatch(r"[a-z0-9.-]+",n) and re.fullmatch(r"[A-Za-z0-9.+!_-]+",x) for n,x in observed.items()),
                "INSTALLED_INVENTORY_FORMAT")
        require({n:x for n,x in observed.items() if n not in ("pip","setuptools")}==expected,"INSTALLED_INVENTORY_MISMATCH")
        return observed

    def interface(self,label,v,cwd,site,lane):
        self.guarded(label+"_guard",v,["-c",STRICT_CONTROL],cwd,STRICT_EVENTS)
        p=self.guarded(label+"_pip_check",v,["-m","pip","check"],cwd,metadata_only=True)
        require(p.stdout.strip()==b"No broken requirements found." and not p.stderr,"PIP_CHECK_OUTPUT")
        p=self.guarded(label+"_imports",v,["-c",ORIGIN,v,site,lane,"no",self.repo],cwd)
        result=json.loads(p.stdout)
        require(result=={"origin_verified":True,"legacy_imports":True,"modern_surface":lane!="preview","typer":False},
                "IMPORT_CONTRACT")
        self.report["observations"][label+"_imports"]=result
        p=self.guarded(label+"_demo",v,["-m","retryledger","demo"],cwd)
        require(not p.stderr,"DEMO_STDERR")
        check_demo(json.loads(p.stdout))
        self.report["observations"][label+"_demo"]=DEMO
        require({p.name for p in cwd.iterdir()}=={".venv"},"JOURNEY_DIRECTORY_RESIDUE")

    def public(self,preview,files,wheel):
        cwd=self.work/"public"
        cwd.mkdir()
        v=self.venv("public",cwd/".venv",guide=True)
        report=self.work/"public-pip-report.json"
        env=dict(self.env,PIP_NO_INDEX="0",PIP_INDEX_URL="https://pypi.org/simple",PIP_REPORT=str(report))
        self.run("public_guide_install",[self.py(v),"-m","pip","install","retryledger=="+VERSION],cwd=cwd,env=env,blocked=True)
        installed=check_report(json.loads(report.read_bytes()),files)
        self.artifacts[report]=filehash(report)
        self.report["observations"]["public_report"]={"sha256":filehash(report),"packages":installed}
        self.report["observations"]["public_inventory"]=self.inventory(v,{n:r["version"] for n,r in installed.items()})
        site=self.installed_bytes(v,wheel)
        self.interface("public",v,cwd,site,"preview")

    def locked_wheels(self,packages,selector):
        records=wheel_records(packages)
        request={n:[p["version"],list(records[n])] for n,p in packages.items()}
        p=self.run("select_locked_wheels",[self.py(selector),"-I","-B","-c",SELECT],
                   input=json.dumps(request).encode(),blocked=True)
        chosen=json.loads(p.stdout)
        require(set(chosen)==set(packages),"LOCKED_WHEEL_SELECTION_SCOPE")
        root=self.work/"locked-wheels"
        root.mkdir()
        paths={}
        total=0
        for name,filename in sorted(chosen.items()):
            require(filename in records[name],"LOCKED_WHEEL_SELECTION")
            w=records[name][filename]
            total+=w["size"]
            require(total<=80*1024*1024,"LOCKED_WHEEL_TOTAL_LIMIT")
            b,_=fetch(w["url"],HOSTS,w["size"])
            require(len(b)==w["size"] and sha(b)==w["hash"].removeprefix("sha256:"),"LOCKED_WHEEL_DIGEST")
            path=root/filename
            with path.open("xb") as f: f.write(b)
            self.artifacts[path]=sha(b)
            paths[name]=path
        self.report["observations"]["locked_wheels"]={n:{"version":packages[n]["version"],"filename":p.name,
                "sha256":self.artifacts[p]} for n,p in paths.items()}
        return paths

    def offline_install(self,label,v,paths,cwd):
        self.run(label,[self.py(v),"-m","pip","install","--no-index","--no-deps","--only-binary=:all:",*paths],cwd=cwd)

    def candidate(self,src):
        runtime,build=lock_closures(src["uv.lock"])
        spec=tomllib.loads(src["pyproject.toml"].decode())
        require(spec["build-system"]["build-backend"]=="hatchling.build" and
                spec["build-system"]["requires"]==["hatchling>=1.27,<2"],"LOCKED_BUILD_BACKEND")
        require(build["hatchling"]["version"]=="1.33.0","LOCKED_HATCHLING_VERSION")
        build_cwd=self.work/"build-env"
        build_cwd.mkdir()
        vb=self.venv("build",build_cwd/".venv")
        paths=self.locked_wheels(runtime|build,vb)
        self.offline_install("locked_build_tools",vb,[paths[n] for n in build],build_cwd)
        self.report["observations"]["build_inventory"]=self.inventory(vb,{n:p["version"] for n,p in build.items()})
        self.run("build_pip_check",[self.py(vb),"-I","-m","pip","check"],cwd=build_cwd)
        source=self.work/"signed-main"
        write_map(src,source)
        out=self.work/"candidate-dist"
        out.mkdir()
        self.run("one_locked_wheel_build",[self.py(vb),"-I","-B","-m","hatchling","build","-t","wheel","-d",out],cwd=source)
        require({p.name for p in out.iterdir()}=={WHEEL},"CANDIDATE_BUILD_OUTPUT")
        require(all((source/n).is_file() and (source/n).read_bytes()==b for n,b in src.items()),"BUILD_SOURCE_CHANGED")
        self.archives[source]={n:sha(b) for n,b in src.items()}
        artifact=out/WHEEL
        wheel=check_wheel(artifact,src)
        digest=filehash(artifact)
        require(digest!=RELEASE[WHEEL][0],"CANDIDATE_IS_PUBLIC_PREVIEW")
        self.artifacts[artifact]=digest
        self.report["observations"]["candidate_artifact"]={"sha256":digest,"size":artifact.stat().st_size,
            "purpose":"new Linux wheel from exact signed main; not Windows archive hash",
            "source_payload_verified":True,"uploaded":False}
        cwd=self.work/"candidate"
        cwd.mkdir()
        v=self.venv("candidate",cwd/".venv")
        self.offline_install("locked_runtime_install",v,[paths[n] for n in runtime],cwd)
        self.inventory(v,{n:p["version"] for n,p in runtime.items()})
        self.offline_install("candidate_wheel_install",v,[artifact],cwd)
        self.report["observations"]["candidate_inventory"]=self.inventory(v,{n:p["version"] for n,p in runtime.items()}|{"retryledger":VERSION})
        site=self.installed_bytes(v,wheel)
        direct=json.loads((site/DI/"direct_url.json").read_bytes())
        require(direct["url"]==artifact.as_uri() and direct["archive_info"]["hashes"]["sha256"]==digest,
                "CANDIDATE_DIRECT_URL_HASH")
        self.interface("candidate",v,cwd,site,"candidate")

    def execute(self):
        self.baseline(True)
        require(sys.platform=="linux" and platform.machine()=="x86_64" and sys.version_info[:3]==(3,14,11)
                and sys.implementation.name=="cpython" and sys.flags.optimize==0,"HOST_RUNTIME","BLOCKED")
        root=Path(os.environ["UV_PYTHON_INSTALL_DIR"]).resolve()
        require(Path(sys.executable).resolve().is_relative_to(root),"MANAGED_INTERPRETER_ORIGIN")
        self.report["observations"]["host"]={"os":"Linux","image":"ubuntu-24.04","machine":"x86_64",
                                               "python":"3.14.11","uv":"0.13.15","launcher":"selected uv-managed python3.14"}
        main=self.archive("main",MAIN)
        preview=self.archive("preview",PREVIEW)
        require(sha(main["uv.lock"])==LOCK,"SIGNED_LOCK_HASH")
        self.report["controls"]["D01"]="PASS"
        self.stage="D02"
        j,_=fetch("https://pypi.org/pypi/retryledger/"+VERSION+"/json",{"pypi.org"})
        files=validate_pypi(json.loads(j),preview)
        data,_=fetch(files[WHEEL]["url"],HOSTS,RELEASE[WHEEL][1])
        require((sha(data),len(data))==RELEASE[WHEEL],"PUBLIC_WHEEL_DIGEST")
        p=self.work/"public-artifact"
        p.mkdir()
        wheelpath=p/WHEEL
        wheelpath.write_bytes(data)
        self.artifacts[wheelpath]=sha(data)
        wheel=check_wheel(wheelpath,preview)
        self.report["observations"]["public_artifacts"]={n:{"sha256":d,"size":s,"bytes_checked":n==WHEEL} for n,(d,s) in RELEASE.items()}
        self.report["controls"]["D02"]="PASS"
        self.stage="D07_PUBLIC"
        self.public(preview,files,wheel)
        self.report["controls"][self.stage]="PASS"
        self.stage="D07_CANDIDATE"
        self.candidate(main)
        self.report["controls"][self.stage]="PASS"
        self.report["controls"]["D07"]="PASS"

    def preserve(self):
        self.baseline(False)
        require(all(p.is_file() and filehash(p)==digest for p,digest in self.artifacts.items()),"ARTIFACT_CHANGED")
        require(all((root/n).is_file() and filehash(root/n)==digest for root,files in self.archives.items() for n,digest in files.items()),"ARCHIVE_SOURCE_CHANGED")
        self.report["controls"]["D09"]="PASS"


def main():
    # No execution outside the one authorized hosted context.
    if os.environ.get("GITHUB_ACTIONS")!="true":
        print("BLOCKED: NOT_AUTHORIZED_HOSTED_CONTEXT",file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="retryledger-r2-",dir=os.environ["RUNNER_TEMP"]) as work:
        q=Qualifier(Path(work))
        stop=None
        try:
            q.execute()
        except Stop as exc:
            stop=exc
        except Exception:
            stop=Stop("UNEXPECTED_QUALIFICATION_ERROR")
        if stop:
            q.report["controls"][q.stage]=stop.status
            if q.stage.startswith("D07_"):
                q.report["controls"]["D07"]=stop.status
            q.report["stop"]={"stage":q.stage,"reason":stop.code,"status":stop.status}
        if q.head is not None:
            try:
                q.preserve()
            except Stop as exc:
                q.report["controls"]["D09"]=exc.status
                q.report["preservation_stop"]=exc.code
            except Exception:
                q.report["controls"]["D09"]="FAIL"
                q.report["preservation_stop"]="UNEXPECTED_PRESERVATION_ERROR"
        success=all(q.report["controls"][n]=="PASS" for n in ("D01","D02","D07","D09"))
        q.report["result"]="PASS" if success else (stop.status if stop else "FAIL")
        if q.report["controls"]["D09"]=="FAIL":
            q.report["result"]="FAIL"
        b=json.dumps(q.report,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()
        print("BEGIN SANITIZED BUILD-011D-R2 EVIDENCE",flush=True)
        print(b.decode(),flush=True)
        print("SHA256 "+sha(b),flush=True)
        print("END SANITIZED BUILD-011D-R2 EVIDENCE",flush=True)
        print("BUILD-011D-R2 "+q.report["result"]+" - STOP FOR REVIEW | RG-011 OPEN | production HOLD",flush=True)
        return 0 if success else 1


if __name__=="__main__":
    raise SystemExit(main())
