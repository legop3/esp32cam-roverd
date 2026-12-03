import asyncio, json, os, re, logging, secrets, base64, math, time, ssl, subprocess, ipaddress
from collections import deque
from pathlib import Path
from html import escape
from aiohttp import web, ClientSession, ClientTimeout, BasicAuth, WSMsgType

logging.basicConfig(level=logging.INFO)
LOG=logging.getLogger("roverd")
PATH=Path(os.environ.get("CONFIG_PATH","/data/config.json"))
DEFAULT=dict(board="",token="",host="",name="esp32cam",description="ESP32-CAM rover",private=False,speed=200,ln=1500,rn=1500,ls=400,rs=400,li=False,ri=True,tmin=1000,tmax=2000,ti=False,video=True,resolution="VGA",quality=12,fps=15,crf=23,tiltHome=0,mirror=False,flip=False,exposureAuto=True,exposure=300,bitrate=0)
def validate(c):
    if set(c)!=set(DEFAULT): raise ValueError("Unexpected configuration fields")
    for k in ("board","host"):
        if not isinstance(c[k],str) or (c[k] and not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}",c[k])): raise ValueError("Use a hostname or IPv4 address for "+k)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}",c["name"]): raise ValueError("Invalid rover name")
    if not isinstance(c["token"],str) or (c["token"] and not 8<=len(c["token"])<=128): raise ValueError("Invalid board password")
    if not isinstance(c["description"],str) or len(c["description"])>128: raise ValueError("Invalid description")
    for k,a,b in [("speed",1,500),("ln",1400,1600),("rn",1400,1600),("ls",50,400),("rs",50,400),("tmin",1000,1499),("tmax",1501,2000)]:
        if type(c[k]) is not int or not a<=c[k]<=b: raise ValueError("Invalid "+k)
    if c["resolution"] not in ("QVGA","VGA","SVGA","XGA"): raise ValueError("Invalid resolution")
    for k,a,b in [("quality",10,40),("fps",5,25),("crf",15,35),("tiltHome",-45,45),("exposure",0,1200),("bitrate",0,8000)]:
        if type(c[k]) is not int or not a<=c[k]<=b: raise ValueError("Invalid "+k)
    for k in ("private","li","ri","ti","video","mirror","flip","exposureAuto"):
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
        self.c=load();self.generation=0;self.left=self.right=0;self.angle=0;self.light=False;self.connected=False;self.board_ok=False;self.video_status="stopped";self.control=None;self.session=None;self.io=asyncio.Lock();self.maintenance=False;self.test_until=0;self.camera_generation=-1;self.pipe=None;self.pipe_ack=None;self.output_sent=0;self.output_acked=0;self.output_timeouts=0;self.last_ack_ms=None;self.pipe_status={};self.board_events=deque(maxlen=200);self.board_event_keys=set();self.board_last_seen=None;self.frame=None;self.frame_seq=0;self.frame_event=asyncio.Event();self.frame_time=0;self.video_pipe=None;self.changes=asyncio.Lock();self.events=deque(maxlen=200);self.management_connected=False;self.manager=None;self.updating=False;self.angle=self.c["tiltHome"]
    def log(self,message):
        self.events.append({"time":time.time(),"message":str(message)[:500]})
        LOG.info("%s",message)
    def stop(self): self.left=self.right=0
    def config_ready(self): return bool(self.c["host"] and self.c["token"])
    def output(self):
        c=self.c
        def wheel(v,n,s,i): return max(1000,min(2000,round(n+(-1 if i else 1)*v*s/c["speed"])))
        a=(-self.angle if c["ti"] else self.angle)
        return dict(left=wheel(self.left,c["ln"],c["ls"],c["li"]),right=wheel(self.right,c["rn"],c["rs"],c["ri"]),neutralLeft=c["ln"],neutralRight=c["rn"],tilt=round(c["tmin"]+(a+45)/90*(c["tmax"]-c["tmin"])),light=self.light)
    async def apply(self):
        async with self.io:
            pipe=self.pipe
            if pipe is None or pipe.closed:
                self.board_ok=False;self.stop();raise RuntimeError("Hardware pipe unavailable")
            try:
                self.pipe_ack=asyncio.get_running_loop().create_future()
                ident=secrets.token_hex(8)
                self.pipe_ack_id=ident
                started=time.monotonic()
                await pipe.send_json(dict(type="output",id=ident,**self.output(),camera={k:self.c[k] for k in ("resolution","quality","mirror","flip","exposureAuto","exposure")},video=self.c["video"]))
                self.output_sent+=1
                await asyncio.wait_for(self.pipe_ack,2.0)
                if self.pipe is not pipe: raise RuntimeError("Hardware socket replaced")
                self.output_acked+=1;self.last_ack_ms=round((time.monotonic()-started)*1000,1)
                self.board_ok=True
            except Exception as exc:
                self.board_ok=False;self.stop()
                self.log("Hardware output failed: "+type(exc).__name__+": "+str(exc))
                if isinstance(exc,asyncio.TimeoutError): self.output_timeouts+=1
                # Do not tear down a live connection on an isolated missed ACK.
                # The firmware watchdog stops the wheels; the next snapshot is neutral.
                # WebSocket heartbeat detects an actually dead connection.
                raise RuntimeError("Hardware pipe unavailable") from exc
            finally: self.pipe_ack=None
    def state(self):
        return dict(type="roverState",state=dict(drivingMode=self.board_ok,dockAssist=None,docking=None,docked=None,battery=dict.fromkeys(("percent","charging","low","critical","needsCharge")),headlightOn=self.light if self.board_ok else None,laserOn=None))
    def hello(self):
        c=self.c
        return dict(type="hello",name=c["name"],description=c["description"],maxWheelSpeed=c["speed"],private=dict(enabled=c["private"]),cameraServo=dict(enabled=True,minAngle=-45,maxAngle=45,homeAngle=c["tiltHome"],nudgeDegrees=5,allowRawPulse=False,minPulseUs=c["tmin"],maxPulseUs=c["tmax"],invert=c["ti"]),headlight=dict(enabled=True,initialOn=False),media=dict(rtspPort=8554,video=dict(enabled=c["video"],profile="jpeg-relay",publishUrl=f'rtsp://{c["host"]}:8554/{c["name"]}'),audioCapture=dict(enabled=False),audioPlayback=dict(enabled=False)))
    async def command(self,d):
        if not isinstance(d,dict) or not isinstance(d.get("id"),str): return
        if self.maintenance or self.updating or not self.connected: return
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
            if self.c["token"] and not self.updating:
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
            if self.config_ready() and not self.maintenance and not self.updating:
                try:
                    generation=self.generation
                    async with self.session.ws_connect("ws://"+self.c["host"]+":65037/rover",heartbeat=10,max_msg_size=65536,timeout=3) as ws:
                        if generation!=self.generation or self.maintenance or self.updating: continue
                        self.control=ws;self.stop();self.connected=True;self.log("MRR control connected")
                        await ws.send_json(self.hello());await ws.send_json(self.state())
                        async for msg in ws:
                            if msg.type==WSMsgType.TEXT:
                                try: d=json.loads(msg.data)
                                except ValueError: continue
                                await self.command(d)
                except Exception as e: self.log("MRR control disconnected: "+str(e))
                finally:
                    self.connected=False;self.control=None;self.stop()
                    try: await self.apply()
                    except RuntimeError: pass
            await asyncio.sleep(2)
    def video_wait_reason(self):
        if not self.c["video"]: return "disabled by configuration"
        if not self.c["token"]: return "waiting for board pairing"
        if self.updating: return "applying configuration"
        if self.pipe is None or self.pipe.closed: return "waiting for ESP32 control"
        if self.pipe_status.get("camera") is False: return "camera initialization failed: "+str(self.pipe_status.get("cameraError","unknown error"))
        if self.pipe_status.get("videoTask") is False: return "ESP32 video task failed to start"
        if self.pipe_status.get("videoEnabled") is False: return "waiting for ESP32 to enable video"
        if self.video_pipe is None or self.video_pipe.closed: return "waiting for ESP32 video socket"
        return None
    async def video(self):
        while True:
            reason=self.video_wait_reason()
            if reason:
                self.video_status=reason;await asyncio.sleep(1);continue
            c=self.c.copy();g=self.generation
            proc=None
            try:
                Path("/tmp/preview.jpg").unlink(missing_ok=True)
                args=["ffmpeg","-nostdin","-loglevel","warning","-rw_timeout","5000000","-f","mpjpeg","-i","http://127.0.0.1:8080/internal/mjpeg"]
                if not self.maintenance and c["host"]:
                    args+=["-an","-c:v","libx264","-preset","ultrafast","-tune","zerolatency","-pix_fmt","yuv420p","-r",str(c["fps"]),"-crf",str(c["crf"]),"-g",str(c["fps"])]
                    if c["bitrate"]: args+=["-maxrate",str(c["bitrate"])+"k","-bufsize",str(c["bitrate"])+"k"]
                    args+=["-f","rtsp","-rtsp_transport","tcp",f'rtsp://{c["host"]}:8554/{c["name"]}']
                args+=["-an","-vf","fps=2,scale=480:-2","-c:v","mjpeg","-threads","1","-q:v","5","-f","image2","-update","1","-atomic_writing","1","/tmp/preview.jpg"]
                proc=await asyncio.create_subprocess_exec(*args,stderr=asyncio.subprocess.PIPE)
                async def drain():
                    async for line in proc.stderr:
                        self.log("Video: "+line.decode(errors="replace").strip())
                reader=asyncio.create_task(drain())
                self.video_status="waiting for frames"
                started=time.monotonic()
                try:
                    while proc.returncode is None and g==self.generation and not self.updating and self.video_pipe is not None and not self.video_pipe.closed:
                        p=Path("/tmp/preview.jpg")
                        fresh=p.exists() and time.time()-p.stat().st_mtime<5
                        self.video_status=("preview only" if self.maintenance or not c["host"] else "encoding") if fresh else "waiting for frames"
                        if not fresh and time.monotonic()-started>15: raise RuntimeError("No fresh camera frames")
                        await asyncio.sleep(.5)
                finally:
                    reader.cancel()
                    await asyncio.gather(reader,return_exceptions=True)
            except Exception as e: self.log("Video retry: "+str(e))
            finally:
                if proc and proc.returncode is None:
                    try: proc.terminate()
                    except ProcessLookupError: pass
                    try: await asyncio.wait_for(proc.wait(),3)
                    except asyncio.TimeoutError: proc.kill();await proc.wait()
                self.video_status="retrying"
            await asyncio.sleep(2)

