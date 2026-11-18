"""Isolated real classic-CLI approval components; status pipe never carries source text."""
import os, sys, json, hashlib, threading, inspect, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]/"Hermes_0.22.2/hermes-agent"
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(ROOT))

def digest(lines):
    return hashlib.sha256(json.dumps(lines,ensure_ascii=False).encode()).hexdigest()

def main():
    fd=int(sys.argv[1]);mode=sys.argv[2]
    integration=None
    def audit(event,args):
        if mode.startswith("int-"):
            if event=="socket.bind" and args[1]==("127.0.0.1",0):return
            if event=="socket.getaddrinfo" and args[0]=="127.0.0.1":return
            if event=="socket.connect" and integration is not None and args[1]==("127.0.0.1",integration.port):return
        if event in ("socket.connect","socket.bind","socket.sendto","socket.getaddrinfo","socket.gethostbyname","subprocess.Popen"):
            raise RuntimeError("external_io_forbidden")
    sys.addaudithook(audit)
    if mode.startswith("int-"):
        from _escalate_adapter_fixture import Integration
        try:
            integration=Integration(ROOT,mode)
        except BaseException as exc:
            import traceback
            os.write(fd,(json.dumps(dict(kind="error",type=type(exc).__name__,name=getattr(exc,"name",None),
                frames=[(f.f_code.co_name,n) for f,n in traceback.walk_tb(exc.__traceback__)]))+"\n").encode())
            return
    from cli import HermesCLI
    from prompt_toolkit.application import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import Layout, Window
    from hermes_cli.cli_footer_split import FooterSplit
    owner=HermesCLI.__new__(HermesCLI)
    for name in ("approval","clarify","connection","slash_confirm","model_picker","command_palette","sudo","secret"):
        setattr(owner,"_"+name+"_state",None)
    owner._approval_lock=threading.Lock()
    owner._voice_lock=threading.Lock()
    owner._voice_recording=owner._clarify_freetext=owner._agent_running=False
    owner._voice_recorder=owner.agent=None
    owner._approval_deadline=0
    owner._modal_input_snapshot=None
    owner._ring_bell=lambda **kwargs:None
    owner._persist_prompt_summary=lambda *args:None
    bindings=KeyBindings()
    owner._tui_bind_overlay_navigation(bindings)
    bindings.add("enter")(owner._tui_enter_overlay)
    bindings.add("c-c")(owner._tui_handle_ctrl_c)
    panel=owner._tui_overlay_widget(owner._get_approval_display_fragments,"_approval_state")
    app=Application(layout=Layout(FooterSplit([panel,Window(height=6)])),key_bindings=bindings,
                    full_screen=False)
    owner._app=app
    owner._paint_now=app.invalidate
    owner._invalidate=app.invalidate
    review=None
    keys=[]
    signal_count=0
    paint_count=0
    request_number=0
    control_fd=int(sys.argv[3]) if len(sys.argv)>3 else None
    footer=app.layout.container.children[-1]
    if mode=="reflow":footer.height=10
    owner._pet_queue_kitty_frame=lambda:None
    owner._install_resize_recovery(app)
    resize=app._on_resize
    def on_resize():
        nonlocal signal_count
        signal_count+=1
        resize()
    app._on_resize=on_resize
    redraw=app._redraw
    paused=False
    def controlled_redraw(*args,**kwargs):
        if not paused:redraw(*args,**kwargs)
    app._redraw=controlled_redraw

    def emit(value):
        os.write(fd,(json.dumps(value)+"\n").encode())
    def status(kind):
        nonlocal review
        state=owner._approval_state
        if not state:return
        review=state.get("approval_page_review") or review
        frame=state.get("approval_page_frame")
        data=dict(kind=kind,index=state.get("approval_page_index",0),
                  receipts=sorted(review.verified_pages) if review else [],
                  pages=len(frame.plan.pages) if frame else None,
                  view=bool(state.get("show_full")),choices=list(state["choices"]),
                  generation=review.generation if review else None,token=id(review.request_id) if review else None,
                  signals=signal_count,paint=paint_count,request=request_number,
                  expired=owner._approval_deadline<time.monotonic(),
                  size=[app.output.get_size().rows,app.output.get_size().columns])
        if kind=="paint":
            parts=frame.fragments if frame else owner._get_approval_display_fragments()
            lines=[line.rstrip() for line in "".join(p[1] for p in parts).splitlines()]
            data.update(hash=digest(lines),rows=len(lines),valid=owner._approval_current_page_is_complete() if frame else False)
        else:keys.append(data)
        emit(data)
    def after_render(sender):
        nonlocal paint_count
        paint_count+=1
        status("paint")
    app.after_render+=after_render
    app.key_processor.before_key_press+=lambda sender:status("key")
    def command():
        nonlocal paused
        value=os.read(control_fd,4096).decode().strip()
        if value=="pause":paused=True
        elif value=="resume":paused=False;app.invalidate()
        elif value=="footer":footer.height=6;app.invalidate()
        elif value=="expire":owner._approval_deadline=time.monotonic()-1
        status("control")
    def worker():
        nonlocal review,request_number
        try:
            if integration is not None:
                outcome=integration.run(owner)
                integration.close()
                emit(dict(kind="done",**outcome,cleared=owner._approval_state is None,
                    closed=review.closed if review else None,remaining=len(review.receipts) if review else 0,
                    app_running=app.is_running,tty=all(os.isatty(n) for n in (0,1,2)),source=str(Path(inspect.getfile(HermesCLI)).resolve().parent),
                    size=[app.output.get_size().rows,app.output.get_size().columns]))
                return
            description="short policy" if mode=="short" else json.dumps({"arguments":{"to":"test@example.invalid","body":"synthetic mail body "*500},"policy":"synthetic policy "*120})
            assert mode=="short" or len(description)>9000
            if mode=="unicode":
                description=json.dumps({"body":"한글 漢字😀 cafe\u0301 العربية  \n\n"*450,"policy":"정책 확인 "*100},ensure_ascii=False)+"\n\n  정책 확인  \n"
            for request_number in range(2 if mode=="repeat" else 1):
                review=None
                result=owner._approval_callback("native-"+"x"*100 if mode=="native" else "TC002 notice",description,
                    require_complete_display=mode!="native",allow_session=mode=="extended",allow_permanent=mode=="extended",approval_title="TC002")
                emit(dict(kind="resolved" if mode=="repeat" and request_number==0 else "done",result=result,cleared=owner._approval_state is None,
                          closed=review.closed if review else None,
                          remaining=len(review.receipts) if review else 0,
                          signals=signal_count,paint=paint_count,
                          max_key_index=max((k["index"] for k in keys),default=0),
                          max_key_receipts=max((len(k["receipts"]) for k in keys),default=0),
                          app_running=app.is_running,tty=all(os.isatty(n) for n in (0,1,2)),
                          source=str(Path(inspect.getfile(HermesCLI)).resolve().parent),
                          size=[app.output.get_size().rows,app.output.get_size().columns]))
        except BaseException as exc:
            import traceback
            emit(dict(kind="error",type=type(exc).__name__,name=getattr(exc,"name",None),
                frames=[(f.f_code.co_name,n) for f,n in traceback.walk_tb(exc.__traceback__)]))
        finally:
            if integration is not None:integration.close()
            app.loop.call_soon_threadsafe(app.exit)
    def start():
        if control_fd is not None:app.loop.add_reader(control_fd,command)
        threading.Thread(target=worker,daemon=True).start()
    app.run(pre_run=start)

if __name__=="__main__":main()
