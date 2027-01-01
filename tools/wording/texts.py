"""Finds the texts in Unveil's code that people read, and puts new wording back in their place.
No Qt, no web page: see edit_wording.py for those.

A text is shown the way it is edited: "Open {files} photos in GIMP at once?". What is in braces is a
part that the program fills in; it stands for the code that was there, which is never touched.
"""
from __future__ import annotations

import ast
import hashlib
import io
import re
import sys
import tokenize
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
LINE = 118                                         # the longest line written into the code

# ---------------------------------------------------------------- where the texts are, as the page lists them
GROUPS = [
    ("Main window and start-up", "unveil/app unveil/boot unveil/python_screen unveil/pythons unveil/restore_window "
     "unveil/open_work unveil/notify unveil/skin_menu unveil/skins unveil/core Unveil.pyw"),
    ("Library", "unveil/library_tab unveil/library_view unveil/lens_filter_bar unveil/library_grid unveil/library_bottom unveil/date_list unveil/culling unveil/my_lenses unveil/lens_window unveil/library unveil/foldertree unveil/ir_thumbs unveil/batch unveil/batch_dialog "
     "unveil/edit_copy"),
    ("Library: albums and keywords", "unveil/album_list unveil/albums unveil/smart_albums unveil/smart_dialog unveil/stacks unveil/keyword_panel unveil/keywords"),
    ("Library: rename", "unveil/rename unveil/rename_dialog"),
    ("Library: people", "unveil/people unveil/people_window engine/ir_faces"),
    ("Library: map", "unveil/map_view unveil/places"),
    ("Compare and slideshow", "unveil/compare unveil/slideshow unveil/slides"),
    ("Clean", "unveil/clean_tab unveil/clean_log unveil/clean_words unveil/cleaner_logic unveil/fixes unveil/training unveil/train_bar unveil/leakmaps engine/ir_fixes unveil/dustmap engine/ir_hotpixel_fix"),
    ("Review", "unveil/review_tab unveil/review_util engine/ir_focus"),
    ("Develop", "unveil/develop_tab unveil/develop_common unveil/develop_layout unveil/develop_panels unveil/filmstrip "
     "unveil/develop_edits unveil/develop_store unveil/develop_tools unveil/develop_video unveil/edit_history "
     "unveil/hdr_view unveil/widgets unveil/grade_widgets unveil/video"),
    ("Develop: Look", "unveil/develop_look unveil/recipe engine/ir_color engine/ir_film engine/ir_ndvi engine/ir_grade"),
    ("Develop: Adjust", "unveil/develop_adjust unveil/develop_raw unveil/develop_noise unveil/develop_hdr "
     "unveil/ai_noise unveil/darktable engine/ir_noise engine/ir_denoise engine/ir_tone engine/ir_hdr engine/ir_gpu"),
    ("Develop: Crop and lens", "unveil/develop_crop unveil/develop_lens unveil/lenses engine/ir_lens unveil/hotspots unveil/hotspot_window unveil/hotspot_log engine/ir_hotspot unveil/leaks unveil/leak_window"),
    ("Develop: Retouch", "unveil/develop_retouch unveil/on_photo engine/ir_retouch engine/ir_fill engine/ir_redeye"),
    ("Develop: Masks", "unveil/develop_masks unveil/develop_smart unveil/smart_masks engine/ir_smart"),
    ("Export", "unveil/export_opts unveil/export_panel engine/ir_export engine/ir_tiff engine/ir_xmp engine/ir_meta"),
    ("Print", "unveil/print_window unveil/printing"),
    ("Combine", "unveil/combine_tab unveil/combine engine/ir_burst engine/ir_astro"),
    ("Settings", "unveil/settings_tab unveil/shortcut_panel unveil/shortcuts unveil/maplearn_panel engine/ir_maplearn "
     "unveil/self_test unveil/self_test_panel unveil/self_test_notice unveil/gimp unveil/gimp_plugin_template "
     "unveil/model_download unveil/models unveil/programs"),
    ("Settings: Updates", "updater/panel updater/versions updater/change_version Change_version"),
    ("Settings: MIDI controllers", "unveil/midi unveil/midi_control unveil/midi_map unveil/midi_panel"),
    ("Setup", "setup/window setup/installer setup/install_unveil Install_Unveil Start_Unveil"),
]
_GROUP = {f: g for g, fs in GROUPS for f in fs.split()}


def group_of(file):
    return _GROUP.get(re.sub(r"\.\w+$", "", file), "Everything else")


def files(root=ROOT):
    """Every file that holds texts, as paths from Unveil's folder."""
    root = Path(root)
    out = [*root.glob("unveil/*.py"), *root.glob("engine/*.py"), *root.glob("updater/*.py"), root / "unveil/gimp_plugin_template.txt",
           root / "Unveil.pyw", root / "setup/install_unveil.py", root / "setup/window.xaml", root / "setup/installer.ps1",
           root / "Install_Unveil.bat", root / "Start_Unveil.bat", root / "Change_version.bat"]
    out = [p.relative_to(root).as_posix() for p in out if p.is_file()]
    order = {f: i for i, f in enumerate(_GROUP)}
    return sorted(out, key=lambda f: (order.get(re.sub(r"\.\w+$", "", f), 999), f))