r=Rover()
ADMIN=os.environ.get("ADMIN_PASSWORD","")

@web.middleware
async def auth(req,handler):
    if req.path in ("/health","/pipe/control","/pipe/video"): return await handler(req)
    if req.path=="/internal/mjpeg":
        if req.remote!="127.0.0.1": return web.Response(status=403)
        return await handler(req)
    if req.method=="POST" and req.content_type!="application/json": return web.Response(status=415)
    expected="Basic "+base64.b64encode(("admin:"+ADMIN).encode()).decode()
    if ADMIN and not secrets.compare_digest(req.headers.get("Authorization",""),expected): return web.Response(status=401,headers={"WWW-Authenticate":'Basic realm="RoverD"'})
    return await handler(req)
async def index(req):
    return web.FileResponse("/app/ui.html")
async def change_config(c, close_manager=True):
    c=validate(c)
    async with r.changes:
        r.updating=True;r.generation+=1;r.connected=False;r.stop();r.test_until=0
        try:
            if r.control: await r.control.close()
            if close_manager and r.manager: await r.manager.close()
            if r.pipe is not None:
                try: await r.apply()
                except RuntimeError: pass
            save(c);old_token=r.c["token"];r.c=c;r.angle=c["tiltHome"];r.board_ok=False
            if old_token!=c["token"]:
                if r.pipe is not None: await r.pipe.close()
                if r.video_pipe is not None: await r.video_pipe.close()
            r.log("Configuration saved")
        finally: r.updating=False
