"""Coalesce only identical controller-built Support closures in one lead session."""
from collections import defaultdict
from threading import Lock
import os

from ..core.contracts import digest, require
from ..core.files import file_binding, inside, snapshot_copy
from . import author_compiler
from .audit_cache import module_parts
from .author_requests import DraftRequest
from .lean import source_display_tool

SUPPORT = "PaperOrder/Support.lean"


class SupportCache:
    """Never import from an editable agent tree or transfer a verification result."""
    def __init__(self):
        self.entries = {}
        self.index = Lock()
        self.locks = defaultdict(Lock)

    def seed(self,request):
        if not request.direct or SUPPORT not in request.modules.values():
            return
        # Cover Support's own local imports, including submodules. Both
        # external resolution and full source bindings must match.
        dependency = DraftRequest(request.work,request.project,request.timeout,relative=SUPPORT,
                                  cancelled=request.cancelled)
        if not dependency.direct:
            return
        imports, bindings, external = author_compiler.draft_imports(dependency,source_display_tool())
        if (not dependency.modules.keys() <= request.modules.keys()
                or any("fallback" in row for row in bindings.values()) or not all(external.values())):
            return
        sources = {file:dependency.sources[file] for file in dependency.modules.values()}
        identity = digest({"sources":sources,"imports":imports,"bindings":bindings,
                           "controls":dependency.direct["controls"],"args":dependency.direct["args"],
                           "packages":dependency.direct["packages"],"tool":file_binding(request.lean),
                           "environment":{k:v for k,v in os.environ.items()
                                          if k.startswith(("LEAN_","LAKE_","ELAN_")) or k=="PATH"}})
        with self.index:
            guard = self.locks[identity]
        with guard:
            require(not request.cancelled(),"Cancelled while waiting for shared definitions.")
            if identity not in self.entries:
                _,result,_ = dependency.build(request.work/"support-build")
                require(result["exit_code"]==0 and not dependency.stale(),"Support changed while compiling.")
                products = {file:inside(request.project,".lake/build/lib/lean/"+file[:-5]+".olean")
                            for file in sources}
                built = {f:module_parts(p) for f,p in products.items()}
                self.entries[identity] = products,built
            products,built = self.entries[identity]
            for file,original in products.items():
                target = inside(request.project,".lake/build/lib/lean/"+file[:-5]+".olean",exists=False)
                require(module_parts(original)==built[file],"Changed controller Support product.")
                if target!=original:
                    target.parent.mkdir(parents=True,exist_ok=True)
                    for suffix in built[file]:
                        path = target.with_suffix(suffix)
                        if not path.exists():
                            snapshot_copy(original.with_suffix(suffix),path)
                require(module_parts(target)==built[file],"Conflicting shared Support product.")
            request.controller_imports = {"sources":sources,"built":built,
                "external":{dependency.modules[name]:binding["external"] for name,binding in bindings.items()}}
            request.support_key = identity
