import asyncio, json, os, re, logging, secrets, base64, math, time, glob
from collections import deque
from pathlib import Path
from html import escape
from aiohttp import web, ClientSession, ClientTimeout, BasicAuth, WSMsgType

logging.basicConfig(level=logging.INFO)
LOG=logging.getLogger("roverd")
PATH=Path("/data/config.json")
DEFAULT=dict(board="",token="",host="",name="esp32cam",description="ESP32-CAM rover",private=False,speed=200,ln=1500,rn=1500,ls=400,rs=400,li=False,ri=True,tmin=1000,tmax=2000,ti=False,video=True,resolution="VGA",quality=12,fps=15,crf=23,tiltHome=0)
def validate(c):
    if set(c)!=set(DEFAULT): raise ValueError("Unexpected configuration fields")
    for k in ("board","host"):
        if not isinstance(c[k],str) or not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}",c[k]): raise ValueError("Use a hostname or IPv4 address for "+k)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}",c["name"]): raise ValueError("Invalid rover name")
    if not isinstance(c["token"],str) or not 8<=len(c["token"])<=128: raise ValueError("Invalid board password")
    if not isinstance(c["description"],str) or len(c["description"])>128: raise ValueError("Invalid description")
    for k,a,b in [("speed",1,500),("ln",1400,1600),("rn",1400,1600),("ls",50,400),("rs",50,400),("tmin",1000,1499),("tmax",1501,2000)]:
        if type(c[k]) is not int or not a<=c[k]<=b: raise ValueError("Invalid "+k)
    if c["resolution"] not in ("QVGA","VGA","SVGA","XGA"): raise ValueError("Invalid resolution")
    for k,a,b in [("quality",10,40),("fps",5,25),("crf",15,35),("tiltHome",-45,45)]:
        if type(c[k]) is not int or not a<=c[k]<=b: raise ValueError("Invalid "+k)
    for k in ("private","li","ri","ti","video"):
        if type(c[k]) is not bool: raise ValueError("Invalid "+k)
    return c
def save(c):
    PATH.parent.mkdir(parents=True,exist_ok=True)
    tmp=PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(c,indent=2));tmp.chmod(0o600);tmp.replace(PATH)
def load():
    if PATH.exists(): return validate({**DEFAULT,**json.loads(PATH.read_text())})
    return DEFAULT.copy()