# ---------------------------------------------------------------- what is a text, and what kind
KINDS = {                                          # what the page calls them
    "button": "Button", "tick": "Tick box", "label": "Label", "heading": "Heading", "tip": "Tip", "title": "Window title",
    "message": "Message", "status": "Bottom line", "menu": "Menu", "error": "Error", "log": "Cleaning log",
    "field": "Grey text in a box", "reader": "For screen readers", "key": "Shortcut list", "tab": "Tab", "choice": "Choice in a list", "item": "In a list", "text": "Text",
}
_CALLS = {
    "button": "button _button QPushButton set_key_text addButton _block_btn",
    "tick": "QCheckBox QRadioButton toggle",
    "label": "QLabel hint title _label ElideLabel _slider SliderRow row addRow _row _list path_row setInformativeText addItem "
             "addItems insertItem setItemText setHeaderLabels",
    "heading": "Section _section _multi_section",
    "tip": "setToolTip set_tip setTabToolTip _tip setStatusTip",
    "title": "setWindowTitle getOpenFileName getOpenFileNames getSaveFileName getExistingDirectory",
    "status": "show_status say _say setPlainText showMessage set_message _set_info _busy note",
    "menu": "addAction addMenu QMenu addSection set_menu_label",
    "error": "RuntimeError ValueError OSError MidiError Stopped Exception FileNotFoundError Error PermissionError",
    "log": "log print _log",
    "field": "setPlaceholderText",
    "reader": "setAccessibleName setAccessibleDescription set_documentation",
    "key": "Action",
}
_KIND = {c: k for k, cs in _CALLS.items() for c in cs.split()}
_BOXES = {"information", "warning", "critical", "question", "getText", "getItem", "getInt"}
_KEYWORDS = {"tip": "tip", "label": "label", "title": "title", "text": "label", "note": "label"}
# what is given to these is never read by people
_NOT = set("""alog get pop setObjectName setProperty property getattr hasattr setattr startswith endswith replace encode decode
    compile add_argument add_parser add_subparsers ArgumentParser set_defaults execute executemany executescript _all _one _many
    glob rglob setdefault search match fullmatch sub findall find finditer findtext iter rfind index split rsplit partition
    rpartition strip lstrip rstrip count with_name with_suffix Path setStyleSheet set_style QColor open exit getLogger
    expandvars which find_tool import_module namedtuple pack unpack unpack_from calcsize fromhex strftime strptime isinstance
    require_version bind_key connect createMethodCall write_bytes getenv Popen run urlopen Request File save_state
    cvtColor set_attribution add_menu_path set_image_types QIcon icon tool_icon set_icon mkdtemp mkstemp splitter show_tool
    TypeVar Thread literal_eval add_procedure lookup_procedure SetCurrentProcessExplicitAppUserModelID""".split())
_NOT_KEYWORDS = set("""encoding errors name key prefix suffix kind help dest action metavar choices thread_name_prefix licence
    credit link default keys usage prog epilog description newline mode dtype timespec settings param on group""".split())
_NOT_NAMES = re.compile(r"(^|_)(re|regex|css|style|sql|url|urls|ext|exts|filters?|header|headers|agent|query|xml|xmp|magic)$", re.I)
# texts the rules above get wrong: {part of a file's name: what it starts with}. Never shown:
_SKIP = {
    "setup/install_unveil": ("title Unveil setup", "Running the Unveil self-test", "Starts Unveil with its", "Light check: reads",
                             "Microsoft", "Windows", "Start Menu", "Programs", "Desktop", "$s=(", "PySide6", "OpenCV", "Pillow", "Send2Trash"),
    "unveil/shortcuts": ("PgUp", "PgDown", "Esc", "Tab", "Backtab", "Shift+Backtab", "Del", "Ins", "Return", "Left", "Right", "Up", "Down",
                         "Home", "End", "Alt+F4"),
    "unveil/boot": ("Unveil-",), "unveil/pythons": ("ExecutablePath",), "unveil/cleaner_logic": ("IR Hotpixel Cleaner",),
    "unveil/widgets": ("Fusion",), "unveil/self_test.": ("Fonts", "Unveil-test-"), "unveil/midi_map": ("X-Touch Mini",),
    "unveil/export_opts": ("Artist", "Creator", "By-line", "Copyright", "Rights", "ColorSpace", "InteropIndex"),
    "unveil/models": ("User-Agent",), "unveil/programs": ("UninstallString", "Display", "InstallLocation", "Programs"), "unveil/develop_store": ("Path",),
}
# single words in engine/ that are shown as choices (elsewhere there, single words are code)
_CHOICES = {"engine/ir_color.py": ("RANGES", "_SC_RANGES"), "engine/ir_tone.py": ("TEQ_ZONES",),
            "engine/ir_burst.py": ("NOISE",), "engine/ir_astro.py": ("METHODS",)}
_CODE = re.compile(r"://|[\\=<>|#@^~]|;\S|^\s*[-.*/%]|%[A-Za-z]|\b(SELECT|INSERT|UPDATE|DELETE FROM|CREATE|PRAGMA|WHERE)\b|"
                   r"\w\(\)|\w_\w|\.(py|exe|json|bat)\b|::|^[\d\s.,x]+$")
_HTML = re.compile(r"</?(b|i|p|a|li|ul|br|h\d|span)\b[^>]*/?>")
MARK = re.compile(r"\{[a-z]+\.[a-z_0-9]+\}")       # {develop.pick}: a key, filled in by unveil/shortcuts.py
_ANY_MARK = re.compile(r"\{[^{}\n]*\}")


def _reads(value, ui, engine):
    """Is this something people read? ui: it is given to something that shows it."""
    if re.search(r"\b(PRIMARY KEY|REFERENCES|SELECT .* FROM|INSERT INTO|CREATE TABLE|IS NULL|IS NOT NULL)\b", value):
        return False
    v = _HTML.sub(" ", value)
    plain = _ANY_MARK.sub(" ", v)
    if not re.search(r"[^\W\d_]{2}", plain):
        return False
    if ui:
        return not re.fullmatch(r"[a-z]+([._]\w+)+", v) and not v.startswith(("#", "QPush", "QLabel"))
    if re.search(r"[^\W\d_]{2,}[,.:;!?)'\"]* +[(\"'\u2018]?[^\W\d_]", plain) and " " in plain.strip():
        return len(re.findall(r"[^\W\d_]{2,}", plain)) >= 2 and not (_CODE.search(plain) and not re.search(r"(\w+ ){4}", plain))
    if engine:
        return False
    if _CODE.search(plain):
        return False
    return bool(re.fullmatch(r"\s*[A-Z][a-z]+[-\w ]*[.:!?]*\s*", plain))


