"""Read-only, hash-bound paper labels, PDF statement regions and actual Lean code.

Presentation never supplies mathematical acceptance. Unsupported PDF layouts or
ambiguous declaration names stay unavailable rather than selecting a substitute.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import unicodedata
import xml.etree.ElementTree as ET


READER_LOCATIONS = Path(__file__).resolve().parent.parent / "projects/verifier/reader-locations"
PRINTED_ITEM_NUMBER = r"(?:[0-9]+(?:\.[0-9A-Za-z]+)*|[A-Z](?:\.[0-9A-Za-z]+)+)"
CAPTION_ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303"}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def compiled_project_sources(project, bindings, commands, subject, *, read_built=None):
    """Return frozen source paths covered by an actual, version-bound Lake build.

    The optional log reader returns module names from hash-checked output
    belonging to the given command receipt.
    """
    if not project:
        return {}
    inputs = {name: info["sha256"] for name, info in project["files"].items()
              if name.endswith(".lean") or PurePosixPath(name).name in
              {"lakefile.toml", "lean-toolchain", "lake-manifest.json"}}
    modules = {name[:-5].replace("/", "."): name for name in inputs
               if name.endswith(".lean") and PurePosixPath(name).name != "lakefile.lean"}
    bindings = bindings if isinstance(bindings, dict) else {}
    compiled = {}
    for receipt in commands:
        kind = receipt.get("kind")
        if kind not in {"lean-project-build", "lean-clean-build"}:
            continue
        if (not receipt.get("id") or (bindings.get(kind) != receipt["id"]
                                      and (not subject or receipt.get("subject_id") != subject))):
            continue
        argv, cwd, before = receipt.get("argv"), receipt.get("cwd"), receipt.get("before")
        if (receipt.get("exit_code") != 0 or receipt.get("inputs_unchanged") is not True
                or not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv)
                or len(argv) < 2 or Path(argv[0]).name != "lake" or argv[1] != "build"
                or {"-h", "--help", "--version", "--no-build"}.intersection(argv)
                or not isinstance(cwd, str) or not Path(cwd).is_absolute()
                or not isinstance(before, dict) or before != receipt.get("after")
                or not all(before.get(str(Path(cwd) / name)) == digest for name, digest in inputs.items())):
            continue
        covered = {arg[1:] for arg in argv[2:] if arg.startswith("+") and arg[1:] in modules}
        if read_built is not None and covered != modules.keys():
            covered.update(read_built(receipt["id"], modules.keys()))
        for module, name in modules.items():
            if module in covered:
                compiled[project["path"] + "/" + name] = inputs[name]
    return compiled


def direct_lean_compile_binds(receipt, cid, relative, digest):
    """Check a direct trust-zero invocation, excluding Lean run and info flags."""
    argv = receipt.get("argv")
    before = receipt.get("before")
    if (receipt.get("id") != cid or receipt.get("status") != "finished"
            or receipt.get("kind") != "lean-build" or type(receipt.get("exit_code")) is not int
            or receipt.get("exit_code") != 0
            or receipt.get("inputs_unchanged") is not True or before != receipt.get("after")
            or not isinstance(before, dict) or not isinstance(argv, list) or not argv
            or not all(isinstance(arg, str) for arg in argv)):
        return False
    if Path(argv[0]).name == "lean":
        args = argv[1:]
    elif Path(argv[0]).name == "lake" and argv[1:3] == ["env", "lean"]:
        args = argv[3:]
    else:
        return False
    args = [arg for arg in args if arg != "-DautoImplicit=false"
            and not re.fullmatch(r"--threads=[0-9]+", arg)]
    if (len(args) != 5 or args[0] != "--trust=0" or not args[1].startswith("--root=")
            or args[2] != "-o"):
        return False
    root = PurePosixPath(args[1].removeprefix("--root="))
    bound, compiled = PurePosixPath(args[4]), PurePosixPath(args[3])
    return (root.is_absolute() and compiled.is_absolute() and bound == root / relative
            and ".." not in (*root.parts, *compiled.parts)
            and compiled.parts[-len(relative.parts):] == relative.with_suffix(".olean").parts
            and before.get(str(bound)) == digest)


def supplemental_lean_sources(run, state, report, *, reader=None):
    """Return optional reader sources with exact frozen bytes and compile receipts."""
    rows = report.get("supplemental_lean_sources")
    if not isinstance(rows, list):
        return {}
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        aid, name, module, cid = (row.get(key) for key in
                                  ("artifact", "file", "module", "compile_command"))
        if not all(isinstance(value, str) and value for value in (aid, name, module, cid)):
            continue
        components = module.split(".")
        if not all(part.isidentifier() for part in components):
            continue
        relative = PurePosixPath(*components).with_suffix(".lean")
        source = PurePosixPath(name)
        if (source.is_absolute() or ".." in source.parts or name != source.as_posix()
                or source.parts[-len(relative.parts):] != relative.parts):
            continue
        artifact = state.get("artifacts", {}).get(aid, {})
        command = state.get("commands", {}).get(cid, {})
        record = artifact.get("files", {}).get(name)
        digest = row.get("sha256")
        if (artifact.get("path") != "artifacts/" + aid or command.get("path") != "commands/" + cid
                or not re.fullmatch(r"CHECKPOINT-[A-Za-z0-9-]+", aid)
                or not re.fullmatch(r"CMD-[A-Za-z0-9-]+", cid)
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(record, dict) or record.get("sha256") != digest):
            continue
        try:
            def command_file(filename, parser):
                record = command["files"][filename]
                file = {**record, "path": command["path"] + "/" + filename, "group": "command"}
                return parse_frozen(run, file, "supplemental-" + filename, parser, reader, 512_000)

            receipt = command_file("receipt.json", json.loads)
            if not direct_lean_compile_binds(receipt, cid, relative, digest):
                continue
            diagnostics = b"\n".join(command_file(stream, lambda raw: raw)
                                    for stream in ("stdout.txt", "stderr.txt"))
            if b"uses `sorry`" in diagnostics or b"uses 'sorry'" in diagnostics:
                continue
            path = artifact["path"] + "/" + name
            file = {**record, "path": path, "name": source.name, "group": "supplemental"}
            parse_frozen(run, file, "supplemental-verified-source", lambda raw: True, reader)
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            continue
        result[path] = file
    return result


def frozen_bytes(run, file, limit=2_000_000):
    if not file.get("sha256") or file.get("group") == "working":
        raise ValueError("Display requires frozen source bytes.")
    path = run / file["path"]
    path.resolve().relative_to(run.resolve())
    if path.stat().st_size > limit:
        raise ValueError("Source exceeds the display limit.")
    raw = path.read_bytes()
    if sha(raw) != file["sha256"]:
        raise ValueError("Display source hash mismatch.")
    return raw


def parse_frozen(run, file, kind, parse, reader, limit=2_000_000):
    if reader is not None:
        return reader(run, file, kind, parse, limit)
    return parse(frozen_bytes(run, file, limit))


def lean_mask(text, mask_strings=True):
    """Blank comments and strings without moving source positions."""
    chars = list(text)
    i, depth = 0, 0
    while i < len(text):
        if depth or text.startswith("/-", i):
            if text.startswith("/-", i):
                depth += 1
                chars[i:i + 2] = "  "
                i += 2
            elif text.startswith("-/", i):
                depth -= 1
                chars[i:i + 2] = "  "
                i += 2
            else:
                if text[i] != "\n":
                    chars[i] = " "
                i += 1
        elif text.startswith("--", i):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            chars[i:end] = " " * (end - i)
            i = end
        elif text[i] == '"':
            if mask_strings:
                chars[i] = " "
            i += 1
            while i < len(text):
                c = text[i]
                if mask_strings and c != "\n":
                    chars[i] = " "
                i += 1
                if c == "\\" and i < len(text):
                    if mask_strings:
                        chars[i] = " "
                    i += 1
                elif c == '"':
                    break
        else:
            i += 1
    return "".join(chars)


LEAN_DECLARATION_MODIFIERS = r"(?:(?:private|protected|noncomputable|unsafe|partial|nonrec|public|meta|local)[ \t]+)*"
LEAN_DECLARATION_KINDS = "theorem|lemma|def|abbrev|structure|class|inductive|opaque|instance"
LEAN_DECLARATION = re.compile(rf"^{LEAN_DECLARATION_MODIFIERS}({LEAN_DECLARATION_KINDS})\s+([\w'.!?]+)")


def lean_declarations(text):
    masked = lean_mask(text)
    clean = masked.splitlines(keepends=True)
    stack, records, offset = [], [], 0
    for index, line in enumerate(clean):
        top = line.rstrip()
        stripped = re.sub(r"^@\[[^\n]*?\]\s*", "", top)
        match = LEAN_DECLARATION.match(stripped)
        # All these commands begin a new top-level source unit. Local indented
        # tactics/declarations stay inside the containing proof.
        boundary = match or top.startswith("@[") or re.match(r"^(?:namespace|end|section|noncomputable section|open|variable|instance|attribute|set_option)\b", top)
        if boundary and records and records[-1].get("end") is None:
            records[-1]["end"] = offset
        if match:
            kind, name = match.groups()
            namespace = ".".join(value for typ, value in stack if typ == "namespace")
            full = (namespace + "." + name).strip(".")
            records.append({"declaration": full, "kind": kind, "start": offset, "end": None,
                            "start_line": index + 1,
                            "identifier": {"text": name, "column": len(top) - len(stripped) + match.start(2)}})
        elif top.startswith("namespace "):
            stack.append(("namespace", top.split()[1]))
        elif re.match(r"^(?:noncomputable\s+)?section\b", top):
            stack.append(("section", ""))
        elif re.match(r"^end(?:\s|$)", top) and stack:
            stack.pop()
        offset += len(line)
    result = {}
    for record in records:
        end = record.pop("end") or len(text)
        start = record.pop("start")
        body = text[start:end].rstrip()
        # Documentation before the NEXT declaration is not part of this one.
        # Preserve string literals and the final source line's inline comment.
        last_code = len(lean_mask(body, mask_strings=False).rstrip())
        final_line = body.find("\n", last_code)
        if final_line >= 0:
            body = body[:final_line].rstrip()
        code_mask = lean_mask(body)
        # Find the declaration's outer assignment, not a binder default value.
        depth, split, binding_assignment = 0, None, False
        binding_starts = {m.start() for m in re.finditer(r"\b(?:let|letI|have)\b", code_mask)}
        for i, c in enumerate(code_mask):
            if depth == 0 and i in binding_starts:
                binding_assignment = True
            if c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif depth == 0 and code_mask.startswith(":=", i):
                if binding_assignment:
                    # A result type may itself bind names before its final
                    # proposition. These assignments are not the proof body.
                    binding_assignment = False
                    continue
                split = i
                break
        theorem = record["kind"] in {"theorem", "lemma"}
        record.update(code=body, end_line=record["start_line"] + body.count("\n"),
                      statement=body[:split].rstrip() if theorem and split is not None else body,
                      proof=body[split:].strip() if theorem and split is not None else "",
                      placeholders=bool(re.search(r"\b(?:sorry|admit|axiom)\b", code_mask)))
        result.setdefault(record["declaration"], []).append(record)
    return result


def tex_without_comments(text):
    """Mask TeX comments while retaining offsets into the original source."""
    return re.sub(r"(?m)(?<!\\)((?:\\\\)*)%[^\n]*",
                  lambda m: m[1] + " " * (len(m[0]) - len(m[1])), text)


LEAN_HEADER = re.compile(
    r"\s*(?:(?:module|prelude)\b|(?:(?:public|private|meta)\s+)*import\s+(?:all\s+)?"
    r"(?P<name>(?:[^\W\d][\w'?!]*|«[^»\n]+»)(?:\.(?:[\w'?!]+|«[^»\n]+»))*))"
)


def lean_imports(text):
    """Extract source imports before the first non-header command."""
    header, names, offset = lean_mask(text), [], 0
    while match := LEAN_HEADER.match(header, offset):
        if name := match["name"]:
            names.append(name)
        offset = match.end()
    return list(dict.fromkeys(names))


def lean_project_presentation(run, project, files, *, reader=None):
    """Describe source files from the selected report's exact project snapshot."""
    result = {"modules": [], "toolchain": None, "unavailable": []}
    if not project:
        return result
    records = {}
    prefix = project["path"] + "/"
    for name, info in project["files"].items():
        record = files.get(prefix + name)
        if record and record["sha256"] == info.get("sha256"):
            records[PurePosixPath(name)] = record

    packages = {PurePosixPath(): [PurePosixPath()]}
    for path, record in records.items():
        if path.name == "lean-toolchain" and path.parent == PurePosixPath():
            try:
                result["toolchain"] = frozen_bytes(run, record, limit=4096).decode("utf-8").strip()
            except (OSError, ValueError):
                pass
        if path.name not in {"lakefile.toml", "lakefile.lean"}:
            continue
        packages.setdefault(path.parent, [path.parent])
        if path.suffix == ".toml":
            try:
                config = tomllib.loads(frozen_bytes(run, record).decode("utf-8"))
                libraries = config.get("lean_lib", []) + config.get("lean_exe", [])
                dirs = [entry.get("srcDir", config.get("srcDir", ".")) for entry in libraries]
                for directory in dirs or [config.get("srcDir", ".")]:
                    root = PurePosixPath(directory)
                    if not root.is_absolute() and ".." not in root.parts:
                        packages[path.parent].append(path.parent / root)
            except (OSError, ValueError, TypeError, AttributeError):
                pass

    for name in sorted(project["files"]):
        path = PurePosixPath(name)
        if path.suffix != ".lean" or path.name == "lakefile.lean":
            continue
        try:
            record = records[path]
            imports = parse_frozen(run, record, "lean-imports", lambda raw: lean_imports(raw.decode("utf-8")), reader)
        except (OSError, ValueError, KeyError):
            result["unavailable"].append(name)
            continue
        package = max((p for p in packages if path.is_relative_to(p)), key=lambda p: len(p.parts))
        root = max((r for r in packages[package] if path.is_relative_to(r)), key=lambda p: len(p.parts))
        module = ".".join(path.relative_to(root).with_suffix("").parts)
        result["modules"].append({"name": module, "file": name, "path": record["path"],
                                  "sha256": record["sha256"], "package": str(package),
                                  "imports": imports})
    return result