async def configure(req):
    try: await change_config(await req.json())
    except (ValueError,KeyError,TypeError,OSError) as e: return web.Response(status=400,text=str(e))
    return web.json_response({"ok":True})
async def backup(req):
    return web.json_response(r.c,headers={"Content-Disposition":"attachment; filename=esp32cam-roverd.json","Cache-Control":"no-store"})
async def reset(req):
    if not r.maintenance: return web.Response(status=409,text="Enter maintenance first")
    async with r.changes:
        r.updating=True;r.generation+=1;r.stop();r.test_until=0;r.connected=False
        try:
            if r.control: await r.control.close()
            if r.manager: await r.manager.close()
            if r.config_ready():
                try: await r.apply()
                except RuntimeError: pass
            if r.pipe is not None: await r.pipe.close()
            if r.video_pipe is not None: await r.video_pipe.close()
            PATH.unlink(missing_ok=True);r.c=DEFAULT.copy();r.angle=0;r.light=False;r.board_ok=False
            r.log("Container settings reset")
        finally:r.updating=False
    return web.json_response({"ok":True})
async def status(req):
    return web.json_response(dict(mrr=r.connected,hardware=r.board_ok,video=r.video_status,controlSocket=r.pipe is not None and not r.pipe.closed,outputsSent=r.output_sent,outputsAcked=r.output_acked,outputTimeouts=r.output_timeouts,lastAckMs=r.last_ack_ms,videoSocket=r.video_pipe is not None and not r.video_pipe.closed,framesReceived=r.frame_seq,frameAgeSeconds=round(time.monotonic()-r.frame_time,2) if r.frame_time else None,board=r.pipe_status,boardLastSeenSeconds=round(time.monotonic()-r.board_last_seen,2) if r.board_last_seen is not None else None,boardEvents=list(r.board_events),maintenance=r.maintenance,management=r.management_connected,events=list(r.events),firmware=os.getenv("FIRMWARE_VERSION","bundled")))