class Entry:
    """One text. text: as it is edited; tokens: {"files": {"code": "{len(files)}", "example": "12", "choice": ""}}."""

    def __init__(self, file, line, where, kind, text, tokens, start, end, **more):
        self.file, self.line, self.where, self.kind, self.text, self.tokens = file, line, where, kind, text, tokens
        self.start, self.end = start, end          # where it is in the file, in characters
        self.widget = ""
        self.name = ""                             # why its wording can't simply be changed, if so
        self.nth, self.id, self.inside, self.box, self.group = 0, "", "", None, group_of(file)
        self.__dict__.update(more)

    def example(self, text=None):
        """The text with something filled in."""
        def fill(m):
            t = self.tokens.get(m[1])
            return t["example"] if t else m[0]
        return re.sub(r"\{([^{}\n]*)\}", fill, self.text if text is None else text)

    def as_dict(self):
        return {"id": self.id, "file": self.file, "line": self.line, "where": self.where, "kind": self.kind, "text": self.text,
                "tokens": {k: {"example": t["example"], "choice": t["choice"]} for k, t in self.tokens.items()},
                "name": self.name, "group": self.group, "inside": self.inside, "nth": self.nth}


def problems(e, new):
    """(what makes this wording impossible, or "", what to look at, or "")."""
    if new == e.text:
        return "", ""
    if not new.strip():
        return "", "It is empty."
    used = re.findall(r"\{([^{}\n]*)\}", new)
    odd = [u for u in used if u not in e.tokens]
    rest = re.sub(r"\{[^{}\n]*\}", "", new)
    if odd:
        return f"{{{odd[0]}}} isn't one of the parts Unveil fills in here.", ""
    if re.findall(r"[{}]", rest) != re.findall(r"[{}]", re.sub(r"\{[^{}\n]*\}", "", e.text)):
        return "There is a { or } that doesn't belong to a part.", ""
    if e.style != "py" and "\n" in new and "\n" not in e.text:
        return "This text has to stay on one line.", ""
    if e.style == "bat" and re.search(r'[&|<>^%"]', re.sub(r"\{[^{}\n]*\}", "", new)):
        return 'This text can\'t have any of & | < > ^ % " in it.', ""
    if e.style in ("bat", "ps", "ps1") and re.search(r"[^\x00-\x7f]", _plain(new)):
        return "Setup can only show plain letters here, without accents or symbols.", ""
    warn = []
    gone = [t for t in e.tokens if t not in used]
    if gone:
        warn.append("Left out: " + ", ".join(f"{{{g}}}" for g in gone) + ".")
    twice = [t for t in e.tokens if used.count(t) > max(1, len(re.findall(re.escape("{" + t + "}"), e.text)))]
    if twice:
        warn.append("More than once: " + ", ".join(f"{{{g}}}" for g in twice) + ".")
    for side, what in ((r"^\s+", "at the start"), (r"\s+$", "at the end")):
        a, b = (re.search(side, t) for t in (e.text, new))
        if (a[0] if a else "") != (b[0] if b else ""):
            warn.append(f"The spaces {what} are different: it is joined to other text there.")
    return "", " ".join(warn)


def _plain(s):
    """Curly quotes and dashes as the setup files can hold them."""
    return s.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-", 0x2026: "..."})


# ================================================================ Python
_BETTER = {"plain_reason": "reason", "human_time": "time", "getattr": "text", "split": "text", "strftime": "date", "sum": "number",
           "basename": "file", "maps": "maps", "executable": "program", "splitlines": "text", "exc": "reason", "err": "reason"}
_SHORT = {"n": "number", "i": "number", "k": "number", "e": "reason", "p": "file", "f": "file", "s": "text", "t": "text", "m": "number"}


def _token_name(x):
    """A short, readable name for a filled-in part."""
    if isinstance(x, ast.IfExp):
        vals = [v.value for v in (x.body, x.orelse) if isinstance(v, ast.Constant) and isinstance(v.value, str)]
        word = re.sub(r"\W+", "", min((v for v in vals if v.strip()), key=len, default=""))
        return word[:12] or "text"
    if isinstance(x, ast.Name):
        return _BETTER.get(x.id, _SHORT.get(x.id, x.id)).strip("_").lower() if x.id != "APP_NAME" else "Unveil"
    if isinstance(x, ast.Attribute):
        return "Unveil" if x.attr == "APP_NAME" else _token_name(ast.Name(x.attr))
    if isinstance(x, ast.Call):
        fn = x.func
        if isinstance(fn, ast.Name) and fn.id in ("len", "int", "round", "str", "abs", "max", "min", "sorted") and x.args:
            return _token_name(x.args[0]) if not isinstance(x.args[0], ast.GeneratorExp) else "number"
        if isinstance(fn, ast.Attribute) and fn.attr in ("join", "strip", "lower", "upper", "capitalize", "title", "format", "get"):
            return _token_name(x.args[0]) if fn.attr in ("join", "get") and x.args else _token_name(fn.value)
        return _BETTER.get(getattr(fn, "id", getattr(fn, "attr", "")), _token_name(fn))
    if isinstance(x, ast.Subscript):
        s = x.slice
        return _token_name(ast.Name(s.value)) if isinstance(s, ast.Constant) and isinstance(s.value, str) and s.value.isidentifier() \
            else _token_name(x.value)
    if isinstance(x, ast.BinOp):
        return _token_name(x.left) if not isinstance(x.left, ast.Constant) else _token_name(x.right)
    if isinstance(x, (ast.UnaryOp,)):
        return _token_name(x.operand)
    if isinstance(x, ast.BoolOp):
        return _token_name(x.values[0])
    if isinstance(x, (ast.GeneratorExp, ast.ListComp)):
        return _token_name(x.elt)
    return "text"


def _example(name, x, spec):
    if name == "Unveil":
        return "Unveil"
    if isinstance(x, ast.IfExp):
        for v in (x.body, x.orelse):
            if isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value:
                return v.value
        return _example("", x.body, spec)
    if re.search(r"%$", spec):
        return "40%"
    if re.search(r"[1-9]f$|g$", spec):
        return "2.5"
    if spec or isinstance(x, ast.BinOp) or (isinstance(x, ast.Call) and getattr(x.func, "id", "") in ("len", "sum", "int", "round")):
        return "12"
    low = name.lower()
    for words, ex in (("reason err error exc", "the file is in use by another program"), ("folder dir root place where out", "Pictures"),
                      ("version ver", "3.13"), ("camera cam model", "NIKON D90"), ("lens", "18-55mm f/3.5-5.6"),
                      ("file name path stem title photo src", "DSC_0412.NEF"), ("filter", "590 nm"), ("person who", "Anna"),
                      ("key keys", "Ctrl+E"), ("percent pct", "40%"), ("day date when time", "3 December"), ("size mb", "120 MB")):
        if low.rstrip("0123456789") in words.split():
            return ex
    if re.fullmatch(r"(number|total|done|count|left|files|photos|frames|images|videos|sets|w|h|x|y|secs?|mins?|n\w|num\w*|good|bad|gone)\d*", low):
        return "12"
    return low.replace("_", " ") or "text"