def theorem_caption(text, start):
    """Read the optional heading without closing it inside a braced citation."""
    if not text.startswith("[", start):
        return None, start
    depth = 0
    for token in re.finditer(r"\\.|[{}\]]", text[start + 1:]):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
        elif token[0] == "]" and depth == 0:
            end = start + 1 + token.start()
            return text[start + 1:end], end + 1
    return None, start


def theorem_blocks(text):
    active = tex_without_comments(text)
    names = {m[1]: m[2] for m in re.finditer(
        r"\\newtheorem\*?\{([^}]+)\}(?:\[[^]]+\])?\{([^}]+)\}", active)}
    blocks = []
    for match in re.finditer(r"\\begin\{([\w*]+)\}", active):
        env = match[1]
        if env not in names:
            continue
        caption, start = theorem_caption(active, match.end())
        end = re.search(r"\\end\{" + re.escape(env) + r"\}", active[start:])
        if not end:
            continue
        stop = start + end.end()
        body = text[match.start():stop]
        label = re.search(r"\\label\{([^}]+)\}", active[match.start():stop])
        statement = re.sub(r"^(?:\s|\\label\{[^}]+\})+", "", active[start:stop])
        prefix = re.match(r"[A-Za-z][A-Za-z ,'-]{11,}", statement)
        blocks.append({"environment": env, "kind": names[env], "label": label[1] if label else None,
                       "plain_prefix": " ".join(prefix[0].strip().split())[:30] if prefix else "",
                       "caption": caption,
                       "tex": body, "after": active[stop:].lstrip()[:250], "start": match.start()})
    return blocks