async def config(req): return web.json_response(r.c)
async def preview(req):
    p=Path("/tmp/preview.jpg")
    if not p.exists() or time.time()-p.stat().st_mtime>5: return web.Response(status=404)
    return web.FileResponse(p,headers={"Cache-Control":"no-store"})
async def health(req): return web.json_response({"ok":True})
async def maintenance(req):
    d=await req.json()
    if type(d.get("enabled")) is not bool: return web.Response(status=400)
    r.stop();r.test_until=0;r.maintenance=d["enabled"];r.generation+=1
    if r.control: await r.control.close()
    if r.pipe is not None:
        try: await r.apply()
        except RuntimeError: pass
    return web.json_response({"ok":True})
async def test(req):
    if not r.maintenance: return web.Response(status=409,text="Enter maintenance mode first")
    if r.pipe is None or r.pipe.closed or r.updating: return web.Response(status=503,text="ESP32 hardware connection unavailable")
    d=await req.json()
    try:
        l,rr,a,light=d["left"],d["right"],d["angle"],d["light"]
        if type(l) is not int or type(rr) is not int or abs(l)>50 or abs(rr)>50 or type(a) not in (int,float) or not -45<=a<=45 or type(light) is not bool: raise ValueError()
    except (KeyError,ValueError,TypeError): return web.Response(status=400)
    r.left=l;r.right=rr;r.angle=a;r.light=light;r.test_until=time.monotonic()+.4
    try: await r.apply()
    except RuntimeError as e: return web.Response(status=503,text=str(e))
    return web.json_response({"ok":True})
