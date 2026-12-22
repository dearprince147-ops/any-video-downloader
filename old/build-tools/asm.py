import ast, os, re
src=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','app-dev-curses-v1.2.py'),encoding='utf-8').read(); L=src.split('\n')
def seg(n):
    start=min([n.lineno]+[d.lineno for d in getattr(n,'decorator_list',[])])-1
    return '\n'.join(L[start:n.end_lineno])
top={}
for n in ast.parse(src).body:
    if hasattr(n,'name'): top[n.name]=seg(n)
    elif isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name): top[n.targets[0].id]=seg(n)
def rep(s,a,b):
    assert s.count(a)==1,(s.count(a),a); return s.replace(a,b)
top['UPDATE_HINT']='UPDATE_HINT = " (try updating in settings)"'
top['classify_failure']=rep(top['classify_failure'],'trunc(raw, 80)','raw[:80]')
top['Job']=rep(top['Job'],'self.res = res\n','self.res = res\n        self.duration = None\n')
e=top['Engine']
def method(e,name,new):
    lines=e.split('\n')
    node=[m for m in ast.parse(e).body[0].body if getattr(m,'name','')==name][0]
    lines[node.lineno-1:node.end_lineno]=new.rstrip('\n').split('\n')
    return '\n'.join(lines)
e=method(e,'__init__','''    def __init__(self, out_dir, parallel, res):
        self.out_dir, self.parallel, self.res = out_dir, parallel, res
        self.ytcmd, self.extra_flags = None, []
        self.ready, self.hold, self.blocker = False, False, None
        self.status, self.installing = "", False
        self.parked = []            # last session's downloads, not restored yet
        self.jobs = []
        self.lock = threading.RLock()
        self.dirty = False
        self.free_bytes = None
        self.low_space = False
        self._space_t = 0.0
        self.events = collections.deque(maxlen=20)''')
e=method(e,'save_queue','''    def save_queue(self):
        with self.lock:
            items = [{"url": j.url, "title": j.title, "res": j.res} for j in self.jobs if j.state in UNFINISHED_STATES]
            items += self.parked
            self.dirty = False
        save_json(QUEUE_PATH, items)

    def running(self):
        return sum(1 for j in self.jobs if j.state in RUNNING_STATES)

    def restore(self):
        items, self.parked, n = self.parked, [], 0
        for it in items:
            added, _ = self.add([it["url"]], res=it.get("res", LEGACY_QUALITY))
            if added:
                added[0].title, n = it.get("title"), n + 1
        self.dirty = True
        return n''')
e=method(e,'pause','''    def pause(self, j):
        with self.lock:
            if j.state in ("starting", "downloading"):
                j.intent, j.state = "pause", "stopping"
                self._kill(j)
            elif j.state in ("queued", "retrying"):
                j.state, self.dirty = "paused", True
            elif j.state == "processing":
                return "Can't pause while finishing. It only takes a moment"''')
e=method(e,'resume','''    def resume(self, j):
        with self.lock:
            if j.state == "paused":
                j.state, j.attempt, self.dirty = "queued", 0, True''')
e=method(e,'toggle','''    def toggle(self, j):
        return self.resume(j) if j.state == "paused" else self.pause(j)''')
e=method(e,'cancel','''    def cancel(self, j):
        with self.lock:
            if j.state in ("starting", "downloading", "processing"):
                j.intent, j.state = "cancel", "stopping"
                self._kill(j)
            elif j.state in ("queued", "paused", "retrying"):
                j.state, self.dirty = "cancelled", True
            elif j.state == "failed":
                self.jobs.remove(j)
                self.dirty = True''')
e=method(e,'retry','''    def retry(self, j):
        with self.lock:
            if j.state in ("failed", "cancelled"):
                j.state, j.attempt, j.error, j.error_raw = "queued", 0, None, None
                j.tail.clear()
                self.dirty = True''')
e=rep(e,'if self.low_space or self.updating:','if not self.ready or self.hold or self.low_space:')
e=rep(e,'|%(info.title)s")','|%(info.duration)s|%(info.title)s")')
e=rep(e,'line.split("|", 13)','line.split("|", 14)')
e=rep(e,'len(p) < 14','len(p) < 15')
e=rep(e,'clean(p[13])','clean(p[14])')
e=rep(e,'h, fps = num(p[11]), num(p[12])','h, fps = num(p[11]), num(p[12])\n                j.duration = num(p[13]) or j.duration')
e=rep(e,'            self.event(f"#{j.id} resumed from {fmt_bytes(int(m.group(1)))} (partial file reused)", "good")\n','')
e=rep(e,'self.event(f"#{j.id} server can\'t resume - this stream restarts from 0", "warn")','self.event("The server can\'t resume, so this one restarts from 0", "warn")')
e=re.sub(r'self\.event\(f"#\{j\.id\} finished".*\n','self.event(f"Saved {(j.title or \'video\')[:40]}", "good")\n',e)
e=rep(e,'self.event(f"#{j.id} FAILED: {friendly}", "bad")','self.event(f"Failed: {friendly}", "bad")')
e=re.sub(r'\n        self\.event\(f"#\{j\.id\} \{why\} - auto-retry.*','',e)
top['Engine']=e
t=open('t.py',encoding='utf-8').read()
t=re.sub(r'^#@(\w+)$',lambda m: top[m.group(1)]+'\n' if m.group(1) not in ('UPDATE_HINT','PERMANENT_ERRORS') else top[m.group(1)],t,flags=re.M)
open('app.py','w',encoding='utf-8').write(t)