class Rover:
    def __init__(self):
        self.c=load();self.generation=0;self.left=self.right=0;self.angle=0;self.light=False;self.connected=False;self.board_ok=False;self.video_status="stopped";self.control=None;self.session=None;self.io=asyncio.Lock();self.maintenance=False;self.test_until=0;self.camera_generation=-1;self.flash_task=None;self.flash_log=deque(maxlen=300);self.flash_status="idle";self.angle=self.c["tiltHome"]
    def stop(self): self.left=self.right=0
    def config_ready(self): return bool(self.c["board"] and self.c["host"] and self.c["token"])
    def output(self):
        c=self.c
        def wheel(v,n,s,i): return max(1000,min(2000,round(n+(-1 if i else 1)*v*s/c["speed"])))
        a=(-self.angle if c["ti"] else self.angle)
        return dict(left=wheel(self.left,c["ln"],c["ls"],c["li"]),right=wheel(self.right,c["rn"],c["rs"],c["ri"]),neutralLeft=c["ln"],neutralRight=c["rn"],tilt=round(c["tmin"]+(a+45)/90*(c["tmax"]-c["tmin"])),light=self.light)
    async def apply(self):
        async with self.io:
            c=self.c
            try:
                async with self.session.post("http://"+c["board"]+"/output",json=self.output(),auth=BasicAuth("admin",c["token"])) as resp:
                    resp.raise_for_status(); self.board_ok=True
            except (Exception) as exc:
                self.board_ok=False;self.stop();raise RuntimeError("Hardware pipe unavailable") from exc
    def state(self):
        return dict(type="roverState",state=dict(drivingMode=self.board_ok,dockAssist=None,docking=None,docked=None,battery=dict.fromkeys(("percent","charging","low","critical","needsCharge")),headlightOn=self.light if self.board_ok else None,laserOn=None))
    def hello(self):
        c=self.c
        return dict(type="hello",name=c["name"],description=c["description"],maxWheelSpeed=c["speed"],private=dict(enabled=c["private"]),cameraServo=dict(enabled=True,minAngle=-45,maxAngle=45,homeAngle=0,nudgeDegrees=5,allowRawPulse=False,minPulseUs=c["tmin"],maxPulseUs=c["tmax"],invert=c["ti"]),headlight=dict(enabled=True,initialOn=False),media=dict(rtspPort=8554,video=dict(enabled=c["video"],profile="jpeg-relay",publishUrl=f'rtsp://{c["host"]}:8554/{c["name"]}',"-an","-vf","fps=2,scale=480:-2","-c:v","mjpeg","-q:v","5","-f","image2","-update","1","-atomic_writing","1","/tmp/preview.jpg"),audioCapture=dict(enabled=False),audioPlayback=dict(enabled=False)))
    async def command(self,d):
        if not isinstance(d,dict) or not isinstance(d.get("id"),str): return
        ack=dict(type="ack",id=d["id"],status="ok")
        try:
            t=d.get("type")
            if t=="drive":
                v=d["driveDirect"];l,r=v["left"],v["right"]
                if type(l) is not int or type(r) is not int: raise ValueError("Invalid wheel speed")
                s=self.c["speed"];self.left=max(-s,min(s,l));self.right=max(-s,min(s,r))
            elif t=="servo":
                v=d["servo"];a=v.get("angle",None)
                if a is None: a=self.angle+v["nudge"]
                if type(a) not in (int,float) or not math.isfinite(a): raise ValueError("Invalid angle")
                self.angle=max(-45,min(45,a))
            elif t=="headlight":
                a=d["headlight"]["action"]
                if a not in ("on","off","toggle"): raise ValueError("Invalid action")
                self.light=not self.light if a=="toggle" else a=="on"
            elif t=="cancelDocking": self.stop()
            else: raise ValueError("Unsupported command")
            await self.apply()
        except Exception as e: ack.update(status="error",error=str(e))
        await self.control.send_json(ack)
        await self.control.send_json(self.state())
    async def heartbeat(self):
        last=None
        while True:
            if self.config_ready() and not (self.flash_task and not self.flash_task.done()):
                if not self.connected and time.monotonic()>self.test_until: self.stop()
                try: await self.apply()
                except RuntimeError: pass
                current=self.state()
                if current!=last and self.connected and self.control:
                    try: await self.control.send_json(current)
                    except Exception: pass
                last=current
            await asyncio.sleep(.15)
    async def mrr(self):
        while True:
            if self.config_ready() and not self.maintenance:
                try:
                    async with self.session.ws_connect("ws://"+self.c["host"]+":65037/rover",heartbeat=10,max_msg_size=65536,timeout=3) as ws:
                        self.control=ws;self.stop();self.connected=True
                        await ws.send_json(self.hello());await ws.send_json(self.state())
                        async for msg in ws:
                            if msg.type==WSMsgType.TEXT:
                                try: d=json.loads(msg.data)
                                except ValueError: continue
                                await self.command(d)
                except Exception as e: LOG.warning("MRR disconnected: %s",e)
                finally:
                    self.connected=False;self.control=None;self.stop()
                    try: await self.apply()
                    except RuntimeError: pass
            await asyncio.sleep(2)
    async def video(self):
        while True:
            if not self.config_ready() or not self.c["video"] or self.maintenance:
                self.video_status="disabled";await asyncio.sleep(1);continue
            c=self.c.copy();g=self.generation
            proc=None
            try:
                async with self.session.post("http://"+c["board"]+"/camera",json=dict(resolution=c["resolution"],quality=c["quality"]),auth=BasicAuth("admin",c["token"])) as response: response.raise_for_status()
                proc=await asyncio.create_subprocess_exec("ffmpeg","-nostdin","-loglevel","warning","-rw_timeout","5000000","-f","mpjpeg","-i",f'http://{c["board"]}:81/stream',"-an","-c:v","libx264","-preset","ultrafast","-tune","zerolatency","-pix_fmt","yuv420p","-r",str(c["fps"]),"-crf",str(c["crf"]),"-g",str(c["fps"]),"-f","rtsp","-rtsp_transport","tcp",f'rtsp://{c["host"]}:8554/{c["name"]}')
                self.video_status="encoder started"
                while proc.returncode is None and g==self.generation and not self.maintenance: await asyncio.sleep(.5)
            except Exception as e: LOG.warning("Video: %s",e)
            finally:
                if proc and proc.returncode is None:
                    proc.terminate()
                    try: await asyncio.wait_for(proc.wait(),3)
                    except asyncio.TimeoutError: proc.kill();await proc.wait()
                self.video_status="retrying"
            await asyncio.sleep(2)

r=Rover()
ADMIN=os.environ.get("ADMIN_PASSWORD","")
if len(ADMIN)<8: raise RuntimeError("Set ADMIN_PASSWORD to at least eight characters")
@web.middleware
async def auth(req,handler):
    expected="Basic "+base64.b64encode(("admin:"+ADMIN).encode()).decode()
    if not secrets.compare_digest(req.headers.get("Authorization",""),expected): return web.Response(status=401,headers={"WWW-Authenticate":'Basic realm="RoverD"'})
    return await handler(req)
async def index(req):
    return web.FileResponse("/app/ui.html")
