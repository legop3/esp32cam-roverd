import os, tempfile, unittest, asyncio
os.environ.pop("ADMIN_PASSWORD",None)
tmp=tempfile.TemporaryDirectory()
os.environ["CONFIG_PATH"]=tmp.name+"/config.json"
import bridge
class Tests(unittest.TestCase):
    def config(self):return dict(bridge.DEFAULT,board="board.local",host="mrr.local",token="12345678")
    def test_validate(self):
        c=self.config();self.assertEqual(bridge.validate(c),c)
        with self.assertRaises(ValueError):bridge.validate(dict(c,speed=0))
        with self.assertRaises(ValueError):bridge.validate(dict(c,mirror=1))
    def test_hello(self):
        r=bridge.Rover();r.c=self.config();r.c["tiltHome"]=15
        h=r.hello();self.assertEqual(h["cameraServo"]["homeAngle"],15);self.assertEqual(h["media"]["video"]["publishUrl"],"rtsp://mrr.local:8554/esp32cam")
    def test_pwm(self):
        r=bridge.Rover();r.c=self.config();r.left=r.right=200
        self.assertEqual(r.output()["left"],1900);self.assertEqual(r.output()["right"],1100)
        r.stop();self.assertEqual(r.output()["right"],1500)
    def test_unknown_sensors(self):
        r=bridge.Rover();self.assertIsNone(r.state()["state"]["battery"]["percent"])
    def test_save(self):
        c=self.config();bridge.save(c);self.assertEqual(bridge.load(),c);bridge.PATH.unlink()

    def test_config_partition(self):
        import json
        data=bridge.config_partition("Test WiFi","password123","a"*48,"esp32-rover-test","192.168.1.10",8080)
        self.assertEqual(len(data),4096)
        self.assertTrue(data.startswith(b"ROVERCFG1\n"))
        self.assertEqual(json.loads(data[10:].split(b"\0",1)[0])["ssid"],"Test WiFi")
        with self.assertRaises(ValueError):bridge.config_partition("x"*33,"password123","a"*48,"test","192.168.1.10",8080)

    def test_video_wait_reason(self):
        r=bridge.Rover();r.c=self.config()
        self.assertEqual(r.video_wait_reason(),"waiting for ESP32 control")
        r.pipe=object()
        r.pipe_status={"camera":False,"cameraError":"ESP_ERR_NOT_FOUND"}
        self.assertIn("ESP_ERR_NOT_FOUND",r.video_wait_reason())
        r.pipe_status={"camera":True,"videoTask":False}
        self.assertIn("task failed",r.video_wait_reason())
        r.pipe_status={"camera":True,"videoTask":True,"videoEnabled":True}
        self.assertEqual(r.video_wait_reason(),"waiting for ESP32 video socket")
        r.video_pipe=object()
        self.assertIsNone(r.video_wait_reason())
        r.c["video"]=False
        self.assertEqual(r.video_wait_reason(),"disabled by configuration")