def pdf_page_geometry(source):
    result = subprocess.run(
        ["pdfinfo", "-box", "-f", "1", "-l", "2147483647", str(source)],
        capture_output=True, timeout=15, check=True)
    match = re.search(rb"^Pages:\s+(\d+)", result.stdout, re.M)
    if not match:
        raise ValueError("PDF page count is unavailable.")
    count = int(match.group(1))
    rotations = {int(index): int(angle) for index, angle in
                 re.findall(rb"^Page\s+(\d+)\s+rot:\s*(-?\d+)", result.stdout, re.M)}
    boxes = re.findall(rb"^Page\s+(\d+)\s+MediaBox:\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)",
                       result.stdout, re.M)
    sizes = [None] * count
    for index, x0, y0, x1, y1 in boxes:
        number = int(index)
        width, height = float(x1) - float(x0), float(y1) - float(y0)
        if 1 <= number <= count and width > 0 and height > 0:
            sizes[number - 1] = [height, width] if rotations.get(number, 0) % 180 else [width, height]
    return count, sizes


def render_pdf_pages(source, pages=(), output=None, *, expected_sha256=None, dpi=150):
    """Inspect a PDF snapshot and optionally render the requested physical pages."""
    source = Path(source).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"PDF file is missing: {source}")
    pages = sorted(set(pages))
    if bool(pages) != (output is not None):
        raise ValueError("Supply --output with one or more --page values.")
    if dpi < 1 or any(page < 1 for page in pages):
        raise ValueError("PDF pages and resolution must be positive integers.")
    required = ("pdfinfo", "pdftoppm") if pages else ("pdfinfo",)
    missing = [tool for tool in required if not shutil.which(tool)]
    if missing:
        raise ValueError("PDF intake requires Poppler tools: " + ", ".join(missing))

    raw = source.read_bytes()
    digest = sha(raw)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("PDF SHA-256 does not match the expected version.")
    destination = None
    if output is not None:
        path = Path(output).expanduser()
        destination = path.parent.resolve() / path.name
        if destination.exists() or destination.is_symlink():
            raise ValueError(f"Choose a new PDF page output directory: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix=".pdf-intake-", dir=destination.parent if destination else None) as temporary:
        staging = Path(temporary)
        pdf = staging / "source.pdf"
        pdf.write_bytes(raw)
        try:
            count, _ = pdf_page_geometry(pdf)
        except subprocess.CalledProcessError as error:
            detail = error.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(f"Cannot read PDF page count: {detail or source.name}") from error
        except subprocess.TimeoutExpired as error:
            raise ValueError("PDF page count timed out.") from error
        if not count:
            raise ValueError("PDF has no pages.")
        if pages and pages[-1] > count:
            raise ValueError(f"Requested PDF page {pages[-1]} is outside the 1–{count} range.")
        result = {"ok": True, "pdf": str(source), "pdf_sha256": digest, "page_count": count, "pages": []}
        if not pages:
            return result

        images = staging / "pages"
        images.mkdir()
        for page in pages:
            prefix = images / f"page-{page:04d}"
            try:
                subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-r", str(dpi),
                                "-png", "-singlefile", str(pdf), str(prefix)],
                               check=True, capture_output=True, timeout=25)
            except subprocess.CalledProcessError as error:
                detail = error.stderr.decode("utf-8", errors="replace").strip()
                raise ValueError(f"PDF page {page} did not render: {detail or source.name}") from error
            except subprocess.TimeoutExpired as error:
                raise ValueError(f"PDF page {page} rendering timed out.") from error
            image = prefix.with_suffix(".png")
            image_bytes = image.read_bytes() if image.is_file() else b""
            if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"PDF page {page} did not produce a PNG.")
            result["pages"].append({"page": page, "path": str(destination / image.name),
                                    "sha256": sha(image_bytes), "bytes": len(image_bytes)})
        if destination.exists() or destination.is_symlink():
            raise ValueError(f"PDF output directory already exists: {destination}")
        images.rename(destination)
        result.update(output=str(destination), dpi=dpi)
        return result


def pdf_layout(raw, cache_root):
    if not shutil.which("pdftohtml"):
        return []
    cache = cache_root / ("source-layout-" + sha(raw))
    cache.mkdir(parents=True, exist_ok=True)
    source, xml = cache / "source.pdf", cache / "layout.xml"
    if not xml.exists():
        source.write_bytes(raw)
        # Poppler's XML extraction preserves positions and does not rely on
        # pdftotext -bbox, which aborts on some installed Poppler versions.
        subprocess.run(["pdftohtml", "-xml", "-hidden", "-i", "-zoom", "1.5", str(source), str(xml)],
                       capture_output=True, check=True, timeout=25)
    if xml.stat().st_size > 20_000_000:
        return []
    pages = []
    for page in ET.parse(xml).getroot().findall("page"):
        items = []
        for item in page.findall("text"):
            items.append({"text": "".join(item.itertext()), "x": float(item.get("left", 0)) / 1.5,
                          "y": float(item.get("top", 0)) / 1.5, "w": float(item.get("width", 0)) / 1.5,
                          "h": float(item.get("height", 0)) / 1.5,
                          "links": ["".join(link.itertext()) for link in item.iter("a")]})
        pages.append({"number": int(page.get("number")), "width": float(page.get("width")) / 1.5,
                      "height": float(page.get("height")) / 1.5, "items": items})
    return pages


def pdf_line_bounds(page, anchor_y):
    """Include raised and lowered glyphs in a visual line's bounds.

    Callers retain a 2pt guard: Poppler's font boxes can start slightly below
    the actual ink, even after superscripts are included in the line.
    """
    top = anchor_y
    bottom = max((i["y"] + i["h"] for i in page["items"]
                  if abs(i["y"] - anchor_y) < .01), default=anchor_y)
    previous = None
    while previous != (top, bottom):
        previous = (top, bottom)
        line = [i for i in page["items"] if i["y"] < bottom and i["y"] + i["h"] > top]
        top = min([top] + [i["y"] for i in line])
        bottom = max([bottom] + [i["y"] + i["h"] for i in line])
    return top, bottom


def pdf_line_top(page, anchor_y):
    return pdf_line_bounds(page, anchor_y)[0]


def page_body_bottom(page):
    """Keep a centered printed page footer out of a continued statement."""
    limit = page["height"] * .91
    footers = [item["y"] for item in page["items"]
               if item["text"].strip() == str(page["number"])
               and item["y"] > page["height"] * .75
               and abs(item["x"] + item["w"] / 2 - page["width"] / 2) < 8]
    return min(limit, footers[0] - 2) if len(footers) == 1 else limit


