"""Non-model browser harness. Run with PYTHONPATH=src:tests. Uses a temporary synthetic scaffold."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import threading
import sys

from mathpaperverifier.core.contracts import load_json
from mathpaperverifier.core.store import Store
from mathpaperverifier.web.server import make_server
from mathpaperverifier.web.workspace import Workspace, request_options
from mathpaperverifier.project import registry_for
from mathpaperverifier.runtime.engine import Engine
from mathpaperverifier.pipeline import controller

MOCK_MANAGER = r'''import shutil,json,sys
from pathlib import Path
get=lambda name:sys.argv[sys.argv.index("--"+name)+1]
root=Path("Papers")/sys.argv[3]/get("version")
module=get("module")
(root/"source").mkdir(parents=True)
shutil.copy(get("source"), root/"source")
(root/"task.json").write_text(json.dumps(dict(module=module,formalization_status="not_started",reused_modules=[],reused_packages=[])))
(root/(module+".lean")).write_text("import FormalizationBase\n\nnamespace "+module+"\n\nend "+module+"\n")
'''


def machine_only(form):
    return {**request_options(form), "agent_component":"fixture.codex", "prevent_idle_sleep":False,
            "plugins":[{"factory":"fixture_plugins:agent","options":{}}]}


def main():
    with TemporaryDirectory(prefix="mpv-web-fixture-") as tmp, \
         patch("mathpaperverifier.web.workspace.request_options",machine_only), \
         patch("mathpaperverifier.cli.spawn",side_effect=RuntimeError("The test has no model launcher.")):
        home=Path(tmp)
        (home/"manage.py").write_text(MOCK_MANAGER)
        ws=Workspace(home)
        server=make_server(ws,0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        print(json.dumps(dict(url=ws.url)),flush=True)
        try:
            for command in sys.stdin:
                if command.strip()=="stop":
                    return
                run=ws.get(command.strip())
                configuration=load_json(run/"request.json")
                assert configuration["agent_component"]=="fixture.codex"
                runtime=Engine(run,registry_for(configuration))
                select=controller.select
                with patch.object(controller,"select",lambda *a, **kw: [t for t in select(*a, **kw) if t.id in {"intake","tex_preview"}]):
                    runtime.run_until_wait(max_actions=2)
                completed=Store(run).completed()
                assert set(completed)=={"intake","tex_preview"}, str(Store(run).control())
                print(json.dumps(dict(compiled=completed["tex_preview"]["result"]["data"]["compiled"])),flush=True)
        finally:
            ws.close()
            server.shutdown()
            server.server_close()


if __name__=="__main__":
    main()