def config_partition(ssid,password,token,hostname,server,port):
    if not isinstance(ssid,str) or not 1<=len(ssid.encode())<=32: raise ValueError("SSID must be 1–32 bytes")
    if not isinstance(password,str) or len(password.encode())>63 or (password and len(password.encode())<8): raise ValueError("Wi-Fi password must be blank or 8–63 bytes")
    if not re.fullmatch(r"[a-f0-9]{48}",token): raise ValueError("Invalid hardware token")
    if not re.fullmatch(r"[a-z0-9-]{1,32}",hostname): raise ValueError("Invalid hostname")
    if not isinstance(server,str) or not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}",server) or server in ("localhost","127.0.0.1","0.0.0.0"): raise ValueError("Enter a container LAN IP or hostname reachable by ESP32")
    if type(port) is not int or not 1<=port<=65535: raise ValueError("Invalid hardware port")
    payload=b"ROVERCFG1\n"+json.dumps(dict(ssid=ssid,password=password,token=token,hostname=hostname,server=server,port=port),ensure_ascii=False,separators=(",",":")).encode()+b"\0"
    if len(payload)>1024: raise ValueError("Configuration too large")
    return payload.ljust(4096,b"\xff")

async def prepare_flash(req):
    if not r.maintenance: return web.Response(status=409,text="Enter maintenance first")
    try:
        d=await req.json()
        token=secrets.token_hex(24)
        hostname="esp32-rover-"+secrets.token_hex(4)
        block=config_partition(d["ssid"],d["password"],token,hostname,d["server"],d["port"])
        # Keep per-install secrets out of image layers, logs and shared firmware files.
        return web.json_response(dict(config=base64.b64encode(block).decode(),token=token,hostname=hostname),headers={"Cache-Control":"no-store"})
    except (ValueError,KeyError,TypeError) as e: return web.Response(status=400,text=str(e))

async def download_flash(req):
    if not r.maintenance: return web.Response(status=409,text="Enter maintenance first")
    try:
        d=await req.json()
        token=secrets.token_hex(24)
        hostname="esp32-rover-"+secrets.token_hex(4)
        block=config_partition(d["ssid"],d["password"],token,hostname,d["server"],d["port"])
        image=Path("/firmware/merged.bin").read_bytes()
        if len(image)>0x310000: raise ValueError("Firmware overlaps configuration partition")
        image=image.ljust(0x310000,b"\xff")+block
        await change_config(dict(r.c,board="",token=token))
        return web.Response(body=image,content_type="application/octet-stream",headers={"Content-Disposition":"attachment; filename=esp32cam-roverd.bin","Cache-Control":"no-store"})
    except (ValueError,KeyError,TypeError,OSError) as e: return web.Response(status=400,text=str(e))

async def enroll_flash(req):
    if not r.maintenance: return web.Response(status=409,text="Enter maintenance first")
    try:
        d=await req.json()
        token=d["token"];hostname=d["hostname"]
        if not re.fullmatch(r"[a-f0-9]{48}",token) or not re.fullmatch(r"esp32-rover-[a-f0-9]{8}",hostname): raise ValueError("Invalid enrollment")
        await change_config(dict(r.c,board="",token=token))
        if r.pipe is not None: await r.pipe.close()
        if r.video_pipe is not None: await r.video_pipe.close()
    except (ValueError,TypeError,KeyError,OSError) as e: return web.Response(status=400,text=str(e))
    return web.json_response({"ok":True})

def pipe_auth(req):
    expected=r.c["token"]
    return bool(expected) and secrets.compare_digest(req.headers.get("Authorization",""),"Bearer "+expected)
