"""TC-002 PTY-01..07: real OS terminal, live Application and production approval methods."""
import fcntl, os, sys, json, time, select, struct, termios, subprocess, signal, hashlib
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[2]/"Hermes_0.22.2/hermes-agent"
sys.path.insert(0,str(ROOT))
from tests.e2e.core.terminal._vt import Screen, char_width

class TerminalScreen(Screen):
    """Retain combining code points which the shared lightweight emulator drops."""
    def _csi(self,params,final):
        if params=="6" and final=="n":
            self.reply(self.y+1,self.x+1)
        super()._csi(params,final)
    def _print(self,ch):
        if char_width(ch)==0:
            x=self.x if self._pending_wrap else self.x-1
            while x>=0 and self.grid.lines[self.y][x] is None:x-=1
            if x>=0:self.grid.lines[self.y][x]+=ch
            return
        super()._print(ch)


class Terminal:
    def __init__(self,tmp_path,mode):
        self.mode=mode
        self.screen=TerminalScreen(30,100)
        self.deadline=time.monotonic()+30
        self.events=[];self.pending=b"";self.raw_count=0;self.floor=0
        self.master,slave=os.openpty()
        self.screen.reply=lambda row,col:os.write(self.master,f"\x1b[{row};{col}R".encode())
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",30,100,0,0))
        self.status,write=os.pipe()
        control,self.control=os.pipe()
        self.size=[30,100]
        env={k:os.environ[k] for k in ("PATH","LANG","LC_ALL") if k in os.environ}
        env.update(HOME=str(tmp_path),HERMES_HOME=str(tmp_path/"home"),TERM="xterm-256color",PYTHONUNBUFFERED="1")
        # Same controlling-terminal setup as the repository's PtyHermes helper.
        setup="import fcntl,os,sys,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);os.execv(sys.argv[1],sys.argv[1:])"
        try:
            self.proc=subprocess.Popen([sys.executable,"-c",setup,sys.executable,str(Path(__file__).with_name("_escalate_pty_child.py")),str(write),mode,str(control)],
                stdin=slave,stdout=slave,stderr=slave,env=env,cwd=tmp_path,start_new_session=True,pass_fds=(write,control))
        except BaseException:
            os.close(self.master);os.close(self.status);os.close(self.control)
            raise
        finally:
            os.close(slave);os.close(write);os.close(control)
    def pump(self):
        ready,_,_=select.select([self.master,self.status],[],[],0.05)
        for fd in ready:
            try:data=os.read(fd,65536)
            except OSError:data=b""
            if fd==self.master:
                self.raw_count+=len(data)
                self.screen.feed(data)
            else:
                self.pending+=data
                while b"\n" in self.pending:
                    line,self.pending=self.pending.split(b"\n",1)
                    item=json.loads(line);item["seq"]=len(self.events);self.events.append(item)
                    assert item["kind"]!="error", "child raised "+json.dumps(item)
    def wait(self,predicate):
        deadline=min(self.deadline,time.monotonic()+25)
        while time.monotonic()<deadline:
            for item in reversed(self.events):
                if predicate(item):return item
            self.pump()
        raise AssertionError("PTY event deadline exceeded; metadata="+json.dumps([(e["kind"],e.get("stage"),e.get("result"),e.get("outcome")) for e in self.events]))
    def painted(self,index=0,view=False):
        event=self.wait(lambda e:e["seq"]>=self.floor and e["kind"]=="paint" and e.get("size")==self.size and e["index"]==index and (not view or e["view"]))
        deadline=min(self.deadline,time.monotonic()+5)
        while time.monotonic()<deadline:
            lines=[line.rstrip() for line in self.screen.display()]
            for start in range(len(lines)-event["rows"]+1):
                h=hashlib.sha256(json.dumps(lines[start:start+event["rows"]],ensure_ascii=False).encode()).hexdigest()
                if h==event["hash"]:return event
            self.pump()
        raise AssertionError("PTY screen did not match painted approval panel")
    def send(self,data):
        self.floor=len(self.events)
        os.write(self.master,data)
    def command(self,value):
        self.floor=len(self.events)
        os.write(self.control,(value+"\n").encode())
        return self.wait(lambda e:e["seq"]>=self.floor and e["kind"]=="control")
    def resize(self,rows,columns):
        self.floor=len(self.events)
        self.size=[rows,columns]
        self.screen.resize(rows,columns)
        fcntl.ioctl(self.master,termios.TIOCSWINSZ,struct.pack("HHHH",rows,columns,0,0))
        os.killpg(self.proc.pid,signal.SIGWINCH)
    def finish(self,key,expected):
        self.send(key)
        result=self.wait(lambda e:e["kind"]=="done")
        assert result["result"]==expected
        assert result["tty"] and result["app_running"] and self.raw_count>0
        assert result["source"]==str(ROOT)
        assert result["size"]==self.size
        assert result["cleared"] and result["remaining"]==0
        if self.mode=="native":assert result["closed"] is None
        else:assert result["closed"]
        assert self.proc.wait(timeout=3)==0, "Application did not exit cleanly"
        return result
    def close(self):
        if self.proc.poll() is None:
            try:os.killpg(self.proc.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        try:self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid,signal.SIGKILL);self.proc.wait(timeout=3)
        os.close(self.master);os.close(self.status);os.close(self.control)

@pytest.mark.parametrize("scenario",["PTY-01","PTY-02","PTY-03","PTY-04","PTY-05","PTY-06","PTY-07"])
def test_real_terminal_approval(tmp_path,scenario):
    terminal=Terminal(tmp_path,"short" if scenario=="PTY-01" else "native" if scenario=="PTY-07" else "long")
    try:
        first=terminal.painted()
        if scenario=="PTY-01":
            assert first["pages"]==1 and first["valid"]
            terminal.finish(b"1","once")
        elif scenario=="PTY-02":
            count=first["pages"];assert count>1 and first["valid"]
            for index in range(1,count):
                terminal.send(b"\x1b[6~")
                event=terminal.painted(index)
                assert event["valid"] and event["receipts"]==list(range(index))
            terminal.send(b"\x1b[5~")
            event=terminal.painted(count-2)
            assert event["valid"] and event["receipts"]==list(range(count))
            terminal.finish(b"1","once")
        elif scenario=="PTY-03":terminal.finish(b"1","display_incomplete")
        elif scenario=="PTY-04":
            result=terminal.finish(b"\x1b[6~"*10+b"1","display_incomplete")
            assert result["max_key_index"]<=1 and result["max_key_receipts"]<=1
        elif scenario=="PTY-05":terminal.finish(b"2","deny")
        elif scenario=="PTY-06":terminal.finish(b"\x03","cancelled")
        else:
            assert first["pages"] is None and "view" in first["choices"]
            terminal.send(b"3")
            event=terminal.painted(view=True)
            assert "view" not in event["choices"] and event["pages"] is None
            terminal.finish(b"1","once")
    finally:terminal.close()
