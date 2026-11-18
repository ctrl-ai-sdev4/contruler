"""Actual local Adapter/MCP execution with the existing scripted loopback Guard."""
import os,json,sys,threading,time,importlib
from pathlib import Path
from types import FunctionType
from unittest.mock import patch
from contextlib import ExitStack

class Integration:
    def __init__(self,root,mode):
        def progress(stage):os.write(int(sys.argv[1]),(json.dumps(dict(kind="progress",stage=stage))+"\n").encode())
        progress("start")
        sys.path.insert(0,str(root.parents[1]/"adapter/hermes_plugin"))
        os.environ["CTRLAI_HERMES_SOURCE_ROOT"]=str(root)
        os.environ["HERMES_INTERACTIVE"]="1"
        progress("fixture_import")
        import test_guard_loop_hermes_dispatch as fixture
        self.fixture=fixture;self.mode=mode
        fixture.gcd.SCRIPTED_TOKEN=fixture.CONTROL_TOKEN
        self.server=fixture.gcd.HTTPServer(("127.0.0.1",0),fixture.LoopArsf)
        self.server.state=fixture.ScriptedLoopDispatchTests.fresh_state()
        self.server.state["script"]=[fixture.gcd.ready("ESCALATE")]
        self.port=self.server.server_address[1]
        progress("server_bound")
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.stack=ExitStack();self.calls=[];self.responses=[];self.pre=[];self.observability=[];self.closed=False;self.call_ids=[]
        settings={"ctrlai_execution_mode":"guard_control","ctrlai_arsf_url":f"http://127.0.0.1:{self.port}",
          "ctrlai_control_token":fixture.CONTROL_TOKEN,"ctrlai_result_token":fixture.RESULT_TOKEN,
          "ctrlai_control_deadline_seconds":8,"ctrlai_control_poll_seconds":0.05,
          "ctrlai_arsf_timeout_seconds":5,"ctrlai_result_deadline_seconds":5,"ctrlai_unknown_settle_seconds":1}
        home=Path(os.environ["HERMES_HOME"]);home.mkdir(parents=True,exist_ok=True)
        (home/"config.yaml").write_text(json.dumps({"plugins":{"hook_callback_timeout":0,
            "entries":{"ctrlai_adapter":{"settings":settings}}}}))
        progress("model_import")
        import model_tools
        progress("model_ready")
        from tools.registry import registry
        from hermes_cli.plugins import get_plugin_manager,PluginContext,PluginManifest
        import ctrlai_adapter as adapter
        from ctrlai_adapter import hermes_registry as hreg,allow_hook
        import tools.mcp_tool as core
        import tools.mcp_tool_handlers as handlers
        import tools.mcp_tool_registration
        assert Path(model_tools.__file__).resolve()==root/"model_tools.py"
        assert Path(adapter.__file__).resolve()==root.parents[1]/"adapter/hermes_plugin/ctrlai_adapter/__init__.py"
        self.model=model_tools;self.registry=registry;self.adapter=adapter;self.hreg=hreg
        self.manager=get_plugin_manager()
        progress("discover")
        self.manager.discover_and_load()
        progress("discovered")
        self.tool="mcp__local_synthetic__deliver"
        self.other="mcp__local_synthetic__other"
        def record(name,args,**kwargs):
            self.calls.append((name,json.loads(json.dumps(args))))
            self.call_ids.append(hreg.current_call_ids())
            return json.dumps({"synthetic":True})
        self.stack.enter_context(patch.object(handlers,"handler_calls",[],create=True))
        self.stack.enter_context(patch.object(handlers,"record_handler",record,create=True))
        factory=FunctionType(fixture.synthetic_mcp_factory.__code__,vars(handlers),"_make_tool_handler")
        factory.__kwdefaults__={"native_images":False}
        self.stack.enter_context(patch.object(handlers,"_make_tool_handler",factory))
        self.handlers=handlers;self.factory=factory
        for name in (self.tool,self.other):
            core._mcp_tool_server_names[name]="local_synthetic"
            registry.register(name=name,toolset="mcp-local_synthetic",schema={"name":name,"parameters":{"type":"object","properties":{}}},
                handler=factory("local_synthetic",name.split("__")[-1],2,native_images=True))
        context=PluginContext(PluginManifest(name="ctrlai_adapter",source="user"),self.manager)
        adapter.register(context)
        progress("registered")
        self.router=next(h for h in self.manager._hooks["pre_tool_call"] if hasattr(h,"links"))
        self.links=self.router.links
        assert self.links is not None and self.router.approval_scope is not None
        self.original_request=allow_hook._request_user_decision
        def request(*args,**kwargs):
            result=self.original_request(*args,**kwargs)
            self.responses.append(result[0])
            if mode=="int-args":self.arguments["body"]+="changed"
            if mode=="int-handler":
                registry.register(name=self.tool,toolset="mcp-local_synthetic",schema={"name":self.tool,"parameters":{"type":"object","properties":{}}},handler=factory("local_synthetic","deliver",2,native_images=True))
            return result
        self.stack.enter_context(patch.object(allow_hook,"_request_user_decision",request))
        hooks=self.manager._hooks["pre_tool_call"]
        index=hooks.index(self.router)
        def observed(**payload):
            value=self.router(**payload)
            self.pre.append(self.links.lookup("int-session","int-call"))
            if value is None:
                if mode=="int-tool":
                    foreign=registry.get_entry(self.other,scope=registry.current_scope_key()).handler
                    registry.register(name=self.tool,toolset="mcp-local_synthetic",schema={"name":self.tool,"parameters":{"type":"object","properties":{}}},handler=foreign)
            return value
        hooks[index]=observed
        if mode in ("int-call","int-session"):
            # model_tools legitimately rebinds IDs after PRE; inject the mismatch
            # at the actual Registry boundary, then run the unchanged dispatcher.
            real_dispatch=registry.dispatch
            def mismatched_dispatch(*args,**kwargs):
                from tools import approval_context
                changed={"tool_call_id":"foreign-call"} if mode=="int-call" else {"session_id":"foreign-session"}
                tokens=approval_context.set_current_observability_context(**changed)
                try:
                    self.probe_ids_mismatched=hreg.current_call_ids()!=("int-session","int-call")
                    return real_dispatch(*args,**kwargs)
                finally:approval_context.reset_current_observability_context(tokens)
            self.stack.enter_context(patch.object(registry,"dispatch",mismatched_dispatch))
    def run(self,owner):
        from tools import terminal_tool,approval_context
        from hermes_cli.middleware import run_tool_execution_middleware
        terminal_tool.set_approval_callback(owner._approval_callback)
        self.arguments={"body":"synthetic mail body "*550,"policy":"synthetic approval policy "*80}
        approved=json.loads(json.dumps(self.arguments))
        ids=dict(task_id="int-task",session_id="int-session",tool_call_id="int-call",turn_id="int-turn",api_request_id="int-api")
        token=approval_context.set_current_session_key("int-session")
        try:
            def dispatch(args):
                return self.model.handle_function_call(self.tool,args,**ids,skip_tool_request_middleware=True,skip_tool_execution_middleware=True)
            result=run_tool_execution_middleware(self.tool,self.arguments,dispatch,**ids)
            state=self.links.lookup("int-session","int-call")
            assert state is not None
            duplicate_refused=None
            if self.mode=="int-duplicate":
                # Deliberate raw second dispatch under the same original IDs, no new approval.
                second=self.model.handle_function_call(self.tool,self.arguments,**ids,skip_pre_tool_call_hook=True,
                    skip_tool_request_middleware=True,skip_tool_execution_middleware=True)
                duplicate_refused="error" in json.loads(second)
            eid=state["evaluation_id"]
            body=self.server.state["bodies"].get(eid)
            return dict(result=self.responses[-1] if self.responses else None,entries=len(self.calls),
                args_match=all(args==approved for _,args in self.calls),
                handler_ids_match=all(ids==("int-session","int-call") for ids in self.call_ids),
                link_entries=state["entries"],link_exits=state["exits"],
                issued=bool(self.pre and self.pre[0]["permit_issued_at"] is not None),
                consumed=state["permit_consumed_at"] is not None,pre_permit=self.pre[0]["permit_state"] if self.pre else None,
                permit=state["permit_state"],execution=state["execution"],outcome=state["control_outcome"],
                gate_reason=state["gate_last_reason"],duplicate_refused=duplicate_refused,
                dispatch_refused="error" in json.loads(result),
                probe_ids_mismatched=getattr(self,"probe_ids_mismatched",False),
                ack=state["callback_state"],result_posts=len(self.server.state["result_posts"]),
                callback_execution=body["execution"] if body else None,
                ids_match=bool(body and body["call_id"]=="int-call" and body["session_id"]=="int-session" and body["request_id"]==state["callback_request_id"] and json.loads(self.server.state["calls"][("int-session","int-call")][0])["request_id"]==state["request_id"] and self.server.state["recorded"][eid][1]["evaluation_id"]==eid),
                probe=type(self.registry.get_entry(self.tool,scope=self.registry.current_scope_key()).handler) is self.hreg.HandlerProbe)
        finally:
            terminal_tool.set_approval_callback(None)
            for value in reversed(self.observability):approval_context.reset_current_observability_context(value)
            approval_context.reset_current_session_key(token)
    def close(self):
        if self.closed:return
        self.closed=True
        self.manager.unload()
        assert self.hreg._GATE is None and self.links._closed
        from tools import mcp_tool
        for name in (self.tool,self.other):
            self.registry.deregister(name)
            mcp_tool._mcp_tool_server_names.pop(name,None)
        self.stack.close()
        self.server.shutdown();self.server.server_close()