class _Lines:
    """Turns the ast's (line, bytes) into places in the text."""

    def __init__(self, src):
        self.src, self.lines, self.at = src, src.splitlines(keepends=True), [0]
        for ln in self.lines:
            self.at.append(self.at[-1] + len(ln))

    def pos(self, line, col):
        ln = self.lines[line - 1] if line <= len(self.lines) else ""
        return self.at[line - 1] + (col if ln.isascii() else len(ln.encode("utf-8")[:col].decode("utf-8")))

    def span(self, n):
        return self.pos(n.lineno, n.col_offset), self.pos(n.end_lineno, n.end_col_offset)


def _is_text(n):
    return isinstance(n, ast.JoinedStr) or (isinstance(n, ast.Constant) and isinstance(n.value, str))


def _docstrings(tree):
    return {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr) and _is_text(n.body[0].value)}


def _called(call):
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def _widget(call, i):
    """What the button or label is called that this text is put on later: "noise_state" for self.noise_state.setText(...)."""
    name = _called(call) if call is not None else ""
    if name in ("set_tip", "set_key_text") and i == 1:
        x = call.args[0]
    elif name in ("setText", "setToolTip", "setPlaceholderText", "setAccessibleName", "setPlainText", "setInformativeText"):
        x = call.func.value if isinstance(call.func, ast.Attribute) else None
    else:
        return ""
    return ast.unparse(x).removeprefix("self.") if isinstance(x, ast.Attribute) else ""