def pdf_caption_pattern(caption):
    """Escape printed caption text and preserve locators in numbered citations."""
    caption = re.sub(r"""\\(['\x60^"~])\s*(?:\{([A-Za-z])\}|([A-Za-z]))""",
                     lambda match: unicodedata.normalize("NFC", (match[2] or match[3])
                                                          + CAPTION_ACCENTS[match[1]]),
                     caption)
    citation = r"\\cite\[([^\[\]{}]+)\]\{[^{}]+\}"
    pieces, start = [], 0
    for match in re.finditer(r"\{" + citation + r"\}|" + citation, caption):
        pieces.append(re.escape(caption[start:match.start()]))
        locator = " ".join((match[1] or match[2]).replace("~", " ").split())
        pieces.append(r"\[\d+,\s+" + re.escape(locator) + r"\]")
        start = match.end()
    return "".join(pieces) + re.escape(caption[start:])


def split_pdf_heading(items, index, block):
    """Match split theorem headings with punctuation and source caption."""
    start = items[index]
    kind = block["kind"]
    number = PRINTED_ITEM_NUMBER
    bare = re.fullmatch(re.escape(kind) + r"(?:\s+" + number + r")?", start["text"].strip())
    if not bare:
        return None, []
    caption = " ".join((block.get("caption") or "").split())
    if start["text"].strip() != kind and not caption:
        return None, []
    tail = r"\." if not caption else r"\s+\(" + pdf_caption_pattern(caption) + r"\)\.?"
    pattern = re.compile(re.escape(kind) + r"\s+(" + number + ")" + tail)
    joined, previous, parts = start["text"].strip(), start, [start]
    for following in items[index + 1:index + 4]:
        gap = following["x"] - (previous["x"] + previous["w"])
        same_line = abs(following["y"] - start["y"]) <= min(start["h"], following["h"]) / 3
        if not same_line or not -1 <= gap <= max(previous["h"], following["h"]):
            break
        chunk = " ".join(following["text"].split())
        joined += ("" if chunk == "." else " ") + chunk
        parts.append(following)
        match = pattern.fullmatch(joined)
        if match:
            return match[1], parts
        previous = following
    return None, []


def pdf_heading_with_body(items, index, block, number_pattern):
    """Require printed statement text to distinguish a heading without a period."""
    prefix = block["plain_prefix"]
    if len(prefix) < 12 or block["caption"]:
        return None, []
    item = items[index]
    heading = re.fullmatch(re.escape(block["kind"]) + r"\s+" + number_pattern + r"(?:\s+(.*))?",
                           " ".join(item["text"].split()))
    if not heading:
        return None, []
    if heading[2]:
        return (heading[1], [item]) if heading[2].startswith(prefix) else (None, [])
    if index + 1 < len(items):
        following = items[index + 1]
        gap = following["x"] - (item["x"] + item["w"])
        height = min(item["h"], following["h"])
        if (-1 <= gap <= height and abs(following["y"] - item["y"]) <= height / 3
                and " ".join(following["text"].split()).startswith(prefix)):
            return heading[1], [item]
    return None, []


def paper_regions(text, pages):
    blocks = theorem_blocks(text)
    if not blocks or not pages:
        return {}
    kinds = "|".join(re.escape(kind) for kind in sorted({b["kind"] for b in blocks}))
    # A wrapped reference such as "Lemma 2 makes ..." is not a
    # statement heading. Require punctuation, a caption or matching body text.
    number_pattern = "(" + PRINTED_ITEM_NUMBER + ")"
    heading = re.compile(r"^(" + kinds + r")\s+" + number_pattern + r"\.(?:\s|$)")
    found = []
    for page in pages:
        for item_index, item in enumerate(page["items"]):
            match = heading.match(item["text"])
            kind, number, parts = (*match.groups(), [item]) if match else (None, None, [])
            if not match and len(found) < len(blocks):
                block = blocks[len(found)]
                kind = block["kind"]
                caption = " ".join((block.get("caption") or "").split())
                caption_match = caption and re.match(
                    "^" + re.escape(kind) + r"\s+" + number_pattern + r"\s+\(" +
                    pdf_caption_pattern(caption) + r"\)(?:\.(?:\s|$)|$)", " ".join(item["text"].split()))
                if caption_match:
                    number, parts = caption_match[1], [item]
                else:
                    number, parts = split_pdf_heading(page["items"], item_index, block)
                    if not number:
                        number, parts = pdf_heading_with_body(page["items"], item_index, block, number_pattern)
            if number:
                # A wrapped proof reference can begin "Lemma 9. The ...".
                # Poppler preserves its linked number; it is not a heading.
                # Use actual PDF link evidence, never the reported node number.
                if any(re.fullmatch(r"\s*" + re.escape(number) + r"\.?\s*", link)
                       for part in parts for link in part.get("links", [])):
                    continue
                left = min(part["x"] for part in parts)
                top = min(part["y"] for part in parts)
                right = max(part["x"] + part["w"] for part in parts)
                bottom = max(part["y"] + part["h"] for part in parts)
                found.append({"kind": kind, "number": number, "page": page["number"], "y": top,
                              "heading": {"page": page["number"], "box": [left, top, right - left, bottom - top],
                                          "page_size": [page["width"], page["height"]]}})
    # Pair only a complete ordered environment list with the actual PDF labels.
    if len(found) != len(blocks) or any(a["kind"] != b["kind"] for a, b in zip(found, blocks)):
        return {}
    output = {}
    for block_index, (block, start) in enumerate(zip(blocks, found)):
        key = block["label"]
        if not key:
            # Unlabelled environments can still be numbered (e.g. a remark
            # sharing the theorem counter). Bind only a unique exact source
            # excerpt, never a reported printed number or a synthetic label.
            if sum(b["tex"] == block["tex"] for b in blocks) != 1:
                continue
            key = "@source-excerpt:" + sha(block["tex"].encode("utf-8"))
        if block["label"] and sum(b["label"] == key for b in blocks) != 1:
            continue
        after = block["after"].lstrip()
        has_proof = after.startswith(r"\begin{proof}") or re.match(r"\\paragraph\*?\{Proof\.?\}", after)
        prefix = re.match(r"[A-Za-z][A-Za-z ,'-]{7,}", after)
        needle = " ".join(prefix[0].strip().split())[:30] if prefix else None
        # A later detached proof may repeat the same prose prefix. Require a
        # unique match only in this actual ordered statement's PDF interval,
        # never across a following already matched theorem heading.
        next_start = found[block_index + 1] if block_index + 1 < len(found) else None
        prefix_hits = [(p["number"], i["y"]) for p in pages for i in p["items"]
                       if needle and needle in " ".join(i["text"].split())
                       and (p["number"], i["y"]) > (start["page"], start["y"] + 2)
                       and (not next_start or (p["number"], i["y"]) <
                            (next_start["page"], next_start["y"]))]
        prefix_end = prefix_hits[0] if len(prefix_hits) == 1 else None
        next_section = re.match(r"\\(?:sub)*section\*?\{([^}]+)\}", after)
        end = None
        for page in (p for p in pages if p["number"] >= start["page"]):
            for item in page["items"]:
                if (page["number"], item["y"]) <= (start["page"], start["y"] + 2):
                    continue
                if has_proof and re.match(r"^Proof[.\s]", item["text"]) and (
                        not next_start or (page["number"], item["y"]) <
                        (next_start["page"], next_start["y"])):
                    end = (page["number"], item["y"])
                    break
                if not has_proof and prefix_end == (page["number"], item["y"]):
                    end = (page["number"], item["y"])
                    break
                if not has_proof and next_section and re.fullmatch(
                        r"(?:[0-9]+(?:\.[0-9]+)*\.?\s+)?" + re.escape(next_section[1]),
                        item["text"].strip()) and (not next_start or
                        (page["number"], item["y"]) < (next_start["page"], next_start["y"])):
                    end = (page["number"], item["y"])
                    break
            if end:
                break
        if not end and not has_proof and block_index + 1 < len(blocks):
            following = re.match(r"\\begin\{([\w*]+)\}", after)
            if following and following[1] == blocks[block_index + 1]["environment"]:
                # Consecutive definitions/statements have no intervening prose
                # anchor. Their already matched next PDF heading is the bound.
                next_heading = found[block_index + 1]
                end = (next_heading["page"], next_heading["y"])
        regions = []
        if end:
            for page in (p for p in pages if start["page"] <= p["number"] <= end[0]):
                y0 = start["y"] - 2 if page["number"] == start["page"] else page["height"] * .07
                y1 = pdf_line_top(page, end[1]) - 2 if page["number"] == end[0] else page_body_bottom(page)
                items = [i for i in page["items"] if y0 <= i["y"] < y1]
                if items:
                    left = min(i["x"] for i in items) - 3
                    right = max(i["x"] + i["w"] for i in items) + 3
                    bottom = min(y1, max(i["y"] + i["h"] for i in items) + 3)
                    regions.append({"page": page["number"], "box": [left, y0, right - left, bottom - y0]})
        output[key] = {"title": start["kind"] + " " + start["number"], "numbered": True,
                                  "number": start["number"], "kind": block["kind"],
                                  "page": start["page"], "pdf_heading": start["heading"],
                                  "tex": block["tex"], "regions": regions,
                                  "source_start": len(text[:block["start"]].encode("utf-8"))}
    return output


