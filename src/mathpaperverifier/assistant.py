"""Reader questions and annotations are sidecars, never verification verdicts."""
from dataclasses import asdict
from pathlib import Path
import threading
import time
import uuid

from .core.contracts import Context, Task, digest, load_json, require, write_json
from .core.files import freeze_tree, tree_manifest, verify_tree
from .core.schemas import SCHEMAS, validate
from .project import registry_for
from .readmodel import reader_data, selection


def bound_context(run, binding, node, *, include_supplements=False):
    require(binding == selection(run)[2], "The selected evidence version changed; refresh before submitting.")
    value = reader_data(run, include_media=False)
    require(value["reader_binding"] == binding, "The selected evidence version changed during reading.")
    items = value["registry"].get("nodes", [])
    provisional = not items
    if provisional and (run/"graphs/initial.json").exists():
        initial = load_json(run/"graphs/initial.json")
        require(digest(initial)==load_json(run/"bindings.json")["backbone"], "The frozen backbone changed.")
        items = initial["nodes"]
    index = {r["id"]:r for r in items}
    require(node is None or node in index, "Unknown source item.")
    direct = {k for group in ("statement_dependencies","proof_dependencies","context_dependencies")
              for k in index.get(node,{}).get(group,[])}
    want = {node} | direct if node else set(index)
    # Program-produced files permit targeted retrieval without sending the entire transitive closure.
    selected, on_demand, paths = [], {}, {}
    for item in items:
        key = item["id"]
        if key not in want:
            continue
        if key==node:
            selected.append(item)
        else:
            paths[key] = "items/"+digest(key)+".json"
            selected.append({k:item.get(k) for k in ("id","kind","label","printed_number","tex_label","main_result")})
    mappings = [r for r in value["mappings"] if r["node"] in want]
    fragments, origins = {}, {}
    for row in mappings:
        n=row["node"]
        for prefix in ("","proof_"):
            name = row.get(prefix+"file")
            if name not in value["lean_files"]:
                continue
            start = row.get(prefix+"start_line") or 1
            end = row.get(prefix+"end_line") or start
            text = "\n".join(value["lean_files"][name].splitlines()[max(0,start-2):end+1])
            locator=f"{name}:{start}-{end}"
            origins.setdefault(n,{})[locator]=text
            if n==node:
                if len(text)<=16000:
                    fragments[locator]=text
                else:
                    paths[n]="items/"+digest(n)+".json"
                    fragments[locator]="See exact long proof in "+paths[n]
    if include_supplements:
        for key,path in paths.items():
            on_demand[path]={"item":index[key],"lean_fragments":origins.get(key,{}),
                             "mappings":[m for m in mappings if m["node"]==key]}
    uses = {row["id"] for row in value["registry"].get("citation_uses",[]) if row["node"]==node}
    packet={"binding":binding,"node":node,"source_items":selected,"mappings":[r for r in mappings if r["node"]==node],
            "provisional_graph":provisional, "lean_fragments":fragments,"supplement_files":paths,
            "repairs":[r for r in value["repairs"] if r["node"]==node],
            "citations":[r for r in value["citations"] if r["id"] in uses],
            "dependency_comparison":{k:v for k,v in value["dependency_comparison"].items() if k==node},
            "acceptance_is_not_editable":True}
    if include_supplements:
        if node is None:
            packet["overview_files"]={key:key+".json" for key in ("literature","repairs","citations","dependency_comparison") if value[key]}
            on_demand.update({path:value[key] for key,path in packet["overview_files"].items()})
        return packet, on_demand
    return packet