class _Python:
    """The texts of one Python file."""

    def __init__(self, file, src):
        self.file, self.src, self.lines = file, src, _Lines(src)
        self.engine = file.startswith("engine/")
        # the GIMP plugin has @@PLACES@@ that are filled in when it is installed
        self.tree = ast.parse(re.sub(r"@@(\w+)@@", r"__\1__", src))
        self.docs = _docstrings(self.tree)
        self.parent, self.where = {}, {}
        self._walk(self.tree, "")
        self.entries, self.inner = [], set()

    def _walk(self, n, where):
        for c in ast.iter_child_nodes(n):
            self.parent[c] = n
            w = where
            if isinstance(c, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
                w = f"{where}.{c.name}" if where else c.name
            self.where[c] = w
            self._walk(c, w)

    # --- what a text is for
    def use(self, n):
        """(kind, shown by something, the call it is given to, its place there) or None: not for people."""
        child, p, kind = n, self.parent.get(n), "text"
        while p is not None:
            if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Div):
                return None                            # folder / "name"
            if isinstance(p, ast.Compare) or isinstance(p, ast.Raise) and p.cause is child:
                return None
            if isinstance(p, ast.Subscript) and p.slice is child:
                return None
            if isinstance(p, ast.Dict):
                if any(k is child for k in p.keys):
                    return ("name", False, None, 0)
                k = p.keys[p.values.index(child)]
                if self.file == "engine/ir_color.py" and isinstance(k, ast.Constant) and k.value == "name":
                    return ("name", False, None, 0)            # a look: edits are saved with its name
            if isinstance(p, ast.keyword):
                if p.arg in _NOT_KEYWORDS:
                    return None
                if p.arg in _KEYWORDS:
                    return (_KEYWORDS[p.arg], True, None, 0)
            if isinstance(p, ast.Call):
                name = _called(p)
                if p.func is child:                    # "...".join(), "...".format()
                    child, p = p, self.parent.get(p)
                    continue
                i = p.args.index(child) if child in p.args else -1
                if name in _BOXES and len(p.args) > 1:
                    if name.startswith("get") and i == 0 and isinstance(p.func, ast.Attribute) and not isinstance(p.func.value, ast.Attribute):
                        return None                    # d.getText("...")
                    return ("title" if i == 1 else "message", True, p, i)
                if name in ("setText", "emit", "QMessageBox"):
                    target = ast.unparse(p.func)
                    if name == "setText":
                        kind = "button" if re.search(r"btn|button|_go\b|\bb\.", target) else "message" if "box" in target else "label"
                    elif name == "emit":
                        kind = "status" if "status" in target else "message" if "notice" in target else "text"
                    else:
                        kind = "title" if i == 1 else "message"
                    return (kind, name != "emit" or kind != "text", p, i)
                if name in ("button", "tool_button") and i in (1, 2) and (name == "tool_button" or i == 2):
                    return ("tip", True, p, i)
                if name == "tool_button":
                    return None
                if name in _NOT:
                    return None
                if name == "Action":
                    return ("key", True, p, i) if i == 2 else None
                if name == "_slider" or name == "_multi_section" or name == "_section":
                    if i < 1 and name == "_multi_section" or (name == "_section" and i == 1) or (name == "_slider" and i == 2):
                        return None
                    return ("label" if name == "_slider" else "heading" if i < 2 else "label", True, p, i)
                if name == "_tip" or name == "toggle" and i == 1:
                    return ("tip", True, p, i)
                if name in _KIND and i >= 0:
                    first = {"setTabToolTip": 1, "addRow": 0}.get(name, 0)
                    if i >= first:
                        k = _KIND[name]
                        return (k, k not in ("log", "error", "status"), p, i)
                return (kind, False, p, i)
            if isinstance(p, (ast.stmt,)):
                if isinstance(p, ast.Assign) and any(_NOT_NAMES.search(getattr(t, "id", getattr(t, "attr", ""))) for t in p.targets):
                    return None
                if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ImportFrom, ast.Global)):
                    return None
                return (kind, False, None, 0)
            if isinstance(p, (ast.arguments, ast.MatchValue)):
                return None
            child, p = p, self.parent.get(p)
        return None

    # --- how it is shown for editing
    def template(self, n):
        """(text, tokens) of a string."""
        tokens, by_code = {}, {}

        def token(name, code, example, choice=""):
            if code in by_code:
                return "{" + by_code[code] + "}"
            base, k = name, 2
            while name in tokens:
                name, k = f"{base}{k}", k + 1
            tokens[name] = {"code": code, "example": example, "choice": choice}
            by_code[code] = name
            return "{" + name + "}"

        joined = isinstance(n, ast.JoinedStr)

        def plain(s):
            return _ANY_MARK.sub(lambda m: token(m[0][1:-1], "{" * joined + m[0] + "}" * joined, {"develop.undo": "Ctrl+Z"}.get(m[0][1:-1], "Ctrl+E" if MARK.fullmatch(m[0])
                                                                                                   else "12")), s)
        if isinstance(n, ast.Constant):
            return plain(n.value), tokens
        out, skip = [], ""
        for k, v in enumerate(n.values):
            if isinstance(v, ast.Constant):
                s = v.value[1:] if skip else v.value
                skip = re.search(r"\{([a-z]+\.[a-z_]*)$", s)      # {library.rate{n}}: a key with a part in its name
                out.append(plain(s[:skip.start()] if skip else s))
                continue
            a, b = self.lines.span(v)
            if skip:
                out.append(token(skip[1], "{" + skip[0] + self.src[a:b] + "}}", "3"))
                continue
            x = v.value
            spec = "".join(s.value for s in v.format_spec.values if isinstance(s, ast.Constant)) if v.format_spec else ""
            name = re.sub(r"[^\w.]", "", _token_name(x)) or "text"
            choice = ""
            if isinstance(x, ast.IfExp):
                vals = [w.value if isinstance(w, ast.Constant) and isinstance(w.value, str) else None for w in (x.body, x.orelse)]
                if None not in vals:
                    choice = " or ".join(f"\u201c{w}\u201d" if w else "nothing" for w in vals)
            out.append(token(name, self.src[a:b], _example(name, x, spec), choice))
        return "".join(out), tokens

    def collect(self):
        for n in ast.walk(self.tree):
            if not _is_text(n) or id(n) in self.docs or isinstance(self.parent.get(n), ast.Expr):
                continue
            up = self.parent.get(n)
            if isinstance(up, ast.JoinedStr):          # a piece of one, or a format such as .0f
                continue
            if isinstance(up, ast.FormattedValue) and up.format_spec is n:
                continue
            use = self.use(n)
            if use is None:
                continue
            kind, ui, call, i = use
            a, b = self.lines.span(n)
            raw = self.src[a:b]
            if re.match(r"(?i)[a-z]*b|r|fr", re.match(r"[A-Za-z]*", raw)[0] or "-") or '"""' in raw:
                continue
            value = n.value if isinstance(n, ast.Constant) else "".join(
                v.value if isinstance(v, ast.Constant) else "{x}" for v in n.values)
            holder = self._holder(n)
            choice = self.engine and self._choice(n)
            if not _reads(value, ui and holder is None, self.engine and not choice):
                continue
            if value.startswith(next((v for k, v in _SKIP.items() if self.file.startswith(k)), ("\0",))):
                continue
            if self.engine and re.match(r"(cmd_|main|_cli)", self.where.get(n, "")):
                continue                           # only for the command line
            text, tokens = self.template(n)
            e = Entry(self.file, n.lineno, self.where.get(n, ""), "text" if kind == "name" else kind, text, tokens, a, b,
                      style="py", node=n, use=use, escapes="\\u" in raw, braces=isinstance(n, ast.JoinedStr) or bool(tokens))
            if choice and self.file != "engine/ir_tone.py":      # there, only the place in the list counts
                e.name = "used"
            e.holder = holder
            e.widget = _widget(call, i)
            if kind == "name":
                e.name = "key"
            self.entries.append(e)
        self.entries.sort(key=lambda e: (e.start, -e.end))
        for i, e in enumerate(self.entries):
            for o in reversed(self.entries[:i]):
                if o.start < e.start and o.end >= e.end:
                    e.holder = o
                    break
        self._boxes()
        return self.entries

    def _choice(self, n):
        """Is it in one of the lists of choices in engine/ (see _CHOICES)?"""
        while n is not None and not isinstance(n, ast.stmt):
            n = self.parent.get(n)
        return isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in _CHOICES.get(self.file, ())

    def _holder(self, n):
        """The f-string this string is inside of."""
        p = self.parent.get(n)
        while p is not None and not isinstance(p, ast.stmt):
            if isinstance(p, ast.JoinedStr):
                return p
            p = self.parent.get(p)
        return None

    def _boxes(self):
        """Messages: which title, text and icon belong together."""
        calls = {}
        for e in self.entries:
            _k, _ui, call, i = e.use
            if call is not None and _called(call) in _BOXES | {"QMessageBox"} and e.kind in ("title", "message"):
                calls.setdefault(id(call), (call, {}))[1].setdefault("title" if i == 1 else "text", []).append(e)
        for call, parts in calls.values():
            icon = _called(call)
            title = call.args[1] if len(call.args) > 1 else None
            box = {"icon": icon, "title": title.value if isinstance(title, ast.Constant) else "Unveil", "text": parts.get("text", [])}
            for es in parts.values():
                for e in es:
                    e.box = box


