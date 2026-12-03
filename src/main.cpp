#include <Arduino.h>
#include <WiFi.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <esp_camera.h>
#include <driver/ledc.h>
#include <esp_timer.h>
#include <esp_partition.h>
#include <WebSocketsClient.h>
#include <atomic>
#include <esp_err.h>
#include <esp_system.h>
#include <esp_heap_caps.h>
#include <stdarg.h>
Preferences p;
WebSocketsClient control,video;
String ssid,key,token,boardHostname,server,authHeader;
uint16_t serverPort=8080;
bool cam=false,provisioned=false,controlReady=false;
std::atomic<bool> videoEnabled{false},videoConnected{false};
std::atomic<uint32_t> framesSent{0},captureFailures{0},sendFailures{0};
bool videoTaskStarted=false;
esp_err_t cameraError=ESP_FAIL;
framesize_t maxCameraSize=FRAMESIZE_QVGA;
SemaphoreHandle_t mutex,cameraMutex;
int64_t deadline=0;
int neutralL=1500,neutralR=1500;
// Bounded, thread-safe boot/event history, retained across socket reconnects.
struct DiagnosticEvent {uint32_t seq,ms;char message[128];};
static DiagnosticEvent events[32];
static uint32_t eventSeq=0,bootId=0;
static portMUX_TYPE eventLock=portMUX_INITIALIZER_UNLOCKED;
static std::atomic<uint32_t> ackSent{0},ackFailed{0},lastAckMs{0},outputsReceived{0},outputsRejected{0},framesCaptured{0},lastFrameBytes{0},lastFrameMs{0},wifiDisconnectReason{0};
void diag(const char* fmt,...){
 char msg[128];va_list args;va_start(args,fmt);vsnprintf(msg,sizeof(msg),fmt,args);va_end(args);
 portENTER_CRITICAL(&eventLock);
 uint32_t seq=++eventSeq;auto &e=events[(seq-1)%32];e.seq=seq;e.ms=millis();memcpy(e.message,msg,strlen(msg)+1);
 portEXIT_CRITICAL(&eventLock);
 Serial.println(msg);
}
static uint32_t sent=0;
void sendEvents(){
 uint32_t latest;
 portENTER_CRITICAL(&eventLock);latest=eventSeq;portEXIT_CRITICAL(&eventLock);
 if(!controlReady)return;
 if(latest-sent>32)sent=latest-32;
 for(int i=0;i<1&&sent<latest;i++){
  DiagnosticEvent e;
  portENTER_CRITICAL(&eventLock);e=events[sent%32];portEXIT_CRITICAL(&eventLock);
  if(e.seq!=sent+1){sent=latest>32?latest-32:0;break;}
  JsonDocument d;d["type"]="diagnostic";d["bootId"]=bootId;d["seq"]=e.seq;d["uptimeMs"]=e.ms;d["message"]=e.message;
  String out;serializeJson(d,out);if(!control.sendTXT(out))break;sent=e.seq;
 }
}

void pulse(int ch,int us){ledc_set_duty(LEDC_LOW_SPEED_MODE,(ledc_channel_t)ch,us*65536UL/20000);ledc_update_duty(LEDC_LOW_SPEED_MODE,(ledc_channel_t)ch);}
void stop(){pulse(1,neutralL);pulse(2,neutralR);deadline=0;}
void safeStop(){xSemaphoreTake(mutex,portMAX_DELAY);stop();xSemaphoreGive(mutex);}
void watchdog(void*){if(xSemaphoreTake(mutex,0)==pdTRUE){if(deadline&&esp_timer_get_time()>deadline)stop();xSemaphoreGive(mutex);}}
void camera(){camera_config_t c={};c.ledc_channel=LEDC_CHANNEL_0;c.ledc_timer=LEDC_TIMER_0;c.pin_d0=5;c.pin_d1=18;c.pin_d2=19;c.pin_d3=21;c.pin_d4=36;c.pin_d5=39;c.pin_d6=34;c.pin_d7=35;c.pin_xclk=0;c.pin_pclk=22;c.pin_vsync=25;c.pin_href=23;c.pin_sccb_sda=26;c.pin_sccb_scl=27;c.pin_pwdn=32;c.pin_reset=-1;c.xclk_freq_hz=20000000;c.pixel_format=PIXFORMAT_JPEG;c.frame_size=psramFound()?FRAMESIZE_XGA:FRAMESIZE_QVGA;c.jpeg_quality=12;c.fb_count=psramFound()?2:1;c.grab_mode=psramFound()?CAMERA_GRAB_LATEST:CAMERA_GRAB_WHEN_EMPTY;c.fb_location=psramFound()?CAMERA_FB_IN_PSRAM:CAMERA_FB_IN_DRAM;cameraError=esp_camera_init(&c);
 if(cameraError!=ESP_OK && psramFound()){
   diag("Camera init at XGA failed: %s; retrying QVGA",esp_err_to_name(cameraError));
   c.frame_size=FRAMESIZE_QVGA;c.fb_count=1;c.grab_mode=CAMERA_GRAB_WHEN_EMPTY;c.fb_location=CAMERA_FB_IN_DRAM;
   cameraError=esp_camera_init(&c);
 }
 cam=cameraError==ESP_OK;maxCameraSize=c.frame_size;
 diag("Camera init: %s (0x%x); PSRAM=%u free heap=%u",esp_err_to_name(cameraError),(unsigned)cameraError,ESP.getPsramSize(),ESP.getFreeHeap());
}