async def pipe_control(req):
    if not pipe_auth(req): return web.Response(status=401)
    ws=web.WebSocketResponse(heartbeat=15,compress=False,max_msg_size=4096)
    await ws.prepare(req)
    old=r.pipe;r.stop();r.board_ok=False;r.pipe=ws
    if old is not None: await old.close()
    r.log("ESP32 control pipe connected")
    try:
        async for msg in ws:
            if msg.type==WSMsgType.ERROR:
                r.log("ESP32 WebSocket error: "+str(ws.exception() or msg.data));break
            if msg.type!=WSMsgType.TEXT: continue
            try: d=json.loads(msg.data)
            except ValueError: continue
            if not isinstance(d,dict) or r.pipe is not ws: continue
            if d.get("type")=="status" and d.get("protocol")==2:
                r.pipe_status=d;r.board_last_seen=time.monotonic()
            elif d.get("type")=="diagnostic" and type(d.get("bootId")) is int and type(d.get("seq")) is int and type(d.get("uptimeMs")) is int and isinstance(d.get("message"),str):
                key=(d["bootId"],d["seq"])
                if key not in r.board_event_keys:
                    if len(r.board_events)==r.board_events.maxlen:
                        oldest=r.board_events[0];r.board_event_keys.discard((oldest["bootId"],oldest["seq"]))
                    r.board_events.append(dict(bootId=key[0],seq=key[1],uptimeMs=d["uptimeMs"],message=d["message"][:128],time=time.time()))
                    r.board_event_keys.add(key)
                    LOG.info("ESP32 [%s/%s] %s",key[0],key[1],d["message"][:128])
            elif d.get("type")=="ack":
                if d.get("id")==getattr(r,"pipe_ack_id",None) and r.pipe_ack is not None and not r.pipe_ack.done():
                    if d.get("ok") is True: r.pipe_ack.set_result(True)
                    else: r.pipe_ack.set_exception(RuntimeError("Board rejected output"))
                else: r.log("Late or unmatched hardware ACK")
    finally:
        if r.pipe is ws:
            r.pipe=None;r.board_ok=False;r.stop()
            if r.pipe_ack and not r.pipe_ack.done(): r.pipe_ack.set_exception(RuntimeError("Disconnected"))
            r.log(f"ESP32 control pipe disconnected (close={ws.close_code}, error={ws.exception()})")
    return ws
async def pipe_video(req):
    if not pipe_auth(req): return web.Response(status=401)
    ws=web.WebSocketResponse(heartbeat=15,compress=False,max_msg_size=524288)
    await ws.prepare(req)
    old=r.video_pipe;r.video_pipe=ws;r.frame=None
    r.log("ESP32 video pipe connected")
    if old is not None: await old.close()
    try:
        async for msg in ws:
            if r.video_pipe is not ws: break
            if msg.type==WSMsgType.BINARY and msg.data.startswith(b"\xff\xd8") and msg.data.endswith(b"\xff\xd9"):
                r.frame=msg.data;r.frame_seq+=1;r.frame_time=time.monotonic();r.frame_event.set()
    finally:
        if r.video_pipe is ws:
            r.video_pipe=None;r.frame=None;r.frame_event.set()
            r.log(f"ESP32 video pipe disconnected (close={ws.close_code}, error={ws.exception()})")
    return ws
async def internal_mjpeg(req):
    resp=web.StreamResponse(headers={"Content-Type":"multipart/x-mixed-replace; boundary=frame"})
    await resp.prepare(req)
    seq=-1
    try:
        while r.video_pipe is not None and not r.video_pipe.closed:
            if seq==r.frame_seq or r.frame is None:
                r.frame_event.clear()
                await asyncio.wait_for(r.frame_event.wait(),5)
                continue
            frame=r.frame;seq=r.frame_seq
            await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "+str(len(frame)).encode()+b"\r\n\r\n"+frame+b"\r\n")
    except (ConnectionError,asyncio.TimeoutError): pass
    return resp

async def manifest(req):
    return web.json_response({"name":"ESP32-CAM RoverD hardware pipe","version":os.getenv("FIRMWARE_VERSION","bundled"),"new_install_prompt_erase":False,"builds":[{"chipFamily":"ESP32","parts":[{"path":"merged.bin","offset":0}]}]},headers={"Cache-Control":"no-store"})
async def firmware(req):
    name=req.match_info["name"]
    if name not in ("bootloader.bin","partitions.bin","boot_app0.bin","firmware.bin","merged.bin"): raise web.HTTPNotFound()
    return web.FileResponse("/firmware/"+name)
def management_schema():
    props={}
    for k,v in DEFAULT.items():
        if k=="token": continue
        props[k]={"type":"boolean" if type(v) is bool else "integer" if type(v) is int else "string"}
    props["resolution"]["enum"]=["QVGA","VGA","SVGA","XGA"]
    return {"type":"object","properties":props,"required":list(props),"additionalProperties":False}