def prose_region(text, statement, pages, numbered):
    """Locate unnumbered source paragraphs; flag surrounding context explicitly."""
    if not isinstance(statement, str) or not statement.strip():
        return None
    statement = statement.strip()
    at = text.find(statement)
    if at < 0 or text.find(statement, at + 1) >= 0:
        return None
    breaks = list(re.finditer(r"\n[ \t]*\n", text[:at]))
    begin = breaks[-1].end() if breaks else 0
    after = at + len(statement)
    tail_break = re.search(r"\n[ \t]*\n", text[after:])
    stop = after + tail_break.start() if tail_break else len(text)
    paragraph = text[begin:stop].strip()

    def anchor(offset):
        part = text[offset:].lstrip()
        label = re.match(r"\\begin\{[\w*]+\}(?:\[[^\n]*?\])?\s*\\label\{([^}]+)\}", part)
        if label and label[1] in numbered and numbered[label[1]].get("regions"):
            region = numbered[label[1]]["regions"][0]
            return region["page"], region["box"][1] + 2
        prefix = re.match(r"[A-Za-z][A-Za-z ,':-]{12,}", part)
        if not prefix:
            return None
        needle = " ".join(prefix[0].strip().split())[:32]
        hits = [(p["number"], i["y"]) for p in pages for i in p["items"] if needle in " ".join(i["text"].split())]
        preceding = " ".join(text[:offset].split()).count(needle)
        # Repeated introductory phrases are located by source order; do not
        # silently choose the earlier, similarly worded definition.
        if " ".join(text.split()).count(needle) != len(hits) or preceding >= len(hits):
            return None
        return hits[preceding]

    start = anchor(begin)
    end = anchor(stop + (tail_break.end() - tail_break.start()) if tail_break else stop)
    if not start or not end or start >= end:
        return None
    regions = []
    for page in (p for p in pages if start[0] <= p["number"] <= end[0]):
        y0 = start[1] - 2 if page["number"] == start[0] else page["height"] * .07
        y1 = pdf_line_top(page, end[1]) - 2 if page["number"] == end[0] else page_body_bottom(page)
        items = [i for i in page["items"] if y0 <= i["y"] < y1]
        if items:
            left = min(i["x"] for i in items) - 3
            right = max(i["x"] + i["w"] for i in items) + 3
            bottom = min(y1, max(i["y"] + i["h"] for i in items) + 3)
            regions.append({"page": page["number"], "box": [left, y0, right - left, bottom - y0]})
    return {"regions": regions, "page": start[0], "context_excerpt": paragraph != statement}


def reviewed_locations(source_sha, pdf_sha):
    """Load optional presentation anchors for this exact source/PDF pair."""
    if not all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
               for value in (source_sha, pdf_sha)):
        return {}
    try:
        path = READER_LOCATIONS / (pdf_sha + ".json")
        if path.stat().st_size > 500_000:
            return {}
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(index, dict) or index.get("pdf_sha256") != pdf_sha:
        return {}
    if index.get("version") == 1 and index.get("source_sha256") == source_sha:
        excerpts = index.get("excerpts")
    elif index.get("version") == 2 and isinstance(index.get("sources"), dict):
        excerpts = index["sources"].get(source_sha)
    else:
        return {}
    return excerpts if isinstance(excerpts, dict) else {}


def reviewed_equation_number(entry, tex, source, printed):
    """Check numbered displays against their TeX label and the bound PDF glyph."""
    active = tex_without_comments(tex)
    locator = entry.get("equation")
    if locator is None:
        # The original index format predates per-row anchors and explicit tags.
        displays = re.findall(r"\\begin\{equation\}.*?\\end\{equation\}", active, re.S)
        return printed if len(displays) == 1 and re.fullmatch(PRINTED_ITEM_NUMBER, printed) else None
    if not isinstance(locator, dict) or locator.get("number") != printed or not isinstance(source, str):
        return None
    label = locator.get("label")
    label_pattern = r"\\label\s*\{([^{}\r\n]+)\}"
    if not isinstance(label, str):
        return None
    if entry.get("align_row") is True:
        align = re.fullmatch(r"\s*\\begin\{align\}(.*?)\\end\{align\}\s*", active, re.S)
        if not align:
            return None
        rows = [row for row in re.split(r"\\\\(?:\[[^\]]*\])?", align[1])
                if re.findall(label_pattern, row) == [label]]
        if len(rows) != 1:
            return None
        active = rows[0]
    elif re.findall(label_pattern, active) != [label]:
        return None
    full_source = tex_without_comments(source)
    if re.findall(label_pattern, full_source).count(label) != 1:
        return None
    displays = re.finditer(r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?)\}(.*?)\\end\{\1\}",
                           full_source, re.S)
    if not any(label in re.findall(label_pattern, display[2]) for display in displays):
        return None
    tags = re.findall(r"\\tag\s*\{([A-Za-z0-9.]+)\}", active)
    return printed if (tags == [printed] if tags else re.fullmatch(PRINTED_ITEM_NUMBER, printed)) else None


