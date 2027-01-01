"""A reader may request only exact PDF files and page images of the selected edition."""
from hashlib import sha256
from struct import unpack

from ..core.contracts import require, load_json, manifest_hashes
from ..core.files import inside
from ..core.policy import data, payload_path
from ..core.store import Store


class MediaIndex:
    def __init__(self, run):
        self.run = run
        self.bound = None
        self.links = {}
        self.index = {}

    def attach(self, view, jobs):
        manifests = {j["id"]: j["artifact_manifest"]["sha256"] for j in jobs
                     if j["id"] in {"intake", "tex_preview"} and j["state"] == "done"}
        if self.bound != manifests:
            saved = Store(self.run).completed(only=set(manifests)) if manifests else {}
            require(manifest_hashes(saved) == manifests,
                    "Reading media changed while indexing.")
            files, pages, index = {}, {}, {}

            def attach_pdf(key, name, path, expected, images):
                url = f"/api/media/{key}/{manifests[key]}/{expected}.pdf"
                index[url] = (key, manifests[key], path, expected, "application/pdf")
                files[name] = {"url": url}
                pages[name] = []
                for item in images:
                    entry = saved[key]["manifest"]["files"][item]
                    path = payload_path(saved, key, item)
                    with path.open("rb") as source:
                        header = source.read(24)
                    require(len(header)==24 and header[:8]==b"\x89PNG\r\n\x1a\n", "Invalid PDF page image.")
                    width, height = unpack(">II", header[16:])
                    expected = entry["sha256"]
                    url = f"/api/media/{key}/{manifests[key]}/{expected}.png"
                    pages[name].append({"url":url, "width":width, "height":height})
                    index[url] = (key, manifests[key], path, expected, "image/png")

            if "intake" in saved:
                value = data(saved,"intake")
                for pdf in value.get("pdfs",[]) + value.get("reader_pdfs",[]):
                    name = pdf["source"]
                    expected = load_json(self.run/"bindings.json")["source"]["files"][name]["sha256"]
                    attach_pdf("intake", name, inside(self.run/"inputs/manuscript",name), expected, pdf["images"])
            if "tex_preview" in saved:
                value = data(saved, "tex_preview")
                name = value.get("pdf") or value.get("supplied_pdf")
                if name:
                    path = payload_path(saved,"tex_preview",name) if value.get("pdf") else inside(self.run/"inputs/manuscript",name)
                    attach_pdf("tex_preview",name,path,value["pdf_sha256"],value["pages"])
            self.bound, self.index, self.links = manifests, index, {"pdfs":files,"pdf_pages":pages}
        view.update(self.links)

    def get(self, url):
        require(url in self.index, "Unknown reading asset.")
        key, manifest, path, expected, content_type = self.index[url]
        entry = Store(self.run).completed(only={key}, manifest_summary=True).get(key)
        require(entry and entry["manifest"]["sha256"] == manifest, "The selected source edition changed.")
        raw = path.read_bytes()
        require(sha256(raw).hexdigest()==expected, "The selected page changed.")
        return raw, content_type
