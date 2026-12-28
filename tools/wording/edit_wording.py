"""The wording editor: a page in your own browser with every text in Unveil, a box to change each one,
and a picture of the window it is in. It runs on this computer only.

    python tools/wording/edit_wording.py                 open the page
    python tools/wording/edit_wording.py --put FILE      put a saved list of changes into the code

Changes are kept in Unveil's data folder, not in the code, until they are put in.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(HERE), str(ROOT / "engine")]
import texts as T  # noqa: E402
from ir_datadir import app_data_dir  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SIZES = ([1500, 1000], [1100, 760])


def version():
    m = re.search(r'^VERSION = "([^"]+)"', (ROOT / "unveil/core.py").read_text(encoding="utf-8"), re.M)
    return m[1] if m else ""


def write(path, data):
    """All of it, or nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


# ================================================================ the changes
class Changes:
    """What was changed, kept by the text it replaces, so that it finds its place again in a newer Unveil."""

    def __init__(self, folder, root=ROOT):
        self.root, self.folder = Path(root), Path(folder)
        self.path = self.folder / "wording_changes.json"
        self.seen, self.changes = set(), []        # change: {file, where, nth, old, new}
        self.problem = ""
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.changes = self.checked(d)
            self.seen = {s for s in d.get("seen", []) if isinstance(s, str)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):
            kept = self.path.with_name(f"wording_changes.damaged-{int(time.time())}.json")
            try:
                os.replace(self.path, kept)
                self.problem = f"The list of changes was damaged. It is kept as {kept.name}, and a new one is started."
            except OSError as e:
                raise SystemExit(f"The list of changes can't be read: {e}") from e
        self.read()

    @staticmethod
    def checked(d):
        """The changes in a list from a file; ValueError if it is something else."""
        got = d.get("changes") if isinstance(d, dict) else None
        if not isinstance(got, list):
            raise ValueError("this isn't a list of wording changes")
        out = []
        for c in got:
            if isinstance(c, dict) and all(isinstance(c.get(k), str) for k in ("file", "where", "old", "new")):
                out.append({"file": c["file"], "where": c["where"], "nth": c["nth"] if isinstance(c.get("nth"), int) else 0,
                            "old": c["old"], "new": c["new"]})
        return out

    def read(self):
        """Find the texts, and the place of each change among them."""
        self.entries = T.find(self.root)
        self.by_id = {e.id: e for e in self.entries}
        self.same = {}
        for e in self.entries:
            self.same.setdefault(e.text, []).append(e.id)
        self.place()

    def place(self):
        self.edits, self.done, self.lost = {}, [], []      # {id: change}, already in the code, no longer to be found
        taken = set()
        for c in self.changes:
            def free(text, near, c=c):
                got = [e for e in self.entries if e.text == text and e.id not in taken and e.file == c["file"]
                       and (e.where == c["where"] or not near)]
                got.sort(key=lambda e: abs(e.nth - c["nth"]))
                return got
            e = next(iter(free(c["old"], True)), None)
            if e is None and free(c["new"], True):
                e = free(c["new"], True)[0]
                taken.add(e.id)
                self.done.append((c, e.id))
                continue
            e = e or next(iter(free(c["old"], False)), None)
            if e is None:
                self.lost.append(c)
                continue
            taken.add(e.id)
            self.edits[e.id] = c

    def save(self):
        d = {"unveil": version(), "changes": self.changes, "seen": sorted(self.seen)}
        write(self.path, json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"))

    def set(self, id_, new):
        """(what makes it impossible, what to look at). Impossible wording isn't kept."""
        e = self.by_id[id_]
        new = new.replace("\r\n", "\n")
        bad, warn = T.problems(e, new)
        if bad:
            return bad, ""
        if new != e.text and not e.name:
            try:                                   # does it really fit into the code?
                T.change(e.file, T.read(self.root, e.file), {id_: new})
            except ValueError as x:
                return str(x).split(": ", 1)[-1][:1].upper() + str(x).split(": ", 1)[-1][1:] + ".", ""
        old = self.edits.pop(id_, None)
        if new == e.text:
            if old is not None:
                self.changes.remove(old)
        elif old is not None:
            old["new"] = new
            self.edits[id_] = old
        else:
            for c, i in list(self.done):           # it was changed before, and that is in the code
                if i == id_:
                    self.done.remove((c, i))
                    c["new"] = new
                    self.changes.remove(c)
                    self.changes.append(c)
                    self.edits[id_] = c
                    break
            else:
                c = {"file": e.file, "where": e.where, "nth": e.nth, "old": e.text, "new": new}
                self.changes.append(c)
                self.edits[id_] = c
        self.seen.add(id_)
        self.save()
        return "", warn

    def wanted(self, files=None):
        """{file: {id: new}} of what the editor can put in by itself."""
        out = {}
        for i, c in self.edits.items():
            e = self.by_id[i]
            if not e.name and (files is None or e.file in files):
                out.setdefault(e.file, {})[i] = c["new"]
        return out

    def put_in(self):
        """Put the changes into Unveil's own files. Everything is worked out before anything is written."""
        new = {f: T.change(f, T.read(self.root, f), w) for f, w in self.wanted().items()}
        if not new:
            return 0
        n = sum(map(len, self.wanted().values()))
        keep = self.folder / "wording_backup" / time.strftime("%Y-%m-%d %H.%M.%S")
        for f in new:
            write(keep / f, (self.root / f).read_bytes())
        self._write(new)
        self.read()
        return n

    def take_out(self):
        """Give the texts that were put in their old wording again; the changes stay in the list."""
        by_file = {}
        for c, i in self.done:
            by_file.setdefault(self.by_id[i].file, {})[i] = c["old"]
        self._write({f: T.change(f, T.read(self.root, f), w) for f, w in by_file.items()})
        n = len(self.done)
        self.read()
        return n

    def _write(self, new):
        before, written = {f: (self.root / f).read_bytes() for f in new}, []
        try:
            for f, src in new.items():
                write(self.root / f, src.encode("utf-8"))
                written.append(f)
        except OSError:
            for f in written:
                write(self.root / f, before[f])
            raise

    def add(self, changes):
        """Changes from a saved list, on top of these."""
        for c in changes:
            self.changes = [x for x in self.changes if (x["file"], x["where"], x["nth"], x["old"]) !=
                            (c["file"], c["where"], c["nth"], c["old"])] + [c]
        self.place()


# ================================================================ the pictures
class Worker:
    """One preview.py. Its libraries are loaded at once; Unveil itself is built when the wording is known."""

    def __init__(self, log):
        self.p = subprocess.Popen([sys.executable, "-u", str(HERE / "preview.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=log, text=True, encoding="utf-8", creationflags=NO_WINDOW)
        self.wording, self.heard = None, False

    def ask(self, q, limit=90):
        late = threading.Timer(limit, self.p.kill)
        late.daemon = True
        late.start()
        try:
            if not self.heard:
                self._line()
                self.heard = True
            self.p.stdin.write(json.dumps(q) + "\n")
            self.p.stdin.flush()
            return self._line()
        except (OSError, ValueError):
            return {"error": "The program that draws the pictures stopped."}
        finally:
            late.cancel()

    def _line(self):
        line = self.p.stdout.readline()
        if not line:
            raise OSError("ended")
        return json.loads(line)

    def close(self):
        try:
            self.p.stdin.close()                   # it tidies up and ends
        except OSError:
            pass
        late = threading.Timer(5, self.p.kill)
        late.daemon = True
        late.start()


class Pictures:
    def __init__(self, changes, folder):
        self.changes, self.folder = changes, Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log = open(self.folder / "wording_preview.log", "w", encoding="utf-8")  # noqa: SIM115
        self.lock = threading.Lock()
        self.sources = {}                          # {file: (its changes, its code with them)}
        self.now, self.spare = None, None
        self.setup = (None, None)
        self.index, self.index_problem = None, ""
        self.known = {}                            # {place in the address: picture}
        self.warm()

    def warm(self):
        if self.spare is None:
            self.spare = Worker(self.log)

    def restart(self):
        """The files have changed."""
        with self.lock:
            for w in (self.now, self.spare):
                if w:
                    w.close()
            self.now = self.spare = None
            self.sources, self.setup, self.index = {}, (None, None), None
            self.warm()
        threading.Thread(target=self.find_all, daemon=True).start()

    def _code(self, wanted):
        for f, w in wanted.items():
            if self.sources.get(f, (None,))[0] != w:
                self.sources[f] = (dict(w), T.change(f, T.read(ROOT, f), w))
        return {f: self.sources[f][1] for f in wanted}

    def _worker(self):
        """The one that shows the wording as it is now."""
        wanted = {f: w for f, w in self.changes.wanted().items() if f.endswith(".py")}
        wording = {i: t for w in self.changes.wanted().values() for i, t in w.items()}
        if self.now is None or self.now.wording != wording or self.now.p.poll() is not None:
            self.warm()
            new, self.spare = self.spare, None
            a = new.ask({"begin": {"edits": wording, "sources": self._code(wanted)}})
            self.warm()
            if a.get("error"):
                new.close()
                raise RuntimeError("Unveil's window couldn't be built with this wording. " + a["error"])
            if self.now:
                self.now.close()
            new.wording, self.now = wording, new
        return self.now

    def ask(self, q):
        with self.lock:
            try:
                a = self._worker().ask(q)
            except (RuntimeError, ValueError, OSError) as e:
                return {"error": str(e)}
            return self.with_address(a)

    def with_address(self, a):
        if a.get("image"):
            data = Path(a["image"]).read_bytes()
            key = secrets.token_hex(8)
            self.known[key] = data
            while len(self.known) > 30:
                self.known.pop(next(iter(self.known)))
            if Path(a["image"]).parent != self._setup_out():
                Path(a["image"]).unlink(missing_ok=True)
            a["image"] = f"/picture/{key}.png"
        return a

    def show(self, id_, size):
        e = self.changes.by_id[id_]
        if e.style in ("xaml", "ps") and sys.platform == "win32":
            return self.show_setup(e)
        on = ((self.index or {}).get("where") or {}).get(id_, [None, None])
        a = self.ask({"show": id_, "size": size, "on": on[0], "role": on[1]})
        if e.style in ("xaml", "ps") and a.get("image"):
            a["said"] = "The setup window can only be drawn on Windows, so this is only how the text looks."
        if e.name and id_ in self.changes.edits:
            a["said"] = "Shown with the old wording: this one is changed by hand later. " + (a.get("said") or "")
        return a

    # --- the setup window, which is PowerShell's
    def _setup_out(self):
        return self.folder / "wording_setup" / "out"

    def show_setup(self, e):
        with self.lock:
            wanted = {f: w for f, w in self.changes.wanted().items() if f.startswith("setup/") and not f.endswith(".py")}
            if self.setup[0] != wanted:
                try:
                    self.setup = (wanted, self._draw_setup(wanted))
                except (OSError, ValueError, subprocess.SubprocessError) as x:
                    return {"error": f"The setup window couldn't be drawn. {x}"}
            pages = self.setup[1]
        text = self.changes.edits.get(e.id, {}).get("new", e.text)
        parts = [re.escape(re.sub(r"\s+", " ", p)) for p in re.split(r"\{[^{}\n]*\}", T._plain(text) if e.style == "ps" else text)]
        rx = re.compile(".*?".join(parts).strip().replace(r"\ ", r"\s+"), re.S)
        for whole in (True, False):
            for p in pages:
                for t in p["texts"]:
                    if len("".join(parts)) > 2 and (rx.fullmatch(t["text"].strip()) if whole else rx.search(t["text"])):
                        return self.with_address(dict(p["answer"], rect=t["rect"], said=""))
        p = next((p for p in pages if p["title"] == text), None)
        said = "It is the title of this window." if p else "It appears at a moment that can't be shown here."
        return self.with_address(dict((p or pages[1])["answer"], rect=None, said=said))

    def _draw_setup(self, wanted):
        work = self.folder / "wording_setup"
        shutil.rmtree(work, ignore_errors=True)
        (work / "out").mkdir(parents=True)
        shutil.copytree(ROOT / "setup", work / "setup", ignore=shutil.ignore_patterns("*.txt", "__pycache__"))
        (work / "unveil").mkdir()
        shutil.copy(ROOT / "unveil/core.py", work / "unveil/core.py")
        shutil.copy(ROOT / "icon.png", work / "icon.png")
        for f, w in wanted.items():
            write(work / f, T.change(f, T.read(ROOT, f), w).encode("utf-8"))
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        r = subprocess.run([str(ps), "-NoProfile", "-Sta", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "setup_preview.ps1"),
                            str(work / "setup"), str(work / "out")], capture_output=True, text=True, errors="replace", timeout=90,
                           creationflags=NO_WINDOW)
        if r.returncode or not (work / "out/pages.json").exists():
            raise ValueError((r.stderr or r.stdout).strip()[-400:])
        pages = json.loads((work / "out/pages.json").read_text(encoding="utf-8-sig"))
        for p in pages:
            p["answer"] = {"image": str(work / "out" / f"{p['name']}.png"), "width": p["width"], "height": p["height"], "ratio": 2,
                           "title": p["title"], "screen": "", "cut": False}
        return pages

    # --- where every text is
    def find_all(self):
        """Look through every window once, in a program of its own. Kept until the code changes."""
        import hashlib
        h = hashlib.sha1((HERE / "preview.py").read_bytes() + (HERE / "texts.py").read_bytes())
        for f in T.files(ROOT):
            h.update((ROOT / f).read_bytes())
        path = self.folder / "wording_index.json"
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if d["of"] == h.hexdigest():
                self.index = d
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        w = Worker(self.log)
        a = w.ask({"begin": {"edits": {}, "sources": {}}})
        if not a.get("error"):
            a = w.ask({"scan": True}, 240)
        w.close()
        if a.get("error"):
            self.index_problem = a["error"]
            return
        a["of"] = h.hexdigest()
        write(path, json.dumps(a).encode("utf-8"))
        self.index = a

    def close(self):
        for w in (self.now, self.spare):
            if w:
                w.close()


# ================================================================ the page
class Editor:
    """What the page can ask for. Each returns something for JSON."""

    def __init__(self, folder):
        self.changes = Changes(folder)
        self.pictures = Pictures(self.changes, folder)
        self.lock = threading.RLock()
        threading.Thread(target=self.pictures.find_all, daemon=True).start()

    def get_texts(self, _q):
        c = self.changes
        import ast
        names = re.search(r"SCREENS = (\[.*?\)\])", (HERE / "preview.py").read_text(encoding="utf-8"), re.S)
        with self.lock:
            return {"version": version(), "entries": [e.as_dict() for e in c.entries], "kinds": T.KINDS,
                    "groups": [g for g in [*(g for g, _f in T.GROUPS), "Everything else"] if any(e.group == g for e in c.entries)],
                    "screens": ast.literal_eval(names[1]), "seen": sorted(c.seen & set(c.by_id)), "problem": c.problem, **self.get_state({})}

    def get_state(self, _q):
        c, i = self.changes, self.pictures.index
        with self.lock:
            return {"edits": {k: v["new"] for k, v in c.edits.items()}, "done": [{"id": i_, "old": d["old"]} for d, i_ in c.done],
                    "lost": c.lost, "where": i["where"] if i else None, "lists": i["lists"] if i else None,
                    "index_problem": self.pictures.index_problem}

    def set(self, q):
        with self.lock:
            bad, warn = self.changes.set(q["id"], str(q["text"]))
            return {"problem": bad, "warning": warn}

    def seen(self, q):
        with self.lock:
            (self.changes.seen.add if q["on"] else self.changes.seen.discard)(q["id"])
            self.changes.save()
            return {}

    def show(self, q):
        return self.pictures.show(q["id"], self.size(q))

    def screen(self, q):
        return self.pictures.ask({"screen": str(q["name"]), "size": self.size(q)})

    def click(self, q):
        return self.pictures.ask({"click": [float(v) for v in q["at"]]})

    def wheel(self, q):
        return self.pictures.ask({"wheel": [float(v) for v in q["at"]]})

    def put_in(self, _q):
        with self.lock:
            n = self.changes.put_in()
        self.pictures.restart()
        return {"n": n}

    def take_out(self, _q):
        with self.lock:
            n = self.changes.take_out()
        self.pictures.restart()
        return {"n": n}

    def add(self, q):
        with self.lock:
            got = Changes.checked(q["list"])
            self.changes.add(got)
            self.changes.save()
            return {"n": len(got)}

    @staticmethod
    def size(q):
        return q["size"] if q.get("size") in SIZES else SIZES[0]


def handler(editor, port_of):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_a):
            pass

        def _send(self, code, data, kind="application/json", **more):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                             "frame-ancestors 'none'")
            for k, v in more.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(data)

        def _ours(self):
            """Only the page itself may ask: not another website that is open in the same browser."""
            return self.headers.get("Host") in (f"127.0.0.1:{port_of()}", f"localhost:{port_of()}")

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if not self._ours():
                return self._send(403, b"{}")
            if path == "/":
                return self._send(200, (HERE / "page.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/icon.png":
                return self._send(200, (ROOT / "icon.png").read_bytes(), "image/png")
            if path == "/unveil-wording.json":
                with editor.lock:
                    c = editor.changes
                    data = json.dumps({"unveil": version(), "changes": c.changes}, ensure_ascii=False, indent=1).encode("utf-8")
                return self._send(200, data, Content_Disposition='attachment; filename="unveil-wording.json"')
            pic = re.fullmatch(r"/picture/([0-9a-f]+)\.png", path)
            if pic and pic[1] in editor.pictures.known:
                return self._send(200, editor.pictures.known[pic[1]], "image/png")
            return self._send(404, b"{}")

        def do_POST(self):
            what = self.path.strip("/")
            data = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20_000_000))
            if not self._ours() or self.headers.get("X-Unveil") != "wording":
                return self._send(403, b"{}")
            if what not in ("get_texts", "get_state", "set", "seen", "show", "screen", "click", "wheel", "put_in", "take_out", "add"):
                return self._send(404, b"{}")
            try:
                a = getattr(editor, what)(json.loads(data or b"{}"))
            except (KeyError, TypeError):
                a = {"error": "That text isn't here any more. Load the page again."}
            except (ValueError, OSError) as e:
                a = {"error": f"{e}"}
            return self._send(200, json.dumps(a, ensure_ascii=False).encode("utf-8"))
    return Handler


def serve(folder, port=0):
    """(the server, the editor). The caller runs serve_forever."""
    editor = Editor(folder)
    server = None
    for p in ([port] if port else [8765, 0]):      # the same address each time, if it is free
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", p), handler(editor, lambda: server.server_address[1]))
            break
        except OSError:
            if not p or port:
                raise
    server.daemon_threads = True
    return server, editor


def put_list(path):
    """For whoever works on the code: put a saved list in, and say what is left to do by hand."""
    work = Path(tempfile.mkdtemp(prefix="unveil_wording_"))
    c = Changes(work)
    c.add(Changes.checked(json.loads(Path(path).read_text(encoding="utf-8"))))
    hand = [(i, d) for i, d in c.edits.items() if c.by_id[i].name]
    print(f"{len(c.done)} were in the code already.")
    olds = [d["old"] for d in c.edits.values()]
    lost = list(c.lost)
    n = c.put_in()
    print(f"{n} put in. Look at them with git diff; the old files are in {work}.")
    for d in lost:
        print(f"NOT FOUND  {d['file']} {d['where']}\n    {d['old']!r}\n    {d['new']!r}")
    for i, d in hand:
        print(f"BY HAND  {d['file']} {d['where']}: Unveil also finds things by this name\n    {d['old']!r}\n    {d['new']!r}")
    tests = (ROOT / "tests/run_tests.py").read_text(encoding="utf-8").splitlines()
    for o in dict.fromkeys(olds):
        for part in re.split(r"\{[^{}\n]*\}|\n", o):
            at = [k + 1 for k, ln in enumerate(tests) if len(part.strip()) > 5 and part.strip() in ln]
            if at:
                print(f"TEST  tests/run_tests.py {', '.join(map(str, at[:12]))} has {part.strip()!r}")
    return 0


def main(argv):
    if sys.version_info < (3, 12):
        print("The wording editor needs Python 3.12 or newer. Unveil's setup can install Python 3.13.")
        return 1
    if argv[:1] == ["--put"]:
        return put_list(argv[1])
    folder = app_data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    print("Starting the wording editor...")
    server, editor = serve(folder)
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"\nThe page is at  {address}\nLeave this window open while you use it, and close it when you have finished.")
    if "--quiet" not in argv:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        editor.pictures.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