def reviewed_heading(locator, tex, source, printed):
    """Bind a remark or figure heading to this excerpt and its printed PDF text."""
    kind, number, label = (locator.get(key) for key in ("kind", "number", "label"))
    marker = re.match(r"^(Remark|Figure)\s+([0-9]+(?:\.[0-9]+)*)(?:[.:\s]|$)",
                      " ".join(printed.split()))
    if not marker or marker.groups() != (kind, number) or not isinstance(source, str):
        return None
    active = tex_without_comments(tex).strip()
    full_source = tex_without_comments(source)
    environment = {"Remark": r"remark", "Figure": r"figure\*?"}[kind]
    blocks = re.findall(r"\\begin\{" + environment + r"\}.*?\\end\{" + environment + r"\}", full_source, re.S)
    if not active or sum(block.startswith(active) for block in blocks) != 1:
        return None
    if label is None:
        return (kind, number) if kind == "Remark" else None
    labels = r"\\label\s*\{([^{}\r\n]+)\}"
    if (not isinstance(label, str) or label not in re.findall(labels, active)
            or re.findall(labels, full_source).count(label) != 1):
        return None
    return kind, number


def reviewed_region(pages, entry, tex, source=None):
    """Resolve reviewed anchors to actual PDF glyphs or leave the location open."""
    def resolve(anchor):
        if (not isinstance(anchor, list) or len(anchor) not in (3, 4) or type(anchor[0]) is not int
                or type(anchor[1]) is not int or not isinstance(anchor[2], str)
                or (len(anchor) == 4 and type(anchor[3]) is not int)):
            return None
        page = next((p for p in pages if p["number"] == anchor[0]), None)
        if not page:
            return None
        hits = [item for item in page["items"] if round(item["y"] * 1.5) == anchor[1]
                and (len(anchor) == 3 or round(item["x"] * 1.5) == anchor[3])
                and sha(" ".join(item["text"].split()).encode("utf-8")) == anchor[2]]
        return (page, hits[0]) if len(hits) == 1 else None

    if not isinstance(entry, dict):
        return None
    bottom_padding = entry.get("bottom_padding", 0)
    if type(bottom_padding) not in (int, float) or not 0 <= bottom_padding <= 12:
        return None
    first, last = resolve(entry.get("first")), resolve(entry.get("last"))
    if not first or not last:
        return None
    start_page, start = first
    end_page, end = last
    if (start_page["number"], start["y"]) > (end_page["number"], end["y"]):
        return None
    regions = []
    for page in (p for p in pages if start_page["number"] <= p["number"] <= end_page["number"]):
        start_y = pdf_line_bounds(page, start["y"])[0] if page is start_page else page["height"] * .07
        end_y = pdf_line_bounds(page, end["y"])[1] if page is end_page else page_body_bottom(page)
        items = [i for i in page["items"] if i["y"] >= start_y and i["y"] < end_y]
        if not items or end_y <= start_y:
            return None
        left = max(0, min(i["x"] for i in items) - 3)
        right = min(page["width"], max(i["x"] + i["w"] for i in items) + 3)
        top = max(0, start_y - 2)
        bottom = min(page["height"], end_y + 2 + (bottom_padding if page is end_page else 0))
        if right <= left or bottom <= top:
            return None
        regions.append({"page": page["number"], "box": [left, top, right - left, bottom - top]})
    result = {"regions": regions, "page": start_page["number"], "pdf_location": "reviewed_layout",
              "context_excerpt": entry.get("context_excerpt") is True}
    equation = entry.get("printed_equation") is True
    heading = entry.get("printed_heading")
    if equation and heading is not None:
        return None
    if equation or heading is not None:
        if heading is not None and not isinstance(heading, dict):
            return None
        locator = entry.get("equation") if equation else heading
        if isinstance(locator, dict) and "marker" in locator:
            position = resolve(locator["marker"])
        else:
            position = last if equation else None
        if not position or position[0] is not start_page or start_page is not end_page:
            return None
        glyph = position[1]
        left, top, width, height = regions[0]["box"]
        if glyph.get("links") or not (left <= glyph["x"] < left + width and top <= glyph["y"] < top + height):
            return None
        if equation:
            marker = re.fullmatch(r"\(([A-Za-z0-9.]+)\)", glyph["text"].strip())
            number = reviewed_equation_number(entry, tex, source, marker[1]) if marker else None
            if number is None:
                return None
            result.update(title="公式 (" + number + ")", kind="Equation", number=number, numbered=True)
        else:
            printed = glyph["text"]
            if "number_marker" in heading:
                number_position = resolve(heading["number_marker"])
                if not number_position or number_position[0] is not start_page:
                    return None
                number_glyph = number_position[1]
                row = [item for item in start_page["items"]
                       if abs(item["y"] - glyph["y"]) <= 2 and item["x"] >= glyph["x"] + glyph["w"] - 1]
                next_glyph = min(row, key=lambda item: item["x"], default=None)
                if (number_glyph is not next_glyph or number_glyph.get("links")
                        or printed.strip() != heading.get("kind")
                        or not (left <= number_glyph["x"] < left + width and top <= number_glyph["y"] < top + height)):
                    return None
                printed += " " + number_glyph["text"]
            item = reviewed_heading(heading, tex, source, printed)
            if item is None:
                return None
            kind, number = item
            label = heading.get("label")
            result.update(title=f"{kind} {number}", kind=kind, number=number, numbered=True,
                          source_labels=[label] if label else [])
    return result


def tex_document(main, read_text):
    """Expand literal in-project input/include directives and retain file offsets."""
    base = PurePosixPath(main).parent
    parts, seen = [], set()

    def visit(path):
        text = read_text(path)
        if text is None or path in seen:
            return False
        seen.add(path)
        active = tex_without_comments(text)
        if re.search(r"\\includeonly\b", active):
            return False
        start = 0
        for match in re.finditer(r"(?<!\\)\\(?:input|include)\s*\{([^{}\\\n]+)\}", active):
            relative = PurePosixPath(match[1].strip())
            if relative.is_absolute() or ".." in relative.parts or not relative.name:
                return False
            if not relative.name.endswith(".tex"):
                relative = relative.with_name(relative.name + ".tex")
            parts.append((path, len(text[:start].encode("utf-8")), text[start:match.start()]))
            if not visit((base / relative).as_posix()):
                return False
            start = match.end()
        parts.append((path, len(text[:start].encode("utf-8")), text[start:]))
        return True

    return parts if visit(main) else None