async def management_loop():
    while True:
        if r.config_ready() and not r.updating:
            try:
                async with r.session.ws_connect("ws://"+r.c["host"]+":65037/rover/management",heartbeat=10,max_msg_size=65536,timeout=3) as ws:
                    r.manager=ws;r.management_connected=True
                    public={k:v for k,v in r.c.items() if k!="token"}
                    await ws.send_json(dict(type="hello",name=r.c["name"],config=public,schema=management_schema(),profiles=dict(video=[],audioCapture=[],audioPlayback=[]),mediaStatus=dict(video=r.video_status,audioCapture="disabled",audioPlayback="disabled"),updateStatus=None))
                    async for msg in ws:
                        if msg.type!=WSMsgType.TEXT: continue
                        try: d=json.loads(msg.data)
                        except ValueError: continue
                        if not isinstance(d,dict) or not isinstance(d.get("id"),str): continue
                        ack=dict(type="ack",id=d["id"],status="ok")
                        changed=False
                        try:
                            if d.get("type")=="config.set":
                                await change_config({**d["config"],"token":r.c["token"]},False);changed=True
                            else: raise ValueError("Unsupported management action; use the container UI or update the Docker image")
                        except Exception as e: ack.update(status="error",error=str(e))
                        await ws.send_json(ack)
                        if changed: break
            except Exception as e: r.log("Management disconnected: "+str(e))
            finally: r.manager=None;r.management_connected=False
        await asyncio.sleep(2)
async def lifecycle(app):
    async with ClientSession(timeout=ClientTimeout(total=.6)) as session:
        r.session=session
        tasks=[asyncio.create_task(f()) for f in (r.heartbeat,r.mrr,r.video,management_loop)]
        yield
        r.connected=False;r.stop()
        if r.pipe is not None:
            try: await r.apply()
            except RuntimeError: pass
        for t in tasks:t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
app=web.Application(middlewares=[auth],client_max_size=16384)
app.add_routes([web.get("/",index),web.post("/save",configure),web.get("/status",status),web.get("/config",config),web.post("/prepare-flash",prepare_flash),web.post("/enroll-flash",enroll_flash),web.post("/download-flash",download_flash),web.get("/health",health),web.get("/pipe/control",pipe_control),web.get("/pipe/video",pipe_video),web.get("/internal/mjpeg",internal_mjpeg),web.get("/backup",backup),web.post("/reset",reset),web.get("/preview",preview),web.post("/maintenance",maintenance),web.post("/test",test),web.get("/firmware/manifest.json",manifest),web.get("/firmware/{name}",firmware)])
app.router.add_static("/assets/", "/app/assets") if Path("/app/assets").is_dir() else None
app.cleanup_ctx.append(lifecycle)
def tls_context():
    cert=Path(os.environ.get("TLS_CERT","/data/tls/cert.pem"))
    key=Path(os.environ.get("TLS_KEY","/data/tls/key.pem"))
    if not cert.exists() or not key.exists():
        if "TLS_CERT" in os.environ or "TLS_KEY" in os.environ:
            raise RuntimeError("Configured TLS certificate or key is missing")
        cert.parent.mkdir(parents=True,exist_ok=True)
        host=os.environ.get("TLS_HOST","localhost")
        try: san="IP:"+str(ipaddress.ip_address(host))
        except ValueError:
            if not re.fullmatch(r"[a-zA-Z0-9.-]+",host): raise ValueError("Invalid TLS_HOST")
            san="DNS:"+host
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","825","-keyout",str(key),"-out",str(cert),"-subj","/CN="+host,"-addext","subjectAltName=DNS:localhost,IP:127.0.0.1,"+san],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        key.chmod(0o600)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert,key)
    return ctx

async def serve():
    context=await asyncio.to_thread(tls_context)
    runner=web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner,"0.0.0.0",8080).start()
        await web.TCPSite(runner,"0.0.0.0",8443,ssl_context=context).start()
        LOG.info("HTTP and HTTPS listeners ready on ports 8080 and 8443")
        await asyncio.Event().wait()
    finally: await runner.cleanup()

if __name__=="__main__": asyncio.run(serve())