def names_in(tree):
    """The strings a file uses to find things: compared, looked up, or keys."""
    out = set()

    def strings(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            out.add(n.value)
        elif isinstance(n, (ast.Tuple, ast.List, ast.Set)):
            for x in n.elts:
                strings(x)
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            for x in (n.left, *n.comparators):
                strings(x)
        elif isinstance(n, ast.Subscript):
            strings(n.slice)
        elif isinstance(n, ast.Dict):
            for k in n.keys:
                if k is not None:
                    strings(k)
        elif isinstance(n, ast.Set):
            strings(n)
        elif isinstance(n, ast.MatchValue):
            strings(n.value)
        elif isinstance(n, ast.arguments):
            for d in (*n.defaults, *n.kw_defaults):
                if d is not None:
                    strings(d)
        elif isinstance(n, ast.Call) and _called(n) in ("get", "pop", "startswith", "endswith", "setCurrentText", "findText", "index",
                                                         "replace", "count", "removeprefix", "removesuffix", "step", "split",
                                                         "setdefault", "partition"):
            for x in n.args:
                strings(x)
        elif isinstance(n, ast.keyword) and n.arg in ("name", "key", "default"):
            strings(n.value)
    return out


def _patterns_in(tree):
    """Lists that are only looked for in other texts: any(word in text for word in LIST)."""
    lists = {t.id: n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.GeneratorExp, ast.ListComp)):
            c = n.generators[0]
            tests = [x for x in ast.walk(n) if isinstance(x, ast.Compare) and isinstance(x.ops[0], (ast.In, ast.NotIn, ast.Eq))]
            if isinstance(c.target, ast.Name) and any(isinstance(t.left, ast.Name) and t.left.id == c.target.id for t in tests):
                where = lists.get(c.iter.id) if isinstance(c.iter, ast.Name) else c.iter
                if isinstance(where, (ast.Tuple, ast.List, ast.Set)):
                    out |= {id(x) for x in where.elts}
    return out


def _mark_names(pys):
    """Texts that the program also uses to find things keep their wording: say so."""
    used = set()
    for p in pys:
        patterns = _patterns_in(p.tree)
        p.entries[:] = [e for e in p.entries if id(e.node) not in patterns]
        used |= names_in(p.tree)
        used |= {e.node.value for e in p.entries if e.name == "key" and p.file == "engine/ir_color.py"}
    for p in pys:
        for e in p.entries:
            if e.name:
                continue
            if isinstance(e.node, ast.JoinedStr):      # f"My look: {name}", found again by its start
                v = e.node.values[0]
                if isinstance(v, ast.Constant) and len(v.value.strip()) > 3 and v.value in used:
                    e.name = "used"
                continue
            if e.node.value in used and e.kind not in ("tip", "message"):
                e.name = "used"
        # a list in which one text is used to find things: its other texts are too
        mine = set()
        for n in ast.walk(p.tree):
            if isinstance(n, (ast.List, ast.Tuple)) and len(n.elts) > 1 and all(_is_text(x) for x in n.elts) and \
                    any(isinstance(x, ast.Constant) and x.value in used for x in n.elts):
                if isinstance(p.parent.get(n), ast.Assign):
                    mine |= {id(x) for x in n.elts}
            elif isinstance(n, (ast.List, ast.Tuple)) and len(n.elts) > 1 and all(isinstance(x, ast.Tuple) for x in n.elts) and \
                    len({len(x.elts) for x in n.elts}) == 1:       # rows: the same for each column
                for column in zip(*(x.elts for x in n.elts)):
                    if any(isinstance(x, ast.Constant) and x.value in used for x in column):
                        mine |= {id(x) for x in column}
        for e in p.entries:
            if id(e.node) in mine and not e.name:
                e.name = "used"


# ================================================================ setup: XAML, PowerShell, batch
def _xaml(file, src):
    out = []
    for m in re.finditer(r'\b(Text|Content|Title)="([^"{][^"]*)"', src):
        text = m[2].replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&#10;", "\n")
        text = re.sub(r"&#x([0-9a-fA-F]+);", lambda k: chr(int(k[1], 16)), text).replace("&amp;", "&")
        if not re.search(r"[^\W\d_]{2}", text):
            continue
        tag = re.findall(r"<(\w+)[^<>]*$", src[:m.start()] + " ")
        kind = {"Button": "button", "CheckBox": "tick", "Window": "title"}.get(tag[-1] if tag else "", "label")
        out.append(Entry(file, src.count("\n", 0, m.start()) + 1, "window", kind, text, {}, m.start(2), m.end(2),
                         style="xaml", braces=False))
    return out


def _ps_strings(src):
    """(start, end, quote) of every string in a PowerShell file, comments left out."""
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "#" and (i == 0 or src[i - 1] in " \t\n("):
            i = src.find("\n", i)
            if i < 0:
                return
        elif c == "'":
            j = i + 1
            while src[j] != "'" or src[j + 1] == "'":
                j += 2 if src[j] == "'" else 1
            yield i, j + 1, "'"
            i = j
        elif c == '"':
            j, depth = i + 1, 0
            while src[j] != '"' or depth:
                if src[j] == "`":
                    j += 1
                elif src.startswith("$(", j):
                    depth += 1
                    j += 1
                elif depth and src[j] in "()":
                    depth += 1 if src[j] == "(" else -1
                j += 1
            yield i, j + 1, '"'
            i = j
        i += 1


def _powershell(file, src):
    out, where = [], [(m.start(), m[1]) for m in re.finditer(r"^function (\S+?)[ ({]", src, re.M)]
    for a, b, q in _ps_strings(src):
        body = src[a + 1:b - 1]
        line0 = src.rfind("\n", 0, a) + 1
        before = src[line0:a]
        tokens = {}
        if q == '"':
            def token(m, tokens=tokens):
                if m[0].startswith("`"):
                    return {"`n": "\n", "`r": "\r"}.get(m[0], m[0][1:])
                name = re.sub(r"^\$\(?\$?(script:)?|\)$", "", m[0]).split(".")[-1].strip("_") or "reason"
                name = {"Exception": "reason", "Message": "reason", "Get-UnveilVersion": "version", "v": "version"}.get(name, name)
                name = re.sub(r"\W", "", name) if len(name) < 16 else "text"
                tokens[name] = {"code": m[0], "choice": "", "example": {"python": "3.15", "version": "1.26.0", "where": "in the Start menu"}.get(
                    name, "The libraries couldn't be downloaded." if name == "text" else "something is missing")}
                return "{" + name + "}"
            text = re.sub(r"`.|\$\((?:[^()]|\([^()]*\))*\)|\$[\w:]+", token, body, flags=re.S)
        else:
            text = body.replace("''", "'")
        plain = _ANY_MARK.sub(" ", text)
        if not re.search(r"\.(Text|Content) = |Show-(End|Failed)|Set-Step|@\('\w+', |MessageBox|^\s+['\"]|\+ *$|Add-Log \"Unveil", before) \
                or re.search(r"https?://|throw |shutil|import sys|DllImport|SetCurrent|x:|^-|\[\w+\.", plain) or "throw" in before \
                or re.search(r"\.StartsWith|Join-Path|-match|NoProfile|-Pattern|Get-Date", before[-40:]):
            continue
        fn = [w for at, w in where if at < a]
        if not fn or plain.strip() in ("Why", "Starts Unveil with its console output", "Light check: reads", "Python.Python.3.13"):
            continue
        if not re.search(r"[A-Z][a-z]|[a-z]+ [a-z]+", plain) or re.fullmatch(r"\w+(-\w+)+|\w+\.\w+|--?[\w-]+", plain.strip()) or \
                plain.strip() in ("Collapsed", "Visible", "YesNo", "Question", "No", "OK", "Information", "Unveil.Setup", "Title", "Icon"):
            continue
        kind = "button" if ".Content" in before else "title" if plain.strip() == "Unveil setup" else "message" if "MessageBox" in before else "label"
        out.append(Entry(file, src.count("\n", 0, a) + 1, fn[-1] if fn else "", kind, text, tokens, a, b,
                         style="ps", quote=q, braces=bool(tokens)))
    return out