def paper_sources(run, files, hashes, cache_root, reader, edition=None):
    tex_files = {file["path"]: file for file in files if file["path"].endswith(".tex")}
    paths = {path for path, file in tex_files.items() if file["sha256"] in hashes}
    texts, bound = {}, {}

    def read_text(path):
        if path not in texts:
            try:
                texts[path] = parse_frozen(run, tex_files[path], "tex-text", bytes.decode, reader)
            except (KeyError, OSError, ValueError):
                texts[path] = None
        return texts[path]

    for pdf in files:
        if not paths or not pdf["path"].endswith(".pdf"):
            continue
        if edition:
            if (pdf["path"], pdf["sha256"]) != (edition["pdf"]["path"], edition["pdf"]["sha256"]):
                continue
            main = edition["tex"]["path"]
            if tex_files.get(main, {}).get("sha256") != edition["tex"]["sha256"]:
                continue
        else:
            main = PurePosixPath(pdf["path"]).with_suffix(".tex").as_posix()
        text = read_text(main)
        if text is None:
            continue
        parts = tex_document(main, read_text) or [(main, 0, text)]
        selected = {path for path, _, _ in parts} & paths
        if not selected:
            continue
        try:
            pages = parse_frozen(run, pdf, "pdf-layout", lambda raw: pdf_layout(raw, cache_root), reader,
                                 100 * 1024 * 1024)
        except (OSError, ValueError, subprocess.SubprocessError, ET.ParseError):
            continue
        indexes = {path: {} for path in selected}
        coordinates, offset = [], 0
        for path, start, chunk in parts:
            end = offset + len(chunk.encode("utf-8"))
            coordinates.append((path, start, offset, end))
            offset = end + 1  # The separator in the expanded document.
        for label, display in paper_regions("\n".join(chunk for _, _, chunk in parts), pages).items():
            position = display["source_start"]
            length = len(display["tex"].encode("utf-8"))
            for path, start, lower, upper in coordinates:
                if path in selected and lower <= position and position + length <= upper:
                    indexes[path][label] = {**display, "source_start": start + position - lower}
                    break
        for path in selected:
            bound.setdefault(path, []).append((main, pdf, indexes[path], pages))

    sources, source_texts, source_pages, locations = {}, {}, {}, {}
    for path, file in tex_files.items():
        if path not in paths or read_text(path) is None:
            continue
        digest = file["sha256"]
        if digest in sources and sources[digest][1]:
            continue
        text = texts[path]
        source_texts[digest] = text
        candidates = bound.get(path, [])
        paired = next((entry for entry in candidates if entry[0] == path), None)
        if paired is None and len(candidates) == 1:
            paired = candidates[0]
        unlocated = {block["label"]: {"title": block["kind"] + "（PDF 编号待定位）", "numbered": True,
                                     "kind": block["kind"], "tex": block["tex"], "regions": []}
                     for block in theorem_blocks(text) if block["label"]}
        if paired:
            _, pdf, index, pages = paired
            sources[digest] = (file, pdf, unlocated | index)
            source_pages[digest] = pages
            locations[digest] = reviewed_locations(digest, pdf["sha256"])
        else:
            sources.setdefault(digest, (file, None, unlocated))
    return sources, source_texts, source_pages, locations


def bound_lean_snippets(declarations, bindings, lean_files):
    if not isinstance(declarations, list) or not isinstance(bindings, dict):
        return []
    snippets = []
    for name in dict.fromkeys(name for name in declarations if isinstance(name, str)):
        binding = bindings.get(name)
        if not isinstance(binding, dict):
            continue
        path, digest = binding.get("file"), binding.get("sha256")
        if not isinstance(path, str) or not path or not digest:
            continue
        exact = [(file, record) for file, records in lean_files
                 if file["sha256"] == digest and file["path"].endswith("/" + path)
                 for record in records.get(name, [])]
        unique = {(file["sha256"], record["start_line"]): (file, record) for file, record in exact}
        if len(unique) == 1:
            file, record = next(iter(unique.values()))
            snippets.append(dict(record, path=file["path"], sha256=digest))
    return snippets


def pdf_source_view(node, display, records, statement_spans):
    """Resolve a unique, verified PDF span alongside a primary TeX span."""
    if display.get("regions"):
        return
    spans = [span for span in statement_spans if isinstance(span, dict) and span.get("page")
             and isinstance(span.get("path"), str) and span["path"].lower().endswith(".pdf")
             and records.get(span["path"], {}).get("sha256") == span.get("file_sha256")]
    if len(spans) == 1:
        span = spans[0]
        if display.get("pdf_sha256") != span["file_sha256"]:
            display.pop("pdf_heading", None)
        display.update(paper_item=True, pdf_file=span["path"], pdf_sha256=span["file_sha256"],
                       page=span["page"], regions=[{"page": span["page"], "box": span["box"]}])
        display.setdefault("tex", span["text"])
        heading = re.match(r"\s*(Definition|Lemma|Proposition|Theorem|Corollary|Remark|Example)"
                           r"\s+(" + PRINTED_ITEM_NUMBER + r")(?=[.\s]|$)", span["text"])
        if heading and not display.get("number"):
            kind, number = heading.groups()
            display.update(title=f"{kind} {number}", number=number, kind=kind, numbered=True)
    elif not display.get("pdf_file"):
        matching = [row for row in records.values() if row["path"].lower().endswith(".pdf")
                    and row["sha256"] == node.get("source_sha256")]
        if matching:
            pdf = matching[0]
            display.update(paper_item=True, pdf_file=pdf["path"], pdf_sha256=pdf["sha256"])