bool readConfig(){
 const esp_partition_t* part=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,(esp_partition_subtype_t)0x40,"rovercfg");
 char buf[1024];if(!part||esp_partition_read(part,0,buf,sizeof(buf))!=ESP_OK)return false;
 if(memcmp(buf,"ROVERCFG1\n",10)!=0)return false;buf[1023]=0;
 JsonDocument d;if(deserializeJson(d,buf+10))return false;
 ssid=d["ssid"]|"";key=d["password"]|"";token=d["token"]|"";boardHostname=d["hostname"]|"";server=d["server"]|"";
 int port=d["port"]|0;if(port<1||port>65535)return false;serverPort=port;
 return ssid.length()>0&&ssid.length()<=32&&key.length()<=63&&token.length()==48&&server.length()>0;
}
String appliedCamera,pendingCamera;
SemaphoreHandle_t settingsMutex;
void cameraSettings(JsonVariantConst d){
 if(!cam||!d.is<JsonObjectConst>())return;
 String serialized;serializeJson(d,serialized);if(serialized==appliedCamera)return;
 if(xSemaphoreTake(cameraMutex,pdMS_TO_TICKS(5))!=pdTRUE)return;
 auto sensor=esp_camera_sensor_get();String size=d["resolution"]|"VGA";
 framesize_t fs=size=="QVGA"?FRAMESIZE_QVGA:size=="SVGA"?FRAMESIZE_SVGA:size=="XGA"?FRAMESIZE_XGA:FRAMESIZE_VGA;
 if(fs>maxCameraSize)fs=maxCameraSize;
 if(sensor){int a=sensor->set_framesize(sensor,fs),b=sensor->set_quality(sensor,constrain(d["quality"]|12,10,40)),c=sensor->set_hmirror(sensor,d["mirror"]|false),e=sensor->set_vflip(sensor,d["flip"]|false),f=sensor->set_exposure_ctrl(sensor,d["exposureAuto"]|true),g=0;if(!(d["exposureAuto"]|true))g=sensor->set_aec_value(sensor,constrain(d["exposure"]|300,0,1200));diag("Camera settings: requested=%s actual=%d results=%d,%d,%d,%d,%d,%d",size.c_str(),(int)fs,a,b,c,e,f,g);appliedCamera=serialized;}else diag("Camera sensor unavailable");
 xSemaphoreGive(cameraMutex);
}
void status(){
 JsonDocument d;d["type"]="status";d["protocol"]=2;d["camera"]=cam;d["cameraError"]=esp_err_to_name(cameraError);d["psramBytes"]=ESP.getPsramSize();d["videoTask"]=videoTaskStarted;d["videoEnabled"]=videoEnabled.load();d["videoConnected"]=videoConnected.load();d["framesSent"]=framesSent.load();d["captureFailures"]=captureFailures.load();d["sendFailures"]=sendFailures.load();d["maxCameraSize"]=maxCameraSize==FRAMESIZE_XGA?"XGA":"QVGA";d["hostname"]=boardHostname;d["ip"]=WiFi.localIP().toString();d["rssi"]=WiFi.RSSI();d["heap"]=ESP.getFreeHeap();d["uptimeMs"]=millis();d["bootId"]=bootId;d["resetReason"]=(int)esp_reset_reason();d["wifiStatus"]=(int)WiFi.status();d["wifiDisconnectReason"]=wifiDisconnectReason.load();d["freePsram"]=ESP.getFreePsram();d["minHeap"]=ESP.getMinFreeHeap();d["largestFreeBlock"]=heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);d["outputsReceived"]=outputsReceived.load();d["ackSent"]=ackSent.load();d["ackFailed"]=ackFailed.load();d["lastAckMs"]=lastAckMs.load();d["outputsRejected"]=outputsRejected.load();d["framesCaptured"]=framesCaptured.load();d["lastFrameBytes"]=lastFrameBytes.load();d["lastFrameMs"]=lastFrameMs.load();String out;serializeJson(d,out);control.sendTXT(out);
}
void controlEvent(WStype_t type,uint8_t* data,size_t len){
 if(type==WStype_CONNECTED){diag("Control socket connected");safeStop();controlReady=true;sent=0;status();return;}
 if(type==WStype_DISCONNECTED||type==WStype_ERROR){diag("Control socket event %d; WiFi status=%d",(int)type,(int)WiFi.status());controlReady=false;videoEnabled=false;safeStop();return;}
 if(type!=WStype_TEXT||len>2048)return;
 JsonDocument d;if(deserializeJson(d,data,len)||strcmp(d["type"]|"","output")||!d["id"].is<const char*>())return;
 ++outputsReceived;
 bool ok=d["light"].is<bool>()&&d["video"].is<bool>();
 for(auto k:{"left","right","tilt","neutralLeft","neutralRight"})if(!d[k].is<int>()||d[k].as<int>()<1000||d[k].as<int>()>2000)ok=false;
 int nl=d["neutralLeft"]|0,nr=d["neutralRight"]|0;if(nl<1400||nl>1600||nr<1400||nr>1600)ok=false;
 if(ok){xSemaphoreTake(mutex,portMAX_DELAY);if(nl!=neutralL||nr!=neutralR){neutralL=nl;neutralR=nr;p.putInt("nl",nl);p.putInt("nr",nr);}pulse(1,d["left"]);pulse(2,d["right"]);pulse(3,d["tilt"]);digitalWrite(4,d["light"].as<bool>());deadline=esp_timer_get_time()+750000;xSemaphoreGive(mutex);}
 if(!ok){if(++outputsRejected==1)diag("Rejected invalid output snapshot");}
 JsonDocument reply;reply["type"]="ack";reply["id"]=d["id"].as<const char*>();reply["ok"]=ok;String out;serializeJson(reply,out);uint32_t start=millis();bool sentOk=control.sendTXT(out);lastAckMs=millis()-start;if(sentOk){if(++ackSent==1)diag("First output ACK sent");}else{++ackFailed;diag("Output ACK send failed after %u ms",(unsigned)lastAckMs.load());}
 if(ok&&sentOk){bool enabled=d["video"].as<bool>();if(videoEnabled.exchange(enabled)!=enabled)diag("Video command: %s",enabled?"enabled":"disabled");if(xSemaphoreTake(settingsMutex,0)==pdTRUE){String next;serializeJson(d["camera"],next);if(next!=pendingCamera)pendingCamera=next;xSemaphoreGive(settingsMutex);}}
}
void videoTask(void*){
 video.begin(server.c_str(),serverPort,"/pipe/video","");video.setAuthorization(authHeader.c_str());video.onEvent([](WStype_t type,uint8_t*,size_t){if(type==WStype_CONNECTED){videoConnected=true;diag("Video socket connected");}else if(type==WStype_DISCONNECTED||type==WStype_ERROR){videoConnected=false;diag("Video socket event %d",(int)type);}});video.setReconnectInterval(2000);video.enableHeartbeat(10000,3000,2);
 for(;;){
   String settings;if(xSemaphoreTake(settingsMutex,0)==pdTRUE){settings=pendingCamera;xSemaphoreGive(settingsMutex);}if(settings.length()&&settings!=appliedCamera){JsonDocument d;if(!deserializeJson(d,settings))cameraSettings(d.as<JsonVariantConst>());}
   if(WiFi.status()==WL_CONNECTED&&videoEnabled&&cam){
     video.loop();
     if(video.isConnected()&&xSemaphoreTake(cameraMutex,pdMS_TO_TICKS(20))==pdTRUE){
       camera_fb_t* fb=esp_camera_fb_get();
       if(fb){++framesCaptured;lastFrameBytes=fb->len;lastFrameMs=millis();if(video.sendBIN(fb->buf,fb->len)){if(++framesSent==1)diag("First JPEG sent: %u bytes",(unsigned)fb->len);}else{auto n=++sendFailures;if(n==1||n%100==0)diag("JPEG send failed; count=%u",(unsigned)n);}esp_camera_fb_return(fb);}else{auto n=++captureFailures;if(n==1||n%100==0)diag("Camera returned no frame; count=%u",(unsigned)n);}
       xSemaphoreGive(cameraMutex);
     }
   }else {if(video.isConnected())video.disconnect();videoConnected=false;}
   vTaskDelay(pdMS_TO_TICKS(60));
 }
}
void setup(){Serial.begin(115200);bootId=esp_random();diag("Boot: reset reason=%d, heap=%u, PSRAM=%u",(int)esp_reset_reason(),ESP.getFreeHeap(),ESP.getPsramSize());p.begin("pipe",false);provisioned=readConfig();cameraMutex=xSemaphoreCreateMutex();settingsMutex=xSemaphoreCreateMutex();
neutralL=constrain(p.getInt("nl",1500),1400,1600);neutralR=constrain(p.getInt("nr",1500),1400,1600);mutex=xSemaphoreCreateMutex();pinMode(4,OUTPUT);digitalWrite(4,LOW);ledc_timer_config_t t={};t.speed_mode=LEDC_LOW_SPEED_MODE;t.timer_num=LEDC_TIMER_1;t.duty_resolution=LEDC_TIMER_16_BIT;t.freq_hz=50;t.clk_cfg=LEDC_AUTO_CLK;ledc_timer_config(&t);int pins[]={13,14,15};for(int i=0;i<3;i++){ledc_channel_config_t c={};c.gpio_num=pins[i];c.speed_mode=LEDC_LOW_SPEED_MODE;c.channel=(ledc_channel_t)(i+1);c.timer_sel=LEDC_TIMER_1;c.duty=(i==0?neutralL:i==1?neutralR:1500)*65536UL/20000;ledc_channel_config(&c);}
esp_timer_create_args_t a={};a.callback=watchdog;a.name="deadman";esp_timer_handle_t w;esp_timer_create(&a,&w);esp_timer_start_periodic(w,25000);

 if(!provisioned){diag("Invalid personalized configuration; reflash from container UI");return;}
 diag("Personalized configuration loaded");
 camera();
 WiFi.onEvent([](WiFiEvent_t event,WiFiEventInfo_t info){if(event==ARDUINO_EVENT_WIFI_STA_GOT_IP)diag("WiFi IP acquired: %s",WiFi.localIP().toString().c_str());else if(event==ARDUINO_EVENT_WIFI_STA_DISCONNECTED){wifiDisconnectReason=info.wifi_sta_disconnected.reason;diag("WiFi disconnected: reason=%u",(unsigned)info.wifi_sta_disconnected.reason);}});
 WiFi.persistent(false);WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(true);WiFi.setSleep(false);
 WiFi.setHostname(boardHostname.c_str());
 authHeader="Bearer "+token;
 control.begin(server.c_str(),serverPort,"/pipe/control","");control.setAuthorization(authHeader.c_str());control.onEvent(controlEvent);control.setReconnectInterval(1000);control.enableHeartbeat(5000,2000,2);
 videoTaskStarted=xTaskCreatePinnedToCore(videoTask,"video",8192,nullptr,1,nullptr,0)==pdPASS;
 diag("Video task creation: %s",videoTaskStarted?"OK":"failed");
 diag("Starting WiFi association");WiFi.begin(ssid.c_str(),key.c_str());
}
void loop(){static uint32_t lastStatus=0;
 if(provisioned&&WiFi.status()==WL_CONNECTED){control.loop();if(controlReady&&millis()-lastStatus>2000){status();lastStatus=millis();}static uint32_t lastEvents=0;if(controlReady&&millis()-lastEvents>=250){sendEvents();lastEvents=millis();}}
 else {if(controlReady)control.disconnect();controlReady=false;videoEnabled=false;safeStop();}
 delay(2);
}