def _batch(file, src):
    out = []
    for m in re.finditer(r"^( *(?:\(?echo) )([^\r\n]*)|(?<=/m \")([^\"]+)(?=\")", src, re.M):
        g = 2 if m[2] is not None else 3
        text, tokens = m[g], {}
        if not re.search(r"[A-Za-z]{3}", text) or "^" in text or '"' in text:
            continue

        def token(k, tokens=tokens):
            tokens[k[1].lower()] = {"code": k[0], "example": k[1], "choice": ""}
            return "{" + k[1].lower() + "}"
        text = re.sub(r"%(\w+)%", token, text)
        out.append(Entry(file, src.count("\n", 0, m.start(g)) + 1, "", "log", text, tokens, m.start(g), m.end(g),
                         style="bat", braces=bool(tokens)))
    return out


# ================================================================ all of them
def read(root, file):
    return (Path(root) / file).read_bytes().decode("utf-8")


def _number(entries):
    """Ids that stay the same as long as the text does."""
    seen = {}
    for e in entries:
        k = (e.file, e.where, e.text)
        e.nth = seen[k] = seen.get(k, -1) + 1
        e.id = hashlib.sha1("\0".join((*k, str(e.nth))).encode()).hexdigest()[:12]
    for e in entries:
        h = getattr(e, "holder", None)
        e.inside = h.id if isinstance(h, Entry) else ""
    return entries


def _of_file(file, src):
    kind = file.rsplit(".", 1)[-1]
    if kind == "xaml":
        return _xaml(file, src)
    if kind == "ps1":
        return _powershell(file, src)
    if kind == "bat":
        return _batch(file, src)
    return _Python(file, src)


def find(root=ROOT, sources=None):
    """Every text in Unveil, in the order the page shows them. sources: {file: text} to use instead of the files'."""
    if sys.version_info < (3, 12):
        raise RuntimeError("The wording editor needs Python 3.12 or newer. Setup can install Python 3.13.")
    pys, out = [], {}
    for f in files(root):
        got = _of_file(f, (sources or {}).get(f) or read(root, f))
        if isinstance(got, _Python):
            got.collect()
            pys.append(got)
            got = got.entries
        out[f] = got
    _mark_names(pys)
    return [e for f in out for e in _number(out[f])]


# ================================================================ putting new wording in
def _literal(text, quote, escapes):
    s = text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r").replace(quote, "\\" + quote)
    return "".join(c if " " <= c <= "~" or (not escapes and c.isprintable() and c != "\u00a0") else
                   f"\\x{ord(c):02x}" if ord(c) < 32 else f"\\u{ord(c):04x}" if ord(c) < 0x10000 else f"\\U{ord(c):08x}" for c in s)


def _write_python(e, new, codes, column, may_break):
    """The new text as Python code. codes: {token: the code that goes there}."""
    joined = isinstance(e.node, ast.JoinedStr)
    atoms = []                                     # (code in "...", code in '...', needs an f)
    for part in re.split(r"(\{[^{}\n]*\})", new):
        name = part[1:-1]
        if part.startswith("{") and name in codes:
            code = codes[name]
            if not joined:
                atoms.append((code, code, False))
            else:
                if "\n" in code:
                    code = re.sub(r"\s*\n\s*", " ", code)
                atoms.append((None if '"' in code else code, None if "'" in code else code, True))
        else:
            for w in re.findall(r"\s*\S+|\s+", part):
                atoms.append((w, w, False))
    pieces, room = [], LINE - column
    cur, quote, is_f = [], None, False

    def text_of(items, q, f):
        i = 0 if q == '"' else 1
        body = "".join(a[i] if a[2] else (_literal(a[i], q, e.escapes).replace("{", "{{").replace("}", "}}") if f
                                          else _literal(a[i], q, e.escapes)) for a in items)
        return ("f" if f else "") + q + body + q
    for a in atoms:
        if a[0] is None and a[1] is None:
            raise ValueError(f"{e.file}, line {e.line}: this text can't be changed by the editor (a part of it has both kinds of quotes)")
        q = "'" if a[0] is None else '"' if a[1] is None else None
        lead = re.match(r"\s*", a[0] or "")[0] if not a[2] else ""
        new_q = quote or q or '"'
        clash = q and quote and q != quote
        if cur and (clash or (may_break and len(text_of(cur + [a], new_q, is_f or a[2])) > room)):
            if lead and not clash:                 # the space stays at the end of the line before
                cur.append((lead, lead, False))
                a = (a[0][len(lead):], a[1][len(lead):], False)
            pieces.append(text_of(cur, quote or '"', is_f))
            cur, quote, is_f = [], None, False
        cur.append(a)
        quote, is_f = quote or q, is_f or a[2]
    pieces.append(text_of(cur, quote or '"', is_f))
    # a text with quotes in it reads better in the other kind
    if len(pieces) == 1 and quote is None and '"' in new and "'" not in new:
        pieces = [text_of(cur, "'", is_f)]
    return pieces