def node_lean_candidates(nodes, files, supplemental):
    """Keep only frozen paths capable of satisfying a statement's Lean binding."""
    primary_digests, fallback_digests, suffixes = set(), set(), {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        bindings = node.get("lean_sources")
        bindings = bindings if isinstance(bindings, dict) else {}
        primary = node.get("proof_sha256")
        if isinstance(primary, str):
            primary_digests.add(primary)
            names = node.get("lean_declarations")
            if isinstance(names, list) and any(isinstance(name, str)
                                              and not isinstance(bindings.get(name), dict)
                                              for name in names):
                fallback_digests.add(primary)
        for key in ("lean_declarations", "supporting_declarations", "supplemental_lean_declarations"):
            names = node.get(key)
            if not isinstance(names, list):
                continue
            for name in names:
                binding = bindings.get(name) if isinstance(name, str) else None
                if not isinstance(binding, dict):
                    continue
                path, digest = binding.get("file"), binding.get("sha256")
                if isinstance(path, str) and isinstance(digest, str):
                    suffixes.setdefault(digest, set()).add("/" + path)
    lean_files = {row["path"]: row for row in files if row["path"].endswith(".lean")}
    fallback_prefixes = tuple({path.split("lean-project/")[0] + "lean-project/"
                               for path, file in lean_files.items()
                               if file["sha256"] in fallback_digests})
    selected = {path: file for path, file in lean_files.items()
                if path in supplemental or file["sha256"] in primary_digests or path.startswith(fallback_prefixes)
                or any(path.endswith(suffix) for suffix in suffixes.get(file["sha256"], ()))}
    selected.update(supplemental)
    return selected.values()


def node_presentations(run, specific, files, cache_root, *, reader=None, supplemental=None):
    nodes = specific.get("report", {}).get("nodes", [])
    if not isinstance(nodes, list):
        return {}
    files = [f for f in files if isinstance(f.get("sha256"), str) and f.get("group") != "working"]
    by_path = {f["path"]: f for f in files}
    supplemental = supplemental or {}
    hashes = {node.get("source_sha256") for node in nodes if isinstance(node, dict)
              and isinstance(node.get("source_sha256"), str)}
    evidence = specific.get("source_evidence") or {}
    edition = (evidence.get("contract") or {}).get("edition")
    statements = evidence.get("statements") or {}
    sources, source_texts, source_pages, locations = paper_sources(run, files, hashes, cache_root, reader, edition)
    page_sizes = {source[1]["sha256"]: {p["number"]: [p["width"], p["height"]] for p in source_pages[digest]}
                  for digest, source in sources.items() if source[1] and digest in source_pages}
    lean, lean_files, output = {}, [], {}
    lean_support = []
    for file in node_lean_candidates(nodes, files, supplemental):
        try:
            if file["path"].endswith(".lean"):
                if file["sha256"] not in lean:
                    lean[file["sha256"]] = parse_frozen(
                        run, file, "lean-declarations", lambda raw: lean_declarations(raw.decode("utf-8")), reader)
                else:
                    parse_frozen(run, file, "lean-verified-copy", lambda raw: True, reader)
                selected = lean_support if file["path"] in supplemental else lean_files
                selected.append((file, lean[file["sha256"]]))
        except (ValueError, OSError, UnicodeError, subprocess.SubprocessError, ET.ParseError):
            continue
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        view = {"snippets": [], "regions": []}
        source = sources.get(node.get("source_sha256"))
        excerpt_start = None
        proof_span = node.get("source_proof_byte_span")
        proof_start = proof_span.get("start") if isinstance(proof_span, dict) else None
        if source:
            span = node.get("source_byte_span")
            if isinstance(span, dict):
                start, end = span.get("start"), span.get("end")
                raw = source_texts[node["source_sha256"]].encode("utf-8")
                if type(start) is int and type(end) is int and 0 <= start < end <= len(raw):
                    excerpt = raw[start:end]
                    if sha(excerpt) == node.get("source_excerpt_sha256"):
                        try:
                            view["tex"] = excerpt.decode("utf-8")
                            excerpt_start = start
                        except UnicodeDecodeError:
                            pass  # A span cutting a glyph cannot supply text.
        label = node.get("source_label")
        if not label:
            match = re.search(r"/\s*((?:thm|lem|prop|ex|def):[\w-]+)", str(node.get("source_locator", "")))
            label = match[1] if match else None
        if not label and source and node.get("numbered") is True and node["id"] in source[2]:
            label = node["id"]  # Exact source label, never an inferred PDF number.
        if source and label not in source[2] and node.get("numbered") is True and view.get("tex"):
            exact_key = "@source-excerpt:" + sha(view["tex"].encode("utf-8"))
            if exact_key in source[2]:
                label = exact_key
            else:
                partial = [key for key, display in source[2].items()
                           if key.startswith("@source-excerpt:") and display.get("source_start") == excerpt_start
                           and display["tex"].startswith(view["tex"].rstrip())]
                if len(partial) == 1:
                    label = partial[0]
        if source and label in source[2]:
            tex, pdf, index = source
            display = index[label]
            exact = view.get("tex")
            view.update(display, source_file=tex["path"], source_sha256=tex["sha256"],
                        paper_item=True)
            view.pop("source_start", None)
            if exact is not None:
                view["tex"] = exact
                if exact.strip() != display["tex"].strip():
                    view["regions"] = []
                if type(proof_start) is int and excerpt_start <= proof_start < end:
                    view["regions"] = []
            if pdf:
                view.update(pdf_file=pdf["path"], pdf_sha256=pdf["sha256"])
        elif source:
            view.update(source_file=source[0]["path"], source_sha256=source[0]["sha256"],
                        paper_item=True,
                        title="未编号 · " + ("正文定义" if node.get("kind") == "definition" else "正文结论"))
            if source[1]:
                view.update(pdf_file=source[1]["path"], pdf_sha256=source[1]["sha256"])
                paragraph = prose_region(source_texts[node["source_sha256"]], view.get("tex") or node.get("statement"),
                                         source_pages[node["source_sha256"]], source[2])
                if paragraph:
                    view.update(paragraph)
        else:
            view.update(paper_item=False, title="辅助定义" if node.get("kind") == "definition" else "辅助结论")
        reviewed_excerpts = locations.get(node.get("source_sha256"), {})
        excerpt_hash = node.get("source_excerpt_sha256")
        row_key = str(excerpt_hash) + "#" + node["id"]
        entry = reviewed_excerpts.get(row_key, reviewed_excerpts.get(excerpt_hash))
        reviewed_number = isinstance(entry, dict) and (
            entry.get("printed_equation") is True or entry.get("printed_heading") is not None)
        if reviewed_number and node.get("numbered") is False:
            # An unnumbered proof obligation can share a numbered source excerpt.
            entry = {key: value for key, value in entry.items() if key not in {"printed_equation", "printed_heading"}}
            reviewed_number = False
        statement_only = isinstance(entry, dict) and entry.get("statement_only") is True
        heading = view.get("pdf_heading") if statement_only else None
        statement_override = (heading and source and label in source[2] and not reviewed_number
                              and view.get("tex", "").strip() == source[2][label]["tex"].strip())
        if ((statement_override or (not statement_only and (not view["regions"] or reviewed_number)))
                and view.get("pdf_file") and excerpt_start is not None
                and not (type(proof_start) is int and excerpt_start <= proof_start < end)):
            region = reviewed_region(source_pages[node["source_sha256"]], entry, view["tex"],
                                     source_texts[node["source_sha256"]])
            if region and statement_override:
                first_region = region["regions"][0]
                _, top, _, _ = first_region["box"]
                if first_region["page"] != heading["page"] or abs(top + 2 - heading["box"][1]) > 3:
                    region = None
            if region:
                view.update(region)
        pdf_source_view(node, view, by_path, statements.get(node["id"], []))
        if "source_labels" not in view and view.get("source_file") and isinstance(view.get("tex"), str):
            view["source_labels"] = list(dict.fromkeys(
                re.findall(r"\\label\{([^{}\n]+)\}", tex_without_comments(view["tex"]))
            ))
        if view["regions"]:
            pdf_digest = view.get("pdf_sha256")
            if pdf_digest not in page_sizes and (pdf := by_path.get(view.get("pdf_file"))):
                try:
                    pages = parse_frozen(run, pdf, "pdf-layout", lambda raw: pdf_layout(raw, cache_root), reader,
                                         100 * 1024 * 1024)
                except (OSError, ValueError, subprocess.SubprocessError, ET.ParseError):
                    pages = []
                page_sizes[pdf_digest] = {p["number"]: [p["width"], p["height"]] for p in pages}
            dimensions = page_sizes.get(pdf_digest, {})
            view["regions"] = [
                dict(region, page_size=dimensions.get(region["page"])) for region in view["regions"]
            ]
        declarations = node.get("lean_declarations", [])
        if not isinstance(declarations, list):
            declarations = []
        primary = next((pair for pair in lean_files if pair[0]["sha256"] == node.get("proof_sha256")
                        and ("/" + str(node.get("source_artifact")) + "/") in pair[0]["path"]), None)
        primary = primary or next((pair for pair in lean_files if pair[0]["sha256"] == node.get("proof_sha256")), None)
        bindings = node.get("lean_sources")
        for name in declarations:
            if not isinstance(name, str):
                continue
            candidates = [(file, record) for file, records in lean_files for record in records.get(name, [])]
            # Prefer the node's exact file. Supporting declarations may live in
            # another module within that same frozen project, never another draft.
            binding = bindings.get(name) if isinstance(bindings, dict) else None
            if isinstance(binding, dict):
                path, digest = binding.get("file"), binding.get("sha256")
                exact = [(file, record) for file, record in candidates
                         if digest == file["sha256"] and isinstance(path, str) and file["path"].endswith("/" + path)]
            else:
                exact = [(file, record) for file, record in candidates if primary and file["path"] == primary[0]["path"]]
                if not exact and primary:
                    prefix = primary[0]["path"].split("lean-project/")[0] + "lean-project/"
                    exact = [(file, record) for file, record in candidates if file["path"].startswith(prefix)]
            unique = {(file["sha256"], record["start_line"]): (file, record) for file, record in exact}
            if len(unique) == 1:
                file, record = next(iter(unique.values()))
                view["snippets"].append(dict(record, path=file["path"], sha256=file["sha256"]))
        view["declarations_complete"] = bool(declarations) and len(view["snippets"]) == len(declarations)
        supporting = node.get("supporting_declarations")
        if isinstance(supporting, list):
            snippets = bound_lean_snippets([name for name in supporting if name not in declarations],
                                           bindings, lean_files)
            if snippets:
                view["supporting_snippets"] = snippets
        snippets = bound_lean_snippets(node.get("supplemental_lean_declarations"), bindings, lean_support)
        if snippets:
            view["supplemental_snippets"] = snippets
        output[node["id"]] = view
    return output