class ReaderService:
    def __init__(self, run):
        self.run, self.lock = run, threading.Lock()
        self.active = None
        self.thread = None
        self.cancelled = threading.Event()

    def submit(self, value):
        require(set(value)=={'binding','node','question','messages'}, 'Expected binding, node, question and messages.')
        require(isinstance(value['question'],str) and 0<len(value['question'])<=12000, 'Question is empty or too long.')
        require(isinstance(value['messages'],list) and len(value['messages'])<=12, 'Keep at most twelve recent messages.')
        for row in value['messages']:
            require(set(row)=={'role','text'} and row['role'] in {'user','assistant'} and isinstance(row['text'],str) and len(row['text'])<=12000, 'Invalid question history.')
        packet = bound_context(self.run,value['binding'],value['node'],include_supplements=True)
        with self.lock:
            require(self.active is None, 'A reader answer is already running.')
            identifier=uuid.uuid4().hex
            self.active=identifier;self.cancelled.clear()
            directory=self.run/'interactions'/identifier;directory.mkdir(parents=True)
            write_json(directory/'state.json',{'id':identifier,'state':'running','started':time.time(),'binding':value['binding'],'node':value['node']})
            thread=threading.Thread(target=self._answer,args=(identifier,value,packet),daemon=True)
            self.thread = thread; thread.start()
        return {'id':identifier,'state':'running'}

    def _answer(self, identifier, question, packet):
        directory=self.run/'interactions'/identifier
        state=load_json(directory/'state.json')
        try:
            config=load_json(self.run/'request.json')
            source=directory/'input';source.mkdir()
            packet, on_demand = packet
            for name,content in on_demand.items():
                write_json(source/name,content)
            write_json(source/'context.json',{**packet,'question':question['question'],'messages':question['messages']})
            write_json(source/'component-result.json',{'data':{'packet':'context.json'}})
            manifest={'files':tree_manifest(source)};manifest['sha256']=digest(manifest['files'])
            registry=registry_for(config)
            registry.configure(self.run)
            component_id=config['role_bindings'].get('reader_assistant',config['agent_component'])
            component=registry.get(component_id,'agent')
            work=directory/'work';work.mkdir()
            context=Context(self.run,work,identifier,config,{'reader_context':{'artifact':str(source),'manifest':manifest}},
                            self.cancelled.is_set,lambda *_:None)
            result=component.execute(Task('reader/'+identifier,component_id,5,role='reader_assistant'),context)
            result.validate();require(result.outcome=='complete' and result.session_id, 'The reader runtime returned no observed completed session.')
            validate(result.data,SCHEMAS['reader_assistant'])
            known={row['id'] for row in packet['source_items']}
            require(all(row['node'] is None or row['node'] in known for row in result.data['sources']), 'Answer cited an item outside the supplied evidence.')
            verify_tree(source,manifest)
            write_json(work/'component-result.json',asdict(result))
            frozen=freeze_tree(work,directory/'artifact')
            state.update(state='done',answer=result.data,session_id=result.session_id,usage=result.usage,synthetic=result.synthetic,
                         manifest=frozen,component=registry.manifest()['components'][component_id])
        except Exception as error:
            state.update(state='cancelled' if self.cancelled.is_set() else 'failed',error=type(error).__name__+': '+str(error))
        finally:
            state['ended']=time.time();write_json(directory/'state.json',state)
            with self.lock:self.active=None

    def status(self, identifier):
        require(len(identifier)==32 and all(ch in '0123456789abcdef' for ch in identifier), 'Invalid reader question ID.')
        return load_json(self.run/'interactions'/identifier/'state.json')

    def cancel(self):
        self.cancelled.set()
        return {'cancellation_requested':self.active is not None}

    def shutdown(self):
        self.cancelled.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=6)

    def annotate(self, value):
        require(set(value)=={'binding','node','text','state'}, 'Invalid annotation fields.')
        bound_context(self.run,value['binding'],value['node'])
        require(isinstance(value['text'],str) and len(value['text'])<=30000 and value['state'] in {'open','addressed'}, 'Invalid annotation content/state.')
        row={**value,'id':uuid.uuid4().hex,'created_at':time.time(),'changes_acceptance':False}
        write_json(self.run/'annotations'/(row['id']+'.json'),row)
        return row

    def annotations(self, binding):
        require(binding==selection(self.run)[2], 'The selected evidence version changed.')
        return [row for p in sorted((self.run/'annotations').glob('*.json')) if (row:=load_json(p))['binding']==binding]