def _depths(src):
    """How many brackets are open at the start of each string: [(place, depth)]."""
    out, depth = {}, 0
    lines = _Lines(src)
    for t in tokenize.generate_tokens(io.StringIO(src).readline):
        if t.type == tokenize.OP:
            depth += (t.string in "([{") - (t.string in ")]}")
        elif t.type == tokenize.STRING or tokenize.tok_name[t.type] == "FSTRING_START":
            out[lines.at[t.start[0] - 1] + t.start[1]] = depth
    return out


def change(file, src, wanted):
    """The file with new wording. wanted: {entry id: new text}. Raises ValueError when it can't be done."""
    got = _of_file(file, src)
    py = isinstance(got, _Python)
    entries = _number(got.collect() if py else got)
    todo = {e.id: e for e in entries if e.id in wanted and wanted[e.id] != e.text}
    for e in todo.values():
        bad, _warn = problems(e, wanted[e.id])
        if bad:
            raise ValueError(f"{e.file}, line {e.line}: {bad}")
    if not todo:
        return src
    nl = "\r\n" if "\r\n" in src else "\n"
    depths = _depths(re.sub(r"@@(\w+)@@", r"__\1__", src)) if py else {}

    def inside(a, b, but=None):
        return [e for e in todo.values() if a <= e.start and e.end <= b and e is not but]

    def new_code(e):
        new = wanted[e.id]
        if e.style == "xaml":
            s = new.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "&#10;")
            s = "".join(c if " " <= c <= "~" else f"&#x{ord(c):x};" for c in s)
            return ("{}" + s) if s.startswith("{") else s
        if e.style in ("ps", "bat"):
            parts = re.split(r"(\{[^{}\n]*\})", _plain(new))
            quote = getattr(e, "quote", "")
            if quote == "'" and "\n" in new:
                quote = '"'

            def one(p):
                if p[:1] == "{" and p[1:-1] in e.tokens:
                    return e.tokens[p[1:-1]]["code"]
                if quote == "'":
                    return p.replace("'", "''")
                if quote == '"':
                    return re.sub(r'([`"$])', r"`\1", p).replace("\n", "`n")
                return p
            return quote + "".join(map(one, parts)) + quote
        codes = {}
        for name, t in e.tokens.items():
            codes[name] = t["code"]
            if isinstance(e.node, ast.JoinedStr):
                a = src.find(t["code"], e.start, e.end)
                codes[name] = patched(a, a + len(t["code"]), e) if a >= 0 else t["code"]
        nested = isinstance(e.holder, Entry) or e.holder is not None
        start = src.rfind("\n", 0, e.start) + 1
        if nested:                                 # inside an f-string: one line, and not its quotes
            q = src[e.start:e.end].lstrip("fF")[0]
            if e.tokens and isinstance(e.node, ast.JoinedStr) or q in new:
                if q in new or any(q in c for c in codes.values()):
                    raise ValueError(f"{e.file}, line {e.line}: this text can't have {q} in it")
            if "\\" in _literal(new, q, e.escapes) and not e.escapes:
                raise ValueError(f"{e.file}, line {e.line}: this text has to be plain, on one line")
            body = re.sub(r"\{([^{}\n]*)\}", lambda m: codes.get(m[1], m[0]), _literal(new, q, e.escapes))
            return ("f" if isinstance(e.node, ast.JoinedStr) else "") + q + body + q
        pieces = _write_python(e, new, codes, e.start - start, True)
        depth = depths.get(e.start, 0)
        if len(pieces) > 1 and not depth:
            pieces = _write_python(e, new, codes, e.start - start + 1, True)
            return "(" + (nl + " " * (e.start - start + 1)).join(pieces) + ")"
        return (nl + " " * (e.start - start)).join(pieces)

    def patched(a, b, but=None):
        """This part of the file, with the changes that are in it."""
        out, at = [], a
        for e in sorted(inside(a, b, but), key=lambda e: (e.start, -e.end)):
            if e.start < at:                       # done as part of the one around it
                continue
            out += [src[at:e.start], new_code(e)]
            at = e.end
        return "".join(out) + src[at:b]
    new_src = patched(0, len(src))
    if py:
        _same_program(file, src, new_src, todo, wanted)
    else:
        again = _number(_of_file(file, new_src))
        if [wanted.get(e.id, e.text) if e.style == "xaml" else _plain(wanted.get(e.id, e.text)) if e.id in todo else e.text
                for e in entries] != [e.text for e in again]:
            raise ValueError(f"{file}: the new wording couldn't be put in")
    return new_src


def _same_program(file, src, new_src, todo, wanted):
    """Nothing but the wanted texts may be different."""
    def split(s):
        p = _Python(file, s)
        strings, top = [], []

        class Blank(ast.NodeTransformer):
            def visit(self, n):
                if _is_text(n):
                    strings.append(ast.dump(n))
                    top.append(n)
                    return ast.Constant("")
                return self.generic_visit(n)
        shape = ast.dump(Blank().visit(p.tree))
        return shape, strings, top, p
    try:
        (s0, a, na, p0), (s1, b, nb, p1) = split(src), split(new_src)
    except SyntaxError as x:
        raise ValueError(f"{file}: the new wording couldn't be put in ({x})") from x
    if s0 != s1 or len(a) != len(b):
        raise ValueError(f"{file}: the new wording would change more than the text")
    spans = [(e.start, e.end) for e in todo.values()]
    top = {(e.start, e.end): e for e in todo.values()}
    for x, y, n, m in zip(a, b, na, nb):
        at = p0.lines.span(n)
        if x != y and not any(at[0] <= s and t <= at[1] for s, t in spans):
            raise ValueError(f"{file}: the new wording would change another text, on line {n.lineno}")
        if at in top and p1.template(m)[0] != wanted[top[at].id] and not any(s > at[0] and t < at[1] for s, t in spans):
            raise ValueError(f"{file}, line {n.lineno}: the new wording didn't come out right")
