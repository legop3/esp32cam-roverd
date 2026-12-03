#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <esp_camera.h>
#include <esp_http_server.h>
#include <driver/ledc.h>
#include <esp_timer.h>
#include <ESPmDNS.h>
#include <esp_partition.h>
Preferences p; WebServer ui(80);
String ssid,key,token; bool cam=false;
SemaphoreHandle_t mutex; int64_t deadline=0;
int neutralL=1500,neutralR=1500; bool provisioned=false; bool announced=false;
void pulse(int ch,int us){ledc_set_duty(LEDC_LOW_SPEED_MODE,(ledc_channel_t)ch,us*65536UL/20000);ledc_update_duty(LEDC_LOW_SPEED_MODE,(ledc_channel_t)ch);}
void stop(){pulse(1,neutralL);pulse(2,neutralR);deadline=0;}
void watchdog(void*){if(xSemaphoreTake(mutex,0)==pdTRUE){if(deadline&&esp_timer_get_time()>deadline)stop();xSemaphoreGive(mutex);}}
bool auth(){if(provisioned&&WiFi.status()==WL_CONNECTED&&ui.authenticate("admin",token.c_str()))return true;ui.requestAuthentication();return false;}
void output(){if(!auth())return;JsonDocument d;if(ui.arg("plain").length()>512||deserializeJson(d,ui.arg("plain"))){ui.send(400);return;}
for(auto k:{"left","right","tilt","neutralLeft","neutralRight"}){if(!d[k].is<int>()){ui.send(400);return;}int v=d[k];if(v<1000||v>2000){ui.send(400);return;}}
if(!d["light"].is<bool>()||d["neutralLeft"].as<int>()<1400||d["neutralLeft"].as<int>()>1600||d["neutralRight"].as<int>()<1400||d["neutralRight"].as<int>()>1600){ui.send(400);return;}
xSemaphoreTake(mutex,portMAX_DELAY);int nl=d["neutralLeft"],nr=d["neutralRight"];if(nl!=neutralL||nr!=neutralR){neutralL=nl;neutralR=nr;p.putInt("nl",nl);p.putInt("nr",nr);}pulse(1,d["left"]);pulse(2,d["right"]);pulse(3,d["tilt"]);digitalWrite(4,d["light"].as<bool>());deadline=esp_timer_get_time()+750000;xSemaphoreGive(mutex);ui.send(200,"application/json","{\"ok\":true}");}
esp_err_t stream(httpd_req_t* req){httpd_resp_set_type(req,"multipart/x-mixed-replace; boundary=frame");while(cam){auto fb=esp_camera_fb_get();if(!fb){vTaskDelay(pdMS_TO_TICKS(50));continue;}char h[100];int n=snprintf(h,sizeof(h),"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n",(unsigned)fb->len);auto e=httpd_resp_send_chunk(req,h,n);if(e==ESP_OK)e=httpd_resp_send_chunk(req,(char*)fb->buf,fb->len);if(e==ESP_OK)e=httpd_resp_send_chunk(req,"\r\n",2);esp_camera_fb_return(fb);if(e!=ESP_OK)return e;vTaskDelay(pdMS_TO_TICKS(60));}return ESP_FAIL;}
void camera(){camera_config_t c={};c.ledc_channel=LEDC_CHANNEL_0;c.ledc_timer=LEDC_TIMER_0;c.pin_d0=5;c.pin_d1=18;c.pin_d2=19;c.pin_d3=21;c.pin_d4=36;c.pin_d5=39;c.pin_d6=34;c.pin_d7=35;c.pin_xclk=0;c.pin_pclk=22;c.pin_vsync=25;c.pin_href=23;c.pin_sccb_sda=26;c.pin_sccb_scl=27;c.pin_pwdn=32;c.pin_reset=-1;c.xclk_freq_hz=20000000;c.pixel_format=PIXFORMAT_JPEG;c.frame_size=psramFound()?FRAMESIZE_XGA:FRAMESIZE_QVGA;c.jpeg_quality=12;c.fb_count=psramFound()?2:1;c.grab_mode=CAMERA_GRAB_LATEST;c.fb_location=psramFound()?CAMERA_FB_IN_PSRAM:CAMERA_FB_IN_DRAM;cam=esp_camera_init(&c)==ESP_OK;if(cam){httpd_config_t cfg=HTTPD_DEFAULT_CONFIG();cfg.server_port=81;cfg.ctrl_port=32769;cfg.send_wait_timeout=2;httpd_handle_t h=nullptr;if(httpd_start(&h,&cfg)==ESP_OK){httpd_uri_t u={};u.uri="/stream";u.method=HTTP_GET;u.handler=stream;httpd_register_uri_handler(h,&u);}else cam=false;}}