async def configure(req):
    data=await req.json()
    if r.flash_task and not r.flash_task.done(): return web.json_response({"error":"Flashing in progress"},status=409)
    try:
        c=validate(data)
        r.stop();r.connected=False
        if r.config_ready():
            try: await r.apply()
            except RuntimeError: pass
        if r.control: await r.control.close()
        save(c);r.c=c;r.generation+=1;r.board_ok=False
    except (ValueError,KeyError,OSError) as e: return web.Response(status=400,text=str(e))
    return web.json_response({"ok":True})
async def status(req):
    board={}
    if r.config_ready():
        try:
            async with r.session.get("http://"+r.c["board"]+"/status",auth=BasicAuth("admin",r.c["token"])) as response:
                response.raise_for_status();board=await response.json()
        except Exception: pass
    return web.json_response(dict(mrr=r.connected,hardware=r.board_ok,video=r.video_status,board=board,maintenance=r.maintenance,flash=r.flash_status,log=list(r.flash_log),ports=ports()))
async def config(req): return web.json_response(r.c)
async def preview(req):
    p=Path("/tmp/preview.jpg")
    if not p.exists() or time.time()-p.stat().st_mtime>5: return web.Response(status=404)
    return web.FileResponse(p,headers={"Cache-Control":"no-store"})
async def maintenance(req):
    d=await req.json()
    if type(d.get("enabled")) is not bool: return web.Response(status=400)
    if r.flash_task and not r.flash_task.done(): return web.Response(status=409)
    r.stop();r.test_until=0;r.maintenance=d["enabled"];r.generation+=1
    if r.control: await r.control.close()
    if r.config_ready():
        try: await r.apply()
        except RuntimeError: pass
    return web.json_response({"ok":True})
async def test(req):
    if not r.maintenance or not r.config_ready() or (r.flash_task and not r.flash_task.done()): return web.Response(status=409,text="Enter maintenance mode first")
    d=await req.json()
    try:
        l,rr,a,light=d["left"],d["right"],d["angle"],d["light"]
        if type(l) is not int or type(rr) is not int or abs(l)>50 or abs(rr)>50 or type(a) not in (int,float) or not -45<=a<=45 or type(light) is not bool: raise ValueError()
    except (KeyError,ValueError,TypeError): return web.Response(status=400)
    r.left=l;r.right=rr;r.angle=a;r.light=light;r.test_until=time.monotonic()+.4
    try: await r.apply()
    except RuntimeError as e: return web.Response(status=503,text=str(e))
    return web.json_response({"ok":True})
def ports():
    return sorted(set(glob.glob("/dev/ttyUSB*")+glob.glob("/dev/ttyACM*")+glob.glob("/dev/esp32")))
async def flash_worker(port):
    r.flash_status="flashing";r.flash_log.clear()
    try:
        proc=await asyncio.create_subprocess_exec("python","-m","esptool","--chip","esp32","--port",port,"--baud","115200","write_flash","0x1000","/firmware/bootloader.bin","0x8000","/firmware/partitions.bin","0xe000","/firmware/boot_app0.bin","0x10000","/firmware/firmware.bin",stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
        async def read():
            while True:
                line=await proc.stdout.readline()
                if not line: break
                r.flash_log.append(line.decode(errors="replace").strip())
            return await proc.wait()
        try: code=await asyncio.wait_for(read(),180)
        except asyncio.TimeoutError: proc.kill();await proc.wait();raise RuntimeError("Flash timed out")
        r.flash_status="success" if code==0 else "failed"
    except Exception as e: r.flash_log.append(str(e));r.flash_status="failed"
async def flash(req):
    if not r.maintenance or (r.flash_task and not r.flash_task.done()): return web.Response(status=409,text="Enter maintenance mode first")
    d=await req.json();port=d.get("port")
    if port not in ports(): return web.Response(status=400,text="Serial device unavailable")
    r.stop();r.test_until=0
    r.flash_task=asyncio.create_task(flash_worker(port))
    return web.json_response({"ok":True})
async def firmware(req):
    name=req.match_info["name"]
    if name not in ("bootloader.bin","partitions.bin","boot_app0.bin","firmware.bin","merged.bin"): raise web.HTTPNotFound()
    return web.FileResponse("/firmware/"+name)
async def lifecycle(app):
    async with ClientSession(timeout=ClientTimeout(total=.6)) as session:
        r.session=session
        tasks=[asyncio.create_task(f()) for f in (r.heartbeat,r.mrr,r.video)]
        yield
        r.connected=False;r.stop()
        if r.config_ready():
            try: await r.apply()
            except RuntimeError: pass
        for t in tasks:t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
app=web.Application(middlewares=[auth],client_max_size=16384)
app.add_routes([web.get("/",index),web.post("/save",configure),web.get("/status",status),web.get("/config",config),web.get("/preview",preview),web.post("/maintenance",maintenance),web.post("/test",test),web.post("/flash",flash),web.get("/firmware/{name}",firmware)])
app.cleanup_ctx.append(lifecycle)
if __name__=="__main__": web.run_app(app,port=8080)