bool readConfig(){
  const esp_partition_t* part=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,(esp_partition_subtype_t)0x40,"rovercfg");
  if(!part)return false;
  char buf[1024];if(esp_partition_read(part,0,buf,sizeof(buf))!=ESP_OK)return false;
  if(memcmp(buf,"ROVERCFG1\n",10)!=0)return false;
  buf[sizeof(buf)-1]=0;JsonDocument d;if(deserializeJson(d,buf+10))return false;
  if(!d["ssid"].is<const char*>()||!d["password"].is<const char*>()||!d["token"].is<const char*>()||!d["hostname"].is<const char*>())return false;
  ssid=d["ssid"].as<String>();key=d["password"].as<String>();token=d["token"].as<String>();return ssid.length()>0&&ssid.length()<=32&&key.length()<=63&&token.length()==48;
}
String boardHostname;
void setup(){Serial.begin(115200);p.begin("pipe",false);provisioned=readConfig();
  if(provisioned){const esp_partition_t* part=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,(esp_partition_subtype_t)0x40,"rovercfg");char buf[1024];esp_partition_read(part,0,buf,sizeof(buf));buf[1023]=0;JsonDocument d;deserializeJson(d,buf+10);boardHostname=d["hostname"].as<String>();}
neutralL=constrain(p.getInt("nl",1500),1400,1600);neutralR=constrain(p.getInt("nr",1500),1400,1600);mutex=xSemaphoreCreateMutex();pinMode(4,OUTPUT);digitalWrite(4,LOW);ledc_timer_config_t t={};t.speed_mode=LEDC_LOW_SPEED_MODE;t.timer_num=LEDC_TIMER_1;t.duty_resolution=LEDC_TIMER_16_BIT;t.freq_hz=50;t.clk_cfg=LEDC_AUTO_CLK;ledc_timer_config(&t);int pins[]={13,14,15};for(int i=0;i<3;i++){ledc_channel_config_t c={};c.gpio_num=pins[i];c.speed_mode=LEDC_LOW_SPEED_MODE;c.channel=(ledc_channel_t)(i+1);c.timer_sel=LEDC_TIMER_1;c.duty=(i==0?neutralL:i==1?neutralR:1500)*65536UL/20000;ledc_channel_config(&c);}
esp_timer_create_args_t a={};a.callback=watchdog;a.name="deadman";esp_timer_handle_t w;esp_timer_create(&a,&w);esp_timer_start_periodic(w,25000);
WiFi.persistent(false);WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(true);WiFi.setSleep(false);if(provisioned){WiFi.setHostname(boardHostname.c_str());WiFi.begin(ssid.c_str(),key.c_str());}else Serial.println("No personalized flash configuration; reflash from container UI.");camera();
ui.on("/camera",HTTP_POST,[]{if(!auth())return;JsonDocument d;if(deserializeJson(d,ui.arg("plain"))||!d["quality"].is<int>()||!d["resolution"].is<const char*>()){ui.send(400);return;}int q=d["quality"];String s=d["resolution"].as<String>();framesize_t fs;if(s=="QVGA")fs=FRAMESIZE_QVGA;else if(s=="VGA")fs=FRAMESIZE_VGA;else if(s=="SVGA")fs=FRAMESIZE_SVGA;else if(s=="XGA")fs=FRAMESIZE_XGA;else{ui.send(400);return;}if(q<10||q>40||!cam){ui.send(400);return;}auto sensor=esp_camera_sensor_get();if(!sensor||sensor->set_framesize(sensor,fs)||sensor->set_quality(sensor,q)||sensor->set_hmirror(sensor,d["mirror"]|false)||sensor->set_vflip(sensor,d["flip"]|false)||sensor->set_exposure_ctrl(sensor,d["exposureAuto"]|true)||(!(d["exposureAuto"]|true)&&sensor->set_aec_value(sensor,d["exposure"]|300))){ui.send(500);return;}ui.send(200,"application/json","{\"ok\":true}");});ui.on("/output",HTTP_POST,output);ui.on("/status",HTTP_GET,[]{if(!auth())return;JsonDocument d;d["camera"]=cam;d["protocol"]=1;d["hostname"]=boardHostname;d["ip"]=WiFi.localIP().toString();d["rssi"]=WiFi.RSSI();d["heap"]=ESP.getFreeHeap();d["uptimeMs"]=millis();String s;serializeJson(d,s);ui.send(200,"application/json",s);});ui.begin();}
void loop(){if(WiFi.status()!=WL_CONNECTED){xSemaphoreTake(mutex,portMAX_DELAY);stop();xSemaphoreGive(mutex);if(announced){MDNS.end();announced=false;}}else if(provisioned&&!announced){announced=MDNS.begin(boardHostname.c_str());if(announced){MDNS.addService("esp32roverd","tcp",80);Serial.println(boardHostname+".local");Serial.println(WiFi.localIP());}}ui.handleClient();delay(2);}